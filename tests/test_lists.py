"""
Tests for list_objects and list_versions, against a mock transport whose reply sends
its body in chunks, so the tests can see when the client reads each chunk and whether
it closes the reply.
"""

import re

from typing import Any
from collections.abc import Iterable, Iterator

import httpx
import pytest

from mocks import Replies

from honu.api import StreamStatus
from honu.client import Client, ObjectStream
from honu.objects import Object
from honu.streams import encode_object_stream
from honu.metadata import Scalar, Version, Metadata
from honu.exceptions import (
    APIError,
    NotFound,
    NoDatabase,
    RequestFailed,
    InvalidRequest,
    UnexpectedContentType,
)
from honu.lani.exceptions import LaniTruncated, LaniUnknownCode, LaniTrailingData

DSN = "honu://localhost/reef?tlsmode=disable"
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


class Body(httpx.SyncByteStream):
    """
    The body of a mock reply, sent in chunks. It records how many chunks the client
    has read, and whether the client closed the reply.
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

    def close(self) -> None:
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


def mock_client(handler: Replies, dsn: str = DSN) -> Client:
    return Client(dsn, transport=httpx.MockTransport(handler))


##########################################################################
## Requests
##########################################################################


@pytest.mark.parametrize(
    "name,args,kwargs,path,params",
    [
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
    ],
)
def test_requests(
    name: str,
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
    path: str,
    params: dict[str, str],
):
    """
    A list is a GET of its path that accepts only lani, whatever the client's format.
    """
    handler = Replies([stream_reply(Body([STREAM]))])
    with mock_client(handler) as client:
        assert list(getattr(client, name)(*args, **kwargs)) == OBJECTS

    request = handler.requests[0]
    assert request.method == "GET"
    assert request.url.path == path
    assert dict(request.url.params) == params
    assert request.headers["Accept"] == LANI
    assert request.content == b""


@pytest.mark.parametrize(
    "name,args,kwargs,error,message",
    [
        pytest.param(
            "list_objects", ("",), {}, InvalidRequest, "collection", id="no-collection"
        ),
        pytest.param(
            "list_objects",
            ("ducks",),
            {"start": "duck"},
            InvalidRequest,
            "ULID",
            id="invalid-start",
        ),
        pytest.param(
            "list_objects",
            ("ducks",),
            {"start": ""},
            InvalidRequest,
            "needs an ID",
            id="empty-start",
        ),
        pytest.param(
            "list_versions",
            ("ducks", "duck"),
            {},
            InvalidRequest,
            "ULID",
            id="versions",
        ),
    ],
)
def test_invalid_requests(
    name: str,
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
    error: type[Exception],
    message: str,
):
    """
    An invalid argument raises when the method is called, without a request.
    """
    handler = Replies([])
    with mock_client(handler) as client, pytest.raises(error, match=message):
        getattr(client, name)(*args, **kwargs)
    assert handler.requests == []


@pytest.mark.parametrize(
    "name,args",
    [
        pytest.param("list_objects", ("ducks",), id="objects"),
        pytest.param("list_versions", ("ducks", OBJECT_ID), id="versions"),
    ],
)
def test_no_database(name: str, args: tuple[Any, ...]):
    handler = Replies([])
    client = mock_client(handler, "honu://localhost?tlsmode=disable")
    with client, pytest.raises(NoDatabase):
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


def test_list_status_only():
    body = Body([STATUS_ONLY])
    with mock_client(Replies([stream_reply(body)])) as client:
        objects = client.list_objects("ducks")
        assert list(objects) == []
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


def test_close():
    body = Body(frames())
    with mock_client(Replies([stream_reply(body)])) as client:
        objects = client.list_objects("ducks")
        assert next(objects) == OBJECTS[0]
        objects.close()
        assert body.closed
        objects.close()
        assert list(objects) == []


def test_context_manager():
    body = Body(frames())
    with mock_client(Replies([stream_reply(body)])) as client:
        with client.list_objects("ducks") as objects:
            assert next(objects) == OBJECTS[0]
            assert not body.closed
        assert body.closed


##########################################################################
## Errors
##########################################################################


@pytest.mark.parametrize(
    "chunks,error,message",
    [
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
        pytest.param(
            [b"\x03\x00"], LaniUnknownCode, "is not the kind", id="unknown-kind"
        ),
        pytest.param(
            [frames()[0], httpx.RemoteProtocolError("stream reset")],
            RequestFailed,
            "stream reset",
            id="connection",
        ),
    ],
)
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


@pytest.mark.parametrize(
    "status,error,message",
    [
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
    ],
)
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


@pytest.mark.parametrize(
    "reply,error,message",
    [
        pytest.param(
            lambda body: httpx.Response(
                404,
                json={"success": False, "error": "collection not found"},
                stream=body,
            ),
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
    ],
)
def test_reply_errors(reply: Any, error: type[Exception], message: str):  # noqa: ANN401
    """
    A reply that is not 2xx, or not lani, raises at the first iteration, and the
    reply is closed.
    """
    body = Body([b'{"success":false,"error":"collection not found"}'])
    client = mock_client(Replies([reply(body)]))
    with client, pytest.raises(error, match=re.escape(message)):
        next(client.list_objects("ducks"))
    assert body.closed


def test_reply_read_error():
    """
    A connection that fails while the body of an error reply is read raises
    RequestFailed, and the reply is closed.
    """
    body = Body([httpx.ReadError("connection lost")])
    client = mock_client(Replies([stream_reply(body, status=500)]))
    with client, pytest.raises(RequestFailed, match="connection lost"):
        next(client.list_objects("ducks"))
    assert body.closed
