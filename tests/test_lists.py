"""
Tests for list_objects and list_versions in both clients, against a mock transport
whose reply sends its body in chunks, so the tests can see when the client reads each
chunk and whether it closes the reply.
"""

import re
import asyncio

from typing import Any
from collections.abc import Callable, Iterable, Iterator, AsyncIterator

import httpx
import pytest

from mocks import Replies

from honu.api import StreamStatus
from honu.client import Client, AsyncClient, ObjectStream, AsyncObjectStream
from honu.objects import Object
from honu.request import DEFAULT_FORMAT
from honu.streams import encode_object_stream
from honu.metadata import Scalar, Version, Metadata
from honu.exceptions import (
    JSON,
    APIError,
    NotFound,
    NoDatabase,
    RequestFailed,
    InvalidRequest,
    UnexpectedContentType,
)
from honu.lani.exceptions import LaniTruncated, LaniUnknownCode, LaniTrailingData

DSN = "honu://localhost/reef?tlsmode=disable"
NO_DATABASE_DSN = "honu://localhost?tlsmode=disable"
LANI = "application/honu+lani"
OBJECT_ID = "01KCDH9B8XQ0A1N7V5JZQ2R3T0"
START_ID = "01KCDH9B8XQ0A1N7V5JZQ2R3S4"
OBJECTS_PATH = "/v1/db/reef/clct/ducks/obj"

OBJECTS = [
    Object(
        Metadata(object_id=OBJECT_ID, version=Version(Scalar(1, 2)), mime="text/plain"),
        b"quack",
    ),
    Object(
        Metadata(object_id=START_ID, version=Version(Scalar(1, 1)), mime="text/plain"),
        b"honk",
    ),
]
STATUS = StreamStatus(code=200, message="", count=2)
STREAM = encode_object_stream(OBJECTS, STATUS)
STATUS_ONLY = encode_object_stream([], STATUS)


class Body(httpx.SyncByteStream, httpx.AsyncByteStream):
    """
    The body of a mock reply, sent in chunks to the blocking or the asyncio client. It
    records how many chunks the client has read, and whether the client closed the
    reply.
    """

    def __init__(self, chunks: Iterable[bytes | Exception]) -> None:
        self.chunks = list(chunks)
        self.read = 0
        self.closed = False

    def __iter__(self) -> Iterator[bytes]:
        for chunk in self.chunks:
            if isinstance(chunk, Exception):
                raise chunk
            self.read += 1
            yield chunk

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self:
            yield chunk

    def close(self) -> None:
        self.closed = True

    async def aclose(self) -> None:
        self.closed = True


def frames(data: bytes = STREAM) -> list[bytes]:
    """
    Returns a stream split into one chunk for each frame: each object frame, then
    the status frame.
    """
    status = len(data) - len(STATUS_ONLY)
    first = len(encode_object_stream(OBJECTS[:1], STATUS)) - len(STATUS_ONLY)
    return [data[:first], data[first:status], data[status:]]


def stream_reply(
    body: Body, content_type: str = LANI, status: int = 200
) -> httpx.Response:
    return httpx.Response(status, headers={"Content-Type": content_type}, stream=body)


def mock_client(
    handler: Replies, dsn: str = DSN, format: str = DEFAULT_FORMAT
) -> Client:
    return Client(dsn, format=format, transport=httpx.MockTransport(handler))


def mock_async_client(
    handler: Replies, dsn: str = DSN, format: str = DEFAULT_FORMAT
) -> AsyncClient:
    return AsyncClient(dsn, format=format, transport=httpx.MockTransport(handler))


async def collect(objects: AsyncObjectStream) -> list[Object]:
    return [obj async for obj in objects]


##########################################################################
## Requests
##########################################################################

# Each list method, its arguments, and the path and query of its request.
REQUESTS = [
    pytest.param("list_objects", ("ducks",), {}, OBJECTS_PATH, {}, id="objects"),
    pytest.param(
        "list_objects",
        ("ducks",),
        {"start": START_ID.lower(), "tombstones": True, "destroyed": True},
        OBJECTS_PATH,
        {"start": START_ID, "tombstones": "true", "destroyed": "true"},
        id="objects-options",
    ),
    pytest.param(
        "list_objects",
        ("ducks",),
        {"tombstones": False, "destroyed": False},
        OBJECTS_PATH,
        {},
        id="objects-false-options",
    ),
    pytest.param(
        "list_versions",
        ("ducks", OBJECT_ID),
        {},
        f"{OBJECTS_PATH}/{OBJECT_ID}/ver",
        {},
        id="versions",
    ),
]


def check_request(request: httpx.Request, path: str, params: dict[str, str]):
    """
    A list is a GET of its path that accepts only lani, whatever the client's format.
    """
    assert request.method == "GET"
    assert request.url.path == path
    assert dict(request.url.params) == params
    assert request.headers["Accept"] == LANI
    assert request.content == b""


@pytest.mark.parametrize("name,args,kwargs,path,params", REQUESTS)
def test_requests(
    name: str,
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
    path: str,
    params: dict[str, str],
):
    handler = Replies([stream_reply(Body([STREAM]))])
    with mock_client(handler) as client:
        assert list(getattr(client, name)(*args, **kwargs)) == OBJECTS
    check_request(handler.requests[0], path, params)


def test_streams_accept_lani_with_json_format():
    """
    Streams are always lani, whatever format the client sends and accepts for its
    other requests.
    """
    handler = Replies([stream_reply(Body([STREAM]))])
    with mock_client(handler, format=JSON) as client:
        assert list(client.list_objects("ducks")) == OBJECTS
    assert handler.requests[0].headers["Accept"] == LANI


@pytest.mark.anyio
@pytest.mark.parametrize("name,args,kwargs,path,params", REQUESTS)
async def test_async_requests(
    name: str,
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
    path: str,
    params: dict[str, str],
):
    handler = Replies([stream_reply(Body([STREAM]))])
    async with mock_async_client(handler) as client:
        assert await collect(getattr(client, name)(*args, **kwargs)) == OBJECTS
    check_request(handler.requests[0], path, params)


# Each list method with an invalid argument, and the message of its error.
INVALID_REQUESTS = [
    pytest.param("list_objects", ("",), {}, "collection", id="no-collection"),
    pytest.param(
        "list_objects", ("ducks",), {"start": "duck"}, "ULID", id="invalid-start"
    ),
    pytest.param(
        "list_objects", ("ducks",), {"start": ""}, "needs an ID", id="empty-start"
    ),
    pytest.param("list_versions", ("ducks", "duck"), {}, "ULID", id="versions"),
]


@pytest.mark.parametrize("name,args,kwargs,message", INVALID_REQUESTS)
def test_invalid_requests(
    name: str, args: tuple[Any, ...], kwargs: dict[str, Any], message: str
):
    """
    An invalid argument raises when the method is called, without a request.
    """
    handler = Replies([])
    client = mock_client(handler)
    with client, pytest.raises(InvalidRequest, match=message):
        getattr(client, name)(*args, **kwargs)
    assert handler.requests == []


@pytest.mark.anyio
@pytest.mark.parametrize("name,args,kwargs,message", INVALID_REQUESTS)
async def test_async_invalid_requests(
    name: str, args: tuple[Any, ...], kwargs: dict[str, Any], message: str
):
    handler = Replies([])
    async with mock_async_client(handler) as client:
        with pytest.raises(InvalidRequest, match=message):
            getattr(client, name)(*args, **kwargs)
    assert handler.requests == []


# Each list method and its arguments.
METHODS = [
    pytest.param("list_objects", ("ducks",), id="objects"),
    pytest.param("list_versions", ("ducks", OBJECT_ID), id="versions"),
]


@pytest.mark.parametrize("name,args", METHODS)
def test_no_database(name: str, args: tuple[Any, ...]):
    handler = Replies([])
    client = mock_client(handler, NO_DATABASE_DSN)
    with client, pytest.raises(NoDatabase):
        getattr(client, name)(*args)
    assert handler.requests == []


@pytest.mark.anyio
@pytest.mark.parametrize("name,args", METHODS)
async def test_async_no_database(name: str, args: tuple[Any, ...]):
    handler = Replies([])
    async with mock_async_client(handler, NO_DATABASE_DSN) as client:
        with pytest.raises(NoDatabase):
            getattr(client, name)(*args)
    assert handler.requests == []


##########################################################################
## Streams
##########################################################################


def test_list_objects():
    body = Body(frames())
    handler = Replies([stream_reply(body)])
    with mock_client(handler) as client:
        objects = client.list_objects("ducks")
        assert isinstance(objects, ObjectStream)
        assert objects.status is None
        assert list(objects) == OBJECTS
        assert objects.status == STATUS
        assert body.closed

        # A stream that has ended stays ended.
        assert list(objects) == []
    assert len(handler.requests) == 1


@pytest.mark.anyio
async def test_async_list_objects():
    body = Body(frames())
    handler = Replies([stream_reply(body)])
    async with mock_async_client(handler) as client:
        objects = client.list_objects("ducks")
        assert isinstance(objects, AsyncObjectStream)
        assert objects.status is None
        assert await collect(objects) == OBJECTS
        assert objects.status == STATUS
        assert body.closed
        assert await collect(objects) == []
    assert len(handler.requests) == 1


def test_list_status_only():
    body = Body([STATUS_ONLY])
    with mock_client(Replies([stream_reply(body)])) as client:
        objects = client.list_objects("ducks")
        assert list(objects) == []
        assert objects.status == STATUS
    assert body.closed


@pytest.mark.anyio
async def test_async_list_status_only():
    body = Body([STATUS_ONLY])
    async with mock_async_client(Replies([stream_reply(body)])) as client:
        objects = client.list_objects("ducks")
        assert await collect(objects) == []
        assert objects.status == STATUS
    assert body.closed


def test_request_sent_on_iteration():
    """
    The request is sent when the iteration starts, and a stream closed before then
    sends none.
    """
    handler = Replies([stream_reply(Body([STREAM]))])
    with mock_client(handler) as client:
        objects = client.list_objects("ducks")
        assert handler.requests == []
        assert next(objects) == OBJECTS[0]
        assert len(handler.requests) == 1

        unsent = client.list_objects("ducks")
        unsent.close()
        assert list(unsent) == []
    assert len(handler.requests) == 1


@pytest.mark.anyio
async def test_async_request_sent_on_iteration():
    handler = Replies([stream_reply(Body([STREAM]))])
    async with mock_async_client(handler) as client:
        objects = client.list_objects("ducks")
        assert handler.requests == []
        assert await anext(objects) == OBJECTS[0]
        assert len(handler.requests) == 1

        unsent = client.list_objects("ducks")
        await unsent.aclose()
        assert await collect(unsent) == []
    assert len(handler.requests) == 1


def test_objects_arrive_before_the_end():
    """
    Each object is returned once its frame arrives, before the rest of the stream.
    """
    body = Body(frames())
    with mock_client(Replies([stream_reply(body)])) as client:
        objects = client.list_objects("ducks")
        assert next(objects) == OBJECTS[0]
        assert body.read == 1
        assert next(objects) == OBJECTS[1]
        assert body.read == 2
        assert objects.status is None
        with pytest.raises(StopIteration):
            next(objects)
        assert objects.status == STATUS


@pytest.mark.anyio
async def test_async_objects_arrive_before_the_end():
    body = Body(frames())
    async with mock_async_client(Replies([stream_reply(body)])) as client:
        objects = client.list_objects("ducks")
        assert await anext(objects) == OBJECTS[0]
        assert body.read == 1
        assert await anext(objects) == OBJECTS[1]
        assert body.read == 2
        assert objects.status is None
        with pytest.raises(StopAsyncIteration):
            await anext(objects)
        assert objects.status == STATUS


def test_stop_early():
    """
    A for loop that stops early closes the reply, once the stream is not used.
    """
    body = Body(frames())
    with mock_client(Replies([stream_reply(body)])) as client:
        for obj in client.list_objects("ducks"):
            assert obj == OBJECTS[0]
            break
        assert body.read == 1
        assert body.closed


@pytest.mark.anyio
async def test_async_stop_early():
    """
    An async for loop that stops early leaves the event loop to close the reply,
    which it does once the stream is not used and the loop runs again.
    """
    body = Body(frames())
    async with mock_async_client(Replies([stream_reply(body)])) as client:
        async for obj in client.list_objects("ducks"):
            assert obj == OBJECTS[0]
            break
        assert body.read == 1
        for _ in range(10):
            if body.closed:
                break
            await asyncio.sleep(0)
        assert body.closed


def test_close():
    body = Body(frames())
    with mock_client(Replies([stream_reply(body)])) as client:
        objects = client.list_objects("ducks")
        assert next(objects) == OBJECTS[0]
        objects.close()
        assert body.closed
        objects.close()
        assert list(objects) == []


@pytest.mark.anyio
async def test_async_close():
    body = Body(frames())
    async with mock_async_client(Replies([stream_reply(body)])) as client:
        objects = client.list_objects("ducks")
        assert await anext(objects) == OBJECTS[0]
        await objects.aclose()
        assert body.closed
        await objects.aclose()
        assert await collect(objects) == []


def test_context_manager():
    body = Body(frames())
    with mock_client(Replies([stream_reply(body)])) as client:
        with client.list_objects("ducks") as objects:
            assert next(objects) == OBJECTS[0]
            assert not body.closed
        assert body.closed


@pytest.mark.anyio
async def test_async_context_manager():
    body = Body(frames())
    async with mock_async_client(Replies([stream_reply(body)])) as client:
        async with client.list_objects("ducks") as objects:
            assert await anext(objects) == OBJECTS[0]
            assert not body.closed
        assert body.closed


##########################################################################
## Errors
##########################################################################

# The chunks of a stream that is cut short or malformed, and the error it raises.
BROKEN_STREAMS = [
    pytest.param([], LaniTruncated, "before its status frame", id="empty"),
    pytest.param(
        frames()[:2], LaniTruncated, "before its status frame", id="no-status"
    ),
    pytest.param([STREAM[:-1]], LaniTruncated, "incomplete frame", id="in-frame"),
    pytest.param(
        [STREAM + b"\x01"],
        LaniTrailingData,
        "follow the status frame",
        id="trailing-chunk",
    ),
    pytest.param(
        [STREAM, b"\x01"],
        LaniTrailingData,
        "follows the status frame",
        id="trailing-data",
    ),
    pytest.param([b"\x03\x00"], LaniUnknownCode, "is not the kind", id="unknown-kind"),
    pytest.param(
        [frames()[0], httpx.RemoteProtocolError("stream reset")],
        RequestFailed,
        "stream reset",
        id="connection",
    ),
]


@pytest.mark.parametrize("chunks,error,message", BROKEN_STREAMS)
def test_broken_streams(
    chunks: list[bytes | Exception], error: type[Exception], message: str
):
    """
    A stream that is cut short or malformed raises, so a partial list is never
    mistaken for a complete one, and the reply is closed.
    """
    body = Body(chunks)
    client = mock_client(Replies([stream_reply(body)]))
    with client, pytest.raises(error, match=message):
        list(client.list_objects("ducks"))
    assert body.closed


@pytest.mark.anyio
@pytest.mark.parametrize("chunks,error,message", BROKEN_STREAMS)
async def test_async_broken_streams(
    chunks: list[bytes | Exception], error: type[Exception], message: str
):
    body = Body(chunks)
    async with mock_async_client(Replies([stream_reply(body)])) as client:
        with pytest.raises(error, match=message):
            await collect(client.list_objects("ducks"))
    assert body.closed


# A status frame that ends a stream early, and the error it raises.
ERROR_STATUSES = [
    pytest.param(
        StreamStatus(code=500, message="internal server error", count=1),
        APIError,
        "[500] internal server error",
        id="server-error",
    ),
    pytest.param(
        StreamStatus(code=404, message="", count=1),
        NotFound,
        "[404] Not Found",
        id="not-found",
    ),
]


@pytest.mark.parametrize("status,error,message", ERROR_STATUSES)
def test_error_status(status: StreamStatus, error: type[APIError], message: str):
    """
    A replica that ends the stream early sends the error in its status frame, which
    is raised after the objects that were sent.
    """
    body = Body([encode_object_stream(OBJECTS[:1], status)])
    with mock_client(Replies([stream_reply(body)])) as client:
        objects = client.list_objects("ducks")
        assert next(objects) == OBJECTS[0]
        with pytest.raises(error) as info:
            next(objects)
        assert str(info.value) == message
        assert objects.status == status
    assert body.closed


@pytest.mark.anyio
@pytest.mark.parametrize("status,error,message", ERROR_STATUSES)
async def test_async_error_status(
    status: StreamStatus, error: type[APIError], message: str
):
    body = Body([encode_object_stream(OBJECTS[:1], status)])
    async with mock_async_client(Replies([stream_reply(body)])) as client:
        objects = client.list_objects("ducks")
        assert await anext(objects) == OBJECTS[0]
        with pytest.raises(error) as info:
            await anext(objects)
        assert str(info.value) == message
        assert objects.status == status
    assert body.closed


# A reply that is not 2xx or not lani, as a function of its body, and its error.
REPLY_ERRORS = [
    pytest.param(
        lambda body: stream_reply(body, "application/json", 404),
        NotFound,
        "[404] collection not found",
        id="not-found",
    ),
    pytest.param(
        lambda body: stream_reply(body, "application/json"),
        UnexpectedContentType,
        '"application/json"',
        id="json",
    ),
    pytest.param(
        lambda body: stream_reply(body, ""),
        UnexpectedContentType,
        '""',
        id="no-content-type",
    ),
    pytest.param(
        lambda _: stream_reply(Body([httpx.ReadError("connection lost")]), status=500),
        RequestFailed,
        "connection lost",
        id="read-error",
    ),
]


@pytest.mark.parametrize("reply,error,message", REPLY_ERRORS)
def test_reply_errors(
    reply: Callable[[Body], httpx.Response], error: type[Exception], message: str
):
    """
    A reply that is not 2xx, or not lani, raises at the first iteration, and the
    reply is closed. So does a connection that fails while an error reply is read.
    """
    response = reply(Body([b'{"success":false,"error":"collection not found"}']))
    client = mock_client(Replies([response]))
    with client, pytest.raises(error, match=re.escape(message)):
        next(client.list_objects("ducks"))
    assert response.is_closed


@pytest.mark.anyio
@pytest.mark.parametrize("reply,error,message", REPLY_ERRORS)
async def test_async_reply_errors(
    reply: Callable[[Body], httpx.Response], error: type[Exception], message: str
):
    response = reply(Body([b'{"success":false,"error":"collection not found"}']))
    async with mock_async_client(Replies([response])) as client:
        with pytest.raises(error, match=re.escape(message)):
            await anext(client.list_objects("ducks"))
    assert response.is_closed
