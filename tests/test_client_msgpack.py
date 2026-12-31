"""
Test that the blocking and the asyncio clients send and accept msgpack, and JSON for
object metadata, which has no msgpack encoding.
"""

import inspect

from typing import Any

import httpx
import pytest

from mocks import Replies

from honu.api import CountReply
from honu.msgp import pack, unpack
from honu.client import Client, AsyncClient
from honu.metadata import Database, Collection
from honu.exceptions import JSON, LANI, MSGPACK, NotFound

DSN = "honu://localhost/reef?tlsmode=disable"
ULID = "01JZ8V0Q1R2S3T4V5W6X7Y8Z90"

type AnyClient = Client | AsyncClient

pytestmark = pytest.mark.anyio


@pytest.fixture(params=[Client, AsyncClient])
def kind(request: pytest.FixtureRequest) -> type[AnyClient]:
    return request.param


async def call(
    kind: type[AnyClient],
    reply: httpx.Response,
    method: str,
    *args: Any,  # noqa: ANN401 (pass-through)
) -> tuple[Any, httpx.Request]:
    """
    Calls a method of a msgpack client that gets the reply, and returns its result
    and the request that it sent.
    """
    handler = Replies([reply])
    client = kind(DSN, format="msgpack", transport=httpx.MockTransport(handler))
    result = getattr(client, method)(*args)
    if inspect.isawaitable(result):
        result = await result
    return result, handler.requests[0]


def msgpack_response(value: object, status_code: int = 200) -> httpx.Response:
    return httpx.Response(
        status_code, content=pack(value), headers={"Content-Type": MSGPACK}
    )


async def test_create_collection(kind: type[AnyClient]):
    created = Collection("ducks", id=ULID)
    result, request = await call(
        kind,
        msgpack_response(created.to_msgp(), 201),
        "create_collection",
        "ducks",
    )

    assert result == created
    assert request.headers["Content-Type"] == MSGPACK
    assert request.headers["Accept"] == MSGPACK
    assert Collection.from_msgp(unpack(request.content)) == Collection("ducks")


@pytest.mark.parametrize(
    "method,items",
    [
        pytest.param("list_databases", [Database("reef")], id="databases"),
        pytest.param("list_collections", [Collection("ducks")], id="collections"),
    ],
)
async def test_lists(
    kind: type[AnyClient], method: str, items: list[Database | Collection]
):
    reply = msgpack_response([item.to_msgp() for item in items])
    result, request = await call(kind, reply, method)

    assert result == items
    assert request.headers["Accept"] == MSGPACK


async def test_count_objects(kind: type[AnyClient]):
    reply = msgpack_response(CountReply(3).to_msgp())
    result, request = await call(kind, reply, "count_objects", "ducks")

    assert result == 3
    assert request.headers["Accept"] == MSGPACK


async def test_object_metadata_is_json(kind: type[AnyClient]):
    reply = httpx.Response(201, json={"oid": ULID, "mime": "text/plain"})
    result, request = await call(
        kind, reply, "create_object", "ducks", b"quack", "text/plain"
    )

    assert result.object_id == ULID
    assert request.headers["Accept"] == JSON
    assert request.headers["Content-Type"] == "text/plain"
    assert request.content == b"quack"


async def test_streams_are_lani(kind: type[AnyClient]):
    handler = Replies([httpx.Response(404, json={"error": "no collection"})])
    client = kind(DSN, format="msgpack", transport=httpx.MockTransport(handler))
    with pytest.raises(NotFound, match="no collection"):
        if isinstance(client, AsyncClient):
            [obj async for obj in client.list_objects("ducks")]
        else:
            list(client.list_objects("ducks"))

    assert handler.requests[0].headers["Accept"] == LANI
