"""
Test the index and query methods of the blocking and the asyncio clients against a mock
transport.
"""

import json
import math
import inspect

from enum import IntEnum, StrEnum
from uuid import UUID
from typing import Any
from datetime import UTC, date, datetime, timezone, timedelta
from dataclasses import replace

import httpx
import pytest

from mocks import Replies

from honu.api import StreamStatus
from honu.lani import Timestamp, marshal, unmarshal
from honu.msgp import pack, unpack
from honu.client import Client, AsyncClient, AsyncObjectStream
from honu.indexes import IndexValue, format_value
from honu.objects import Object
from honu.streams import encode_object_stream
from honu.metadata import Field, Index, Metadata, FieldType, IndexType
from honu.exceptions import (
    JSON,
    LANI,
    MSGPACK,
    APIError,
    NotFound,
    HonuError,
    NoDatabase,
    AlreadyExists,
    InvalidRequest,
)
from honu.lani.exceptions import LaniUnrepresentableTime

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


##########################################################################
## Queries
##########################################################################

RESULTS = f"{INDEXES}/tag/obj"
OBJECTS = [
    Object(Metadata(object_id=ULID, mime="application/json"), b'{"tag": "a1"}'),
    Object(Metadata(object_id=ULID, mime="application/json"), b'{"tag": "a2"}'),
]


def results_reply(objects: list[Object] = OBJECTS) -> httpx.Response:
    status = StreamStatus(code=200, count=len(objects))
    content = encode_object_stream(objects, status)
    return httpx.Response(200, content=content, headers={"Content-Type": LANI})


async def query(
    kind: type[AnyClient],
    reply: httpx.Response,
    **kwargs: Any,  # noqa: ANN401 (pass-through)
) -> tuple[list[Object], httpx.Request]:
    """
    Returns the objects of a query of the tag index and the request that it sent.
    """
    handler = Replies([reply])
    client = kind(DSN, transport=httpx.MockTransport(handler))
    stream = client.query_index("ducks", "tag", **kwargs)
    if isinstance(stream, AsyncObjectStream):
        objects = [obj async for obj in stream]
    else:
        objects = list(stream)
    return objects, handler.requests[0]


@pytest.mark.parametrize(
    "kwargs,params",
    [
        pytest.param({}, {}, id="all"),
        pytest.param({"value": "a1"}, {"value": "a1"}, id="value"),
        pytest.param({"value": ""}, {"value": ""}, id="empty-value"),
        pytest.param({"value": 0}, {"value": "0"}, id="zero-value"),
        pytest.param({"value": False}, {"value": "false"}, id="false-value"),
        pytest.param({"prefix": "a"}, {"prefix": "a"}, id="prefix"),
        pytest.param(
            {"start": 10, "end": 20}, {"start": "10", "end": "20"}, id="range"
        ),
        pytest.param({"start": 10}, {"start": "10"}, id="start-only"),
        pytest.param({"end": 20}, {"end": "20"}, id="end-only"),
        pytest.param({"data": False}, {"data": "false"}, id="no-data"),
        pytest.param({"value": b"\xfb\xef"}, {"value": "++8="}, id="base64"),
    ],
)
async def test_query_index(
    kind: type[AnyClient], kwargs: dict[str, Any], params: dict[str, str]
):
    objects, request = await query(kind, results_reply(), **kwargs)

    assert objects == OBJECTS
    assert (request.method, request.url.path) == ("GET", RESULTS)
    assert dict(request.url.params) == params
    assert request.headers["Accept"] == LANI


@pytest.mark.parametrize(
    "status_code,error",
    [
        pytest.param(400, APIError, id="bad-query"),
        pytest.param(404, NotFound, id="no-index"),
    ],
)
async def test_query_errors(
    kind: type[AnyClient], status_code: int, error: type[APIError]
):
    reply = httpx.Response(status_code, json={"success": False, "error": "no"})
    with pytest.raises(error) as excinfo:
        await query(kind, reply, value="a1")

    assert excinfo.value.status_code == status_code


async def lookup(
    kind: type[AnyClient],
    handler: Replies,
    value: Any,  # noqa: ANN401 (the tests pass values of the wrong type)
) -> Object:
    client = kind(DSN, transport=httpx.MockTransport(handler))
    result = client.lookup_unique("ducks", "tag", value)
    if inspect.isawaitable(result):
        return await result
    return result


@pytest.mark.parametrize(
    "objects",
    [
        pytest.param(OBJECTS[:1], id="one"),
        pytest.param(OBJECTS, id="first-of-many"),
    ],
)
async def test_lookup_unique(kind: type[AnyClient], objects: list[Object]):
    handler = Replies([results_reply(objects)])

    assert await lookup(kind, handler, "a1") == objects[0]
    assert handler.requests[0].url.path == RESULTS
    assert dict(handler.requests[0].url.params) == {"value": "a1"}


async def test_lookup_unique_not_found(kind: type[AnyClient]):
    with pytest.raises(NotFound, match="no object has the value"):
        await lookup(kind, Replies([results_reply([])]), "a1")


@pytest.mark.parametrize(
    "value",
    [
        pytest.param(None, id="none"),
        pytest.param(["a1"], id="list"),
    ],
)
async def test_lookup_unique_invalid(kind: type[AnyClient], value: object):
    handler = Replies([])
    with pytest.raises(InvalidRequest):
        await lookup(kind, handler, value)

    assert handler.requests == []


@pytest.mark.parametrize(
    "index_id,kwargs,error",
    [
        pytest.param("", {"value": "a1"}, InvalidRequest, id="no-index"),
        pytest.param("tag", {"value": {"a": 1}}, InvalidRequest, id="bad-type"),
        pytest.param(
            "tag",
            {"start": datetime(2026, 1, 1)},
            LaniUnrepresentableTime,
            id="no-time-zone",
        ),
    ],
)
def test_query_invalid(
    kind: type[AnyClient],
    index_id: str,
    kwargs: dict[str, Any],
    error: type[HonuError],
):
    handler = Replies([])
    client = kind(DSN, transport=httpx.MockTransport(handler))
    with pytest.raises(error):
        client.query_index("ducks", index_id, **kwargs)

    assert handler.requests == []


##########################################################################
## Values
##########################################################################


class Color(StrEnum):
    GREEN = "green"


class Size(IntEnum):
    LARGE = 3


@pytest.mark.parametrize(
    "value,text",
    [
        pytest.param("tag a/1", "tag a/1", id="str"),
        pytest.param(Color.GREEN, "green", id="str-enum"),
        pytest.param(b"honu", "aG9udQ==", id="bytes"),
        pytest.param(bytearray(b"honu"), "aG9udQ==", id="bytearray"),
        pytest.param(True, "true", id="true"),
        pytest.param(False, "false", id="false"),
        pytest.param(-42, "-42", id="int"),
        pytest.param(2**64 - 1, "18446744073709551615", id="uint64"),
        pytest.param(Size.LARGE, "3", id="int-enum"),
        pytest.param(
            UUID("018F4E5A-9C1B-7D2E-8F3A-4B5C6D7E8F90"),
            "018f4e5a-9c1b-7d2e-8f3a-4b5c6d7e8f90",
            id="uuid",
        ),
        pytest.param(
            datetime(2025, 9, 16, 12, tzinfo=UTC), "2025-09-16T12:00:00Z", id="time"
        ),
        pytest.param(
            datetime(2025, 9, 16, 8, 0, 0, 500000, timezone(timedelta(hours=-4))),
            "2025-09-16T12:00:00.5Z",
            id="time-zone",
        ),
        pytest.param(
            Timestamp.parse("2025-09-16T12:00:00.123456789Z"),
            "2025-09-16T12:00:00.123456789Z",
            id="timestamp",
        ),
        # The floats are as Go's strconv.FormatFloat(f, 'g', -1, 64) writes them.
        pytest.param(0.0, "0", id="zero"),
        pytest.param(-0.0, "-0", id="negative-zero"),
        pytest.param(1.0, "1", id="whole"),
        pytest.param(-1.5, "-1.5", id="negative"),
        pytest.param(100.0, "100", id="hundred"),
        pytest.param(123456.0, "123456", id="below-exponent"),
        pytest.param(1000000.0, "1e+06", id="exponent"),
        pytest.param(1234567.5, "1.2345675e+06", id="exponent-digits"),
        pytest.param(0.0001, "0.0001", id="small"),
        pytest.param(0.00001, "1e-05", id="small-exponent"),
        pytest.param(1.5e-7, "1.5e-07", id="smaller"),
        pytest.param(1e100, "1e+100", id="large"),
        pytest.param(math.inf, "+Inf", id="infinity"),
        pytest.param(-math.inf, "-Inf", id="negative-infinity"),
        pytest.param(math.nan, "NaN", id="nan"),
    ],
)
def test_format_value(value: IndexValue, text: str):
    assert format_value(value) == text


@pytest.mark.parametrize(
    "value",
    [
        pytest.param(None, id="none"),
        pytest.param(["a"], id="list"),
        pytest.param(date(2025, 9, 16), id="date"),
    ],
)
def test_format_value_invalid(value: Any):  # noqa: ANN401 (wrong types)
    with pytest.raises(InvalidRequest, match="an index value cannot be a"):
        format_value(value)
