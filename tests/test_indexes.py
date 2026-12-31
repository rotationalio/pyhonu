"""
Test the index methods of the blocking and the asyncio clients against a mock
transport.
"""

import json
import inspect

from typing import Any
from dataclasses import replace

import httpx
import pytest

from mocks import Replies

from honu.lani import marshal, unmarshal
from honu.msgp import pack, unpack
from honu.client import Client, AsyncClient
from honu.metadata import Field, Index, FieldType, IndexType
from honu.exceptions import (
    JSON,
    LANI,
    MSGPACK,
    APIError,
    NotFound,
    NoDatabase,
    AlreadyExists,
    InvalidRequest,
)

DSN = "honu://localhost/reef?tlsmode=disable"
INDEXES = "/v1/db/reef/clct/ducks/idx"
ULID = "01JZ8V0Q1R2S3T4V5W6X7Y8Z90"

TAGS = Index("tag", IndexType.UNIQUE, Field("tag", FieldType.STRING))
STORED = replace(TAGS, id=ULID)

type AnyClient = Client | AsyncClient

pytestmark = pytest.mark.anyio


@pytest.fixture(params=[Client, AsyncClient])
def kind(request: pytest.FixtureRequest) -> type[AnyClient]:
    return request.param


@pytest.fixture(params=[LANI, JSON, MSGPACK], ids=["lani", "json", "msgpack"])
def format(request: pytest.FixtureRequest) -> str:
    return request.param


async def call(
    kind: type[AnyClient],
    reply: httpx.Response,
    method: str,
    *args: Any,  # noqa: ANN401 (pass-through)
    format: str = LANI,
) -> tuple[Any, httpx.Request]:
    """
    Calls a method of a client that gets the reply, and returns its result and the
    request that it sent.
    """
    handler = Replies([reply])
    client = kind(DSN, format=format, transport=httpx.MockTransport(handler))
    result = getattr(client, method)(*args)
    if inspect.isawaitable(result):
        result = await result
    return result, handler.requests[0]


def index_reply(format: str, index: Index, status_code: int = 200) -> httpx.Response:
    if format == LANI:
        content = marshal(index)
    elif format == MSGPACK:
        content = pack(index.to_msgp())
    else:
        return httpx.Response(status_code, json=index.to_json())
    return httpx.Response(
        status_code, content=content, headers={"Content-Type": format}
    )


def list_reply(format: str, indexes: list[Index]) -> httpx.Response:
    if format == LANI:
        content = b"".join(marshal(index) for index in indexes)
    elif format == MSGPACK:
        content = pack([index.to_msgp() for index in indexes])
    else:
        return httpx.Response(200, json=[index.to_json() for index in indexes])
    return httpx.Response(200, content=content, headers={"Content-Type": format})


def body(request: httpx.Request) -> Index:
    """
    Returns the index in the body of a request.
    """
    content_type = request.headers["Content-Type"]
    if content_type == LANI:
        return unmarshal(request.content, Index)
    if content_type == MSGPACK:
        return Index.from_msgp(unpack(request.content))
    return Index.from_json(json.loads(request.content))


async def test_list_indexes(kind: type[AnyClient], format: str):
    reply = list_reply(format, [STORED])
    result, request = await call(kind, reply, "list_indexes", "ducks", format=format)

    assert result == [STORED]
    assert (request.method, request.url.path) == ("GET", INDEXES)
    assert request.headers["Accept"] == format


async def test_create_index(kind: type[AnyClient], format: str):
    reply = index_reply(format, STORED, 201)
    result, request = await call(
        kind, reply, "create_index", "ducks", TAGS, format=format
    )

    assert result == STORED
    assert (request.method, request.url.path) == ("POST", INDEXES)
    assert request.headers["Content-Type"] == format
    assert body(request) == TAGS


async def test_retrieve_index(kind: type[AnyClient], format: str):
    reply = index_reply(format, STORED)
    result, request = await call(
        kind, reply, "retrieve_index", "ducks", "tag", format=format
    )

    assert result == STORED
    assert (request.method, request.url.path) == ("GET", f"{INDEXES}/tag")


@pytest.mark.parametrize(
    "index,identifier",
    [
        pytest.param(STORED, ULID, id="by-id"),
        pytest.param(TAGS, "tag", id="by-name"),
    ],
)
async def test_update_index(
    kind: type[AnyClient], format: str, index: Index, identifier: str
):
    reply = index_reply(format, STORED)
    result, request = await call(
        kind, reply, "update_index", "ducks", index, format=format
    )

    assert result == STORED
    assert (request.method, request.url.path) == ("PUT", f"{INDEXES}/{identifier}")
    assert body(request) == index


@pytest.mark.parametrize(
    "method,args,verb,path",
    [
        pytest.param("delete_index", ("tag",), "DELETE", f"{INDEXES}/tag", id="delete"),
        pytest.param("reindex", ("tag",), "POST", f"{INDEXES}/tag/reindex", id="one"),
        pytest.param("reindex", (), "POST", f"{INDEXES}/reindex", id="all"),
    ],
)
async def test_no_content(
    kind: type[AnyClient],
    method: str,
    args: tuple[str, ...],
    verb: str,
    path: str,
):
    result, request = await call(kind, httpx.Response(204), method, "ducks", *args)

    assert result is None
    assert (request.method, request.url.path) == (verb, path)
    assert request.content == b""


async def test_names_are_escaped(kind: type[AnyClient]):
    _, request = await call(
        kind, index_reply(LANI, STORED), "retrieve_index", "café", "a/b"
    )

    assert request.url.raw_path == b"/v1/db/reef/clct/caf%C3%A9/idx/a%2Fb"


@pytest.mark.parametrize(
    "status_code,error",
    [
        pytest.param(400, APIError, id="immutable"),
        pytest.param(404, NotFound, id="not-found"),
        pytest.param(409, AlreadyExists, id="unique-violation"),
    ],
)
async def test_errors(kind: type[AnyClient], status_code: int, error: type[APIError]):
    reply = httpx.Response(status_code, json={"success": False, "error": "no"})
    with pytest.raises(error) as excinfo:
        await call(kind, reply, "create_index", "ducks", TAGS)

    assert excinfo.value.status_code == status_code


@pytest.mark.parametrize(
    "method,args",
    [
        pytest.param("list_indexes", ("",), id="list-no-collection"),
        pytest.param("retrieve_index", ("ducks", ""), id="retrieve"),
        pytest.param("delete_index", ("ducks", ""), id="delete"),
        pytest.param("reindex", ("ducks", ""), id="reindex-empty"),
        pytest.param("update_index", ("ducks", Index("")), id="update-no-id-or-name"),
    ],
)
async def test_invalid_request(
    kind: type[AnyClient], method: str, args: tuple[object, ...]
):
    handler = Replies([])
    client = kind(DSN, transport=httpx.MockTransport(handler))
    with pytest.raises(InvalidRequest):
        result = getattr(client, method)(*args)
        if inspect.isawaitable(result):
            await result

    assert not handler.requests


async def test_no_database(kind: type[AnyClient]):
    client = kind(
        "honu://localhost?tlsmode=disable",
        transport=httpx.MockTransport(Replies([])),
    )
    with pytest.raises(NoDatabase):
        result = client.list_indexes("ducks")
        if inspect.isawaitable(result):
            await result
