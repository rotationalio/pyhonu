"""
Test that the blocking and the asyncio clients authenticate and send tokens, against
a mock replica (see mocks.AuthReplica).
"""

import asyncio
import inspect
import logging
import threading

from typing import Any
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from mocks import AuthReplica

from honu.api import StreamStatus
from honu.client import Client, AsyncClient
from honu.objects import ObjectState
from honu.streams import encode_object_stream
from honu.exceptions import JSON, LANI, MSGPACK, NotAuthenticated

DSN = "honu://admin:secret@localhost/reef?tlsmode=disable"
COLLECTIONS = "/v1/db/reef/clct"
OBJECT = "01JZ8V0Q1R2S3T4V5W6X7Y8Z90"

type AnyClient = Client | AsyncClient

pytestmark = pytest.mark.anyio


def make_client(
    kind: type[AnyClient],
    replica: AuthReplica,
    dsn: str = DSN,
    **kwargs: Any,  # noqa: ANN401 (pass-through)
) -> AnyClient:
    return kind(dsn, transport=httpx.MockTransport(replica), **kwargs)


async def call(
    client: AnyClient,
    method: str,
    *args: Any,  # noqa: ANN401 (pass-through)
) -> Any:  # noqa: ANN401 (any result)
    """
    Calls a method of either client.
    """
    result = getattr(client, method)(*args)
    return await result if inspect.isawaitable(result) else result


async def drain(client: AnyClient) -> list[object]:
    """
    Returns the objects that list_objects streams from either client.
    """
    if isinstance(client, AsyncClient):
        return [obj async for obj in client.list_objects("ducks")]
    return list(client.list_objects("ducks"))


def stream_reply() -> httpx.Response:
    return httpx.Response(
        200,
        content=encode_object_stream([], StreamStatus(200)),
        headers={"Content-Type": LANI},
    )


def authorization(replica: AuthReplica) -> list[tuple[str, str | None]]:
    return [(r.url.path, r.headers.get("Authorization")) for r in replica.requests]


@pytest.fixture(params=[Client, AsyncClient])
def kind(request: pytest.FixtureRequest) -> type[AnyClient]:
    return request.param


@pytest.mark.parametrize(
    "format", [LANI, MSGPACK, JSON], ids=["lani", "msgpack", "json"]
)
async def test_token_per_audience(kind: type[AnyClient], format: str):
    replica = AuthReplica()
    client = make_client(kind, replica, format=format)
    for _ in range(2):
        await call(client, "list_databases")
        await call(client, "list_collections")

    assert authorization(replica) == [
        ("/v1/authenticate", None),
        ("/v1/db", "Bearer token-1"),
        ("/v1/db/reef/authenticate", None),
        (COLLECTIONS, "Bearer token-2"),
        ("/v1/db", "Bearer token-1"),
        (COLLECTIONS, "Bearer token-2"),
    ]
    assert replica.requests[0].headers["Content-Type"] == format


async def test_database_name_is_escaped(kind: type[AnyClient]):
    replica = AuthReplica()
    client = make_client(kind, replica, DSN.replace("reef", "Caf%C3%A9"))
    await call(client, "list_collections")

    path = replica.requests[0].url.raw_path
    assert path == b"/v1/db/caf%C3%A9/authenticate"
    assert replica.issued == ["café"]


async def test_credential_arguments(kind: type[AnyClient]):
    replica = AuthReplica()
    replica.username, replica.password = "ada", "p@:/ word"
    client = make_client(kind, replica, username="ada", password="p@:/ word")
    assert await call(client, "list_databases") == []


async def test_no_credentials(kind: type[AnyClient]):
    replica = AuthReplica()
    client = make_client(kind, replica, "honu://localhost/reef?tlsmode=disable")
    with pytest.raises(NotAuthenticated):
        await call(client, "list_collections")
    assert authorization(replica) == [(COLLECTIONS, None)]


async def test_status_needs_no_token(kind: type[AnyClient]):
    replica = AuthReplica()
    client = make_client(kind, replica)
    await call(client, "status")
    await call(client, "wait_for_ready")
    assert authorization(replica) == [("/v1/status", None)] * 2


async def test_wrong_password(kind: type[AnyClient]):
    replica = AuthReplica()
    client = make_client(kind, replica, password="wrong")
    with pytest.raises(NotAuthenticated, match="invalid username or password"):
        await call(client, "list_collections")
    assert replica.paths == ["/v1/db/reef/authenticate"]


async def test_refreshes_expiring_token(kind: type[AnyClient]):
    replica = AuthReplica(lifetime=30)
    client = make_client(kind, replica)
    await call(client, "list_collections")
    await call(client, "list_collections")
    assert replica.issued == ["reef", "reef"]
    assert replica.requests[-1].headers["Authorization"] == "Bearer token-2"


async def test_retries_after_unauthorized(kind: type[AnyClient]):
    replica = AuthReplica()
    replica.replies[("POST", COLLECTIONS)] = lambda: httpx.Response(
        201, json={"name": "ducks"}
    )
    client = make_client(kind, replica)
    await call(client, "list_collections")

    replica.revoke()
    collection = await call(client, "create_collection", "ducks")
    assert collection.name == "ducks"

    first, _, retry = replica.requests[-3:]
    assert first.headers["Authorization"] == "Bearer token-1"
    assert retry.headers["Authorization"] == "Bearer token-2"
    assert retry.content == first.content != b""
    assert retry.headers["X-Request-ID"] == first.headers["X-Request-ID"]


async def test_retries_only_once(kind: type[AnyClient]):
    replica = AuthReplica()
    replica.rejecting = True
    client = make_client(kind, replica)
    with pytest.raises(NotAuthenticated, match="valid bearer token"):
        await call(client, "list_collections")
    assert replica.paths == ["/v1/db/reef/authenticate", COLLECTIONS] * 2


async def test_refresh_failure_returns_first_reply(
    kind: type[AnyClient], caplog: pytest.LogCaptureFixture
):
    replica = AuthReplica()
    client = make_client(kind, replica)
    await call(client, "list_collections")

    replica.revoke()
    replica.password = "changed"
    caplog.set_level(logging.DEBUG, logger="honu")
    with pytest.raises(NotAuthenticated, match="valid bearer token"):
        await call(client, "list_collections")

    assert "invalid username or password" in caplog.text
    assert "secret" not in caplog.text
    assert "token-1" not in caplog.text


async def test_stream(kind: type[AnyClient]):
    replica = AuthReplica()
    path = f"{COLLECTIONS}/ducks/obj"
    replica.replies[("GET", path)] = stream_reply
    client = make_client(kind, replica)
    assert await drain(client) == []

    replica.revoke()
    assert await drain(client) == []
    assert replica.issued == ["reef", "reef"]

    replica.rejecting = True
    with pytest.raises(NotAuthenticated, match="valid bearer token"):
        await drain(client)


async def test_head_unauthorized(kind: type[AnyClient]):
    replica = AuthReplica()
    client = make_client(kind, replica)
    path = f"{COLLECTIONS}/ducks/obj/{OBJECT}"
    replica.replies[("HEAD", path)] = lambda: httpx.Response(200)
    assert await call(client, "object_exists", "ducks", OBJECT) is ObjectState.LIVE

    replica.rejecting = True
    with pytest.raises(NotAuthenticated):
        await call(client, "object_exists", "ducks", OBJECT)


def test_threads_authenticate_once():
    replica = AuthReplica(delay=0.05)
    transport = httpx.MockTransport(replica)
    with Client(DSN, transport=transport) as client, ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda _: client.list_collections(), range(8)))
        assert replica.issued == ["reef"]

        # Requests that are all rejected with one token replace it once.
        replica.revoke()
        replica.gate = threading.Barrier(8, timeout=5).wait
        list(pool.map(lambda _: client.list_collections(), range(8)))
        assert replica.issued == ["reef", "reef"]


async def test_tasks_authenticate_once():
    replica = AuthReplica()
    barrier: asyncio.Barrier | None = None

    async def handler(request: httpx.Request) -> httpx.Response:
        # Yield, so that the other tasks run while this request is being answered.
        await asyncio.sleep(0.01)
        response = replica(request)
        if barrier is not None and response.status_code == 401:
            await barrier.wait()
        return response

    async with AsyncClient(DSN, transport=httpx.MockTransport(handler)) as client:
        await asyncio.gather(*(client.list_collections() for _ in range(8)))
        assert replica.issued == ["reef"]

        replica.revoke()
        barrier = asyncio.Barrier(8)
        async with asyncio.timeout(5):
            await asyncio.gather(*(client.list_collections() for _ in range(8)))
        assert replica.issued == ["reef", "reef"]
