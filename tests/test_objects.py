"""
Test the objects of a collection: the Object and ObjectState types, and the object
methods of the blocking and asyncio clients against a mocked transport (the requests
they send, the replies they decode, and their errors). The replies and error
messages are those of a v0.8.0 replica (see tests/testdata/objects).
"""

import json

from typing import Any
from pathlib import Path
from collections.abc import Callable

import httpx
import pytest

from mocks import DSN as NO_DATABASE_DSN
from mocks import Replies

from honu.client import Client, AsyncClient
from honu.objects import Object, ObjectState
from honu.metadata import Scalar, Version, Metadata, SchemaVersion
from honu.exceptions import (
    Deleted,
    APIError,
    NotFound,
    NoDatabase,
    AlreadyExists,
    InvalidRequest,
    VersionMismatch,
)

OBJECTS = Path(__file__).parent / "testdata" / "objects"
DSN = "honu://localhost/reef?tlsmode=disable"
OBJECT_ID = "01KCDH9B8XQ0A1N7V5JZQ2R3T0"
OWNER = "01KCDH9B8XQ0A1N7V5JZQ2R3S4"
GROUP = "01KCDH9B8XQ0A1N7V5JZQ2R3S5"
JSON = "application/json"
DOCUMENT = b'{"name": "Mallard"}'
OBJECT_PATH = f"/v1/db/reef/clct/ducks/obj/{OBJECT_ID}"

# The headers that send an object's ID, metadata, and expected version.
OBJECT_HEADERS = (
    "Honu-Object-ID",
    "Honu-Schema",
    "Honu-Owner",
    "Honu-Group",
    "If-Match",
)


def load(name: str) -> Any:  # noqa: ANN401 (any JSON value)
    return json.loads((OBJECTS / name).read_text())


def reply(status: int = 200, name: str = "created.json") -> httpx.Response:
    return httpx.Response(status, json=load(name))


def count_reply(count: int = 2) -> httpx.Response:
    return httpx.Response(200, json={"count": count})


def mock_client(handler: Replies, dsn: str = DSN) -> Client:
    return Client(dsn, transport=httpx.MockTransport(handler))


def mock_async_client(handler: Replies, dsn: str = DSN) -> AsyncClient:
    return AsyncClient(dsn, transport=httpx.MockTransport(handler))


##########################################################################
## Types
##########################################################################


def test_object():
    metadata = Metadata(
        object_id=OBJECT_ID, version=Version(Scalar(1, 1)), mime="text/plain"
    )
    obj = Object(metadata=metadata, data=b"quack")
    assert obj.data == b"quack"
    assert obj.metadata.mime == "text/plain"
    assert obj == Object(metadata=metadata, data=b"quack")
    assert obj != Object(metadata=metadata, data=b"honk")


def test_object_repr():
    """
    The repr of an object shows the size of its document, not the document.
    """
    obj = Object(metadata=Metadata(mime="text/plain"), data=b"quack" * 1000)
    assert "<5000 bytes>" in repr(obj)
    assert "quack" not in repr(obj)
    assert repr(obj).startswith("Object(metadata=Metadata(")


def test_object_state():
    assert list(ObjectState) == [
        ObjectState.NOT_FOUND,
        ObjectState.LIVE,
        ObjectState.DELETED,
    ]


##########################################################################
## Requests
##########################################################################

# Each object method: its name, arguments, and keyword arguments, the reply it gets,
# and the method, path (escaped), body, Content-Type, and object headers of the
# request it sends. Object headers that are not listed must not be sent.
OPERATIONS = [
    pytest.param(
        "create_object",
        ("ducks", b"quack", "text/plain"),
        {},
        lambda: reply(201, "minimal.json"),
        "POST",
        "/v1/db/reef/clct/ducks/obj",
        b"quack",
        "text/plain",
        {},
        id="create",
    ),
    pytest.param(
        "create_object",
        ("ducks", DOCUMENT, JSON),
        {
            "object_id": OBJECT_ID.lower(),
            "schema": SchemaVersion("duck", 1, 2, 3),
            "owner": OWNER,
            "group": GROUP,
        },
        lambda: reply(201),
        "POST",
        "/v1/db/reef/clct/ducks/obj",
        DOCUMENT,
        JSON,
        {
            "Honu-Object-ID": OBJECT_ID,
            "Honu-Schema": "duck@1.2.3",
            "Honu-Owner": OWNER,
            "Honu-Group": GROUP,
        },
        id="create-with-metadata",
    ),
    pytest.param(
        "create_object",
        ("café", b"", "text/plain"),
        {},
        lambda: reply(201, "minimal.json"),
        "POST",
        "/v1/db/reef/clct/caf%C3%A9/obj",
        b"",
        "text/plain",
        {},
        id="create-escaped-empty",
    ),
    pytest.param(
        "create_object",
        ("ducks", DOCUMENT),
        {},
        lambda: reply(201),
        "POST",
        "/v1/db/reef/clct/ducks/obj",
        DOCUMENT,
        JSON,
        {},
        id="create-auto-json",
    ),
    pytest.param(
        "create_object",
        ("ducks", b"quack"),
        {},
        lambda: reply(201, "minimal.json"),
        "POST",
        "/v1/db/reef/clct/ducks/obj",
        b"quack",
        "text/plain; charset=utf-8",
        {},
        id="create-auto-text",
    ),
    pytest.param(
        "create_object",
        ("ducks", b"name,age\n", "text/csv"),
        {},
        lambda: reply(201, "minimal.json"),
        "POST",
        "/v1/db/reef/clct/ducks/obj",
        b"name,age\n",
        "text/csv",
        {},
        id="create-explicit-mime",
    ),
    pytest.param(
        "create_object",
        ("ducks", b"quack", ""),
        {},
        lambda: reply(201, "minimal.json"),
        "POST",
        "/v1/db/reef/clct/ducks/obj",
        b"quack",
        None,
        {},
        id="create-no-mime",
    ),
    pytest.param(
        "update_object",
        ("ducks", OBJECT_ID, DOCUMENT, JSON),
        {},
        lambda: reply(200, "updated.json"),
        "PUT",
        OBJECT_PATH,
        DOCUMENT,
        JSON,
        {},
        id="update",
    ),
    pytest.param(
        "update_object",
        ("ducks", OBJECT_ID, b"\x00\x01"),
        {},
        lambda: reply(200, "updated.json"),
        "PUT",
        OBJECT_PATH,
        b"\x00\x01",
        "application/octet-stream",
        {},
        id="update-auto-binary",
    ),
    pytest.param(
        "update_object",
        ("ducks", OBJECT_ID.lower(), DOCUMENT, JSON),
        {
            "expected": Scalar(1, 1),
            "schema": SchemaVersion("duck", 2),
            "owner": OWNER,
            "group": GROUP,
        },
        lambda: reply(200, "updated.json"),
        "PUT",
        OBJECT_PATH,
        DOCUMENT,
        JSON,
        {
            "If-Match": '"1.1"',
            "Honu-Schema": "duck@2.0.0",
            "Honu-Owner": OWNER,
            "Honu-Group": GROUP,
        },
        id="update-expected",
    ),
    pytest.param(
        "count_objects",
        ("ducks",),
        {},
        count_reply,
        "GET",
        "/v1/db/reef/clct/ducks/count",
        b"",
        None,
        {},
        id="count",
    ),
]


def check_request(
    request: httpx.Request,
    method: str,
    path: str,
    content: bytes,
    mime: str | None,
    headers: dict[str, str],
):
    assert request.method == method
    assert request.url.raw_path.decode() == path
    assert request.headers["Accept"] == JSON
    assert request.content == content
    assert request.headers.get("Content-Type") == mime
    sent = {
        key: request.headers[key] for key in OBJECT_HEADERS if key in request.headers
    }
    assert sent == headers


@pytest.mark.parametrize(
    "name,args,kwargs,factory,method,path,content,mime,headers", OPERATIONS
)
def test_requests(
    name: str,
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
    factory: Callable[[], httpx.Response],
    method: str,
    path: str,
    content: bytes,
    mime: str | None,
    headers: dict[str, str],
):
    handler = Replies([factory()])
    with mock_client(handler) as client:
        getattr(client, name)(*args, **kwargs)
    check_request(handler.requests[0], method, path, content, mime, headers)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "name,args,kwargs,factory,method,path,content,mime,headers", OPERATIONS
)
async def test_async_requests(
    name: str,
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
    factory: Callable[[], httpx.Response],
    method: str,
    path: str,
    content: bytes,
    mime: str | None,
    headers: dict[str, str],
):
    handler = Replies([factory()])
    async with mock_async_client(handler) as client:
        await getattr(client, name)(*args, **kwargs)
    check_request(handler.requests[0], method, path, content, mime, headers)


##########################################################################
## Replies
##########################################################################


def test_create_and_update_object():
    with mock_client(Replies([reply(201), reply(200, "updated.json")])) as client:
        created = client.create_object("ducks", DOCUMENT, JSON)
        assert created == Metadata.from_json(load("created.json"))

        assert created.version is not None
        updated = client.update_object(
            "ducks", OBJECT_ID, DOCUMENT, JSON, expected=created.version.scalar
        )
        assert updated == Metadata.from_json(load("updated.json"))


@pytest.mark.anyio
async def test_async_create_and_update_object():
    replies = Replies([reply(201), reply(200, "updated.json")])
    async with mock_async_client(replies) as client:
        created = await client.create_object("ducks", DOCUMENT, JSON)
        assert created.object_id == OBJECT_ID
        updated = await client.update_object("ducks", OBJECT_ID, DOCUMENT, JSON)
        assert updated.version is not None
        assert updated.version.parent == Scalar(1, 1)


@pytest.mark.parametrize("count", [0, 2])
def test_count_objects(count: int):
    with mock_client(Replies([count_reply(count)])) as client:
        assert client.count_objects("ducks") == count


@pytest.mark.anyio
async def test_async_count_objects():
    async with mock_async_client(Replies([count_reply()])) as client:
        assert await client.count_objects("ducks") == 2


##########################################################################
## Errors
##########################################################################


def error(status: int, message: str) -> Callable[[], httpx.Response]:
    return lambda: httpx.Response(status, json={"success": False, "error": message})


NO_COLLECTION = "collection with specified ID or name does not exist"

# An object method, its arguments and keyword arguments, an error reply, and the
# exception it raises.
ERRORS = [
    pytest.param(
        "create_object",
        ("ducks", DOCUMENT, JSON),
        {"object_id": OBJECT_ID},
        error(409, "specified key already exists"),
        AlreadyExists,
        id="create-exists",
    ),
    pytest.param(
        "create_object",
        ("ducks", DOCUMENT, ""),
        {},
        error(415, "Content-Type is required to store the document"),
        APIError,
        id="create-no-mime",
    ),
    pytest.param(
        "create_object",
        ("geese", DOCUMENT, JSON),
        {},
        error(404, NO_COLLECTION),
        NotFound,
        id="create-no-collection",
    ),
    pytest.param(
        "update_object",
        ("ducks", OBJECT_ID, DOCUMENT, JSON),
        {},
        error(404, "object not found"),
        NotFound,
        id="update-not-found",
    ),
    pytest.param(
        "update_object",
        ("ducks", OBJECT_ID, DOCUMENT, JSON),
        {},
        error(410, "object has been deleted"),
        Deleted,
        id="update-deleted",
    ),
    pytest.param(
        "update_object",
        ("ducks", OBJECT_ID, DOCUMENT, JSON),
        {"expected": Scalar(1, 1)},
        error(412, "latest version of the object is not the expected version"),
        VersionMismatch,
        id="update-version-mismatch",
    ),
    pytest.param(
        "count_objects",
        ("geese",),
        {},
        error(404, NO_COLLECTION),
        NotFound,
        id="count-no-collection",
    ),
]


@pytest.mark.parametrize("name,args,kwargs,factory,cls", ERRORS)
def test_errors(
    name: str,
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
    factory: Callable[[], httpx.Response],
    cls: type[APIError],
):
    with mock_client(Replies([factory()])) as client, pytest.raises(cls) as info:
        getattr(client, name)(*args, **kwargs)
    assert type(info.value) is cls


@pytest.mark.anyio
@pytest.mark.parametrize("name,args,kwargs,factory,cls", ERRORS)
async def test_async_errors(
    name: str,
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
    factory: Callable[[], httpx.Response],
    cls: type[APIError],
):
    async with mock_async_client(Replies([factory()])) as client:
        with pytest.raises(cls) as info:
            await getattr(client, name)(*args, **kwargs)
    assert type(info.value) is cls


def test_unsupported_media_type():
    """
    A replica rejects a document without a MIME type with 415, which has no error
    class of its own.
    """
    message = "Content-Type is required to store the document"
    with (
        mock_client(Replies([error(415, message)()])) as client,
        pytest.raises(APIError) as info,
    ):
        client.create_object("ducks", DOCUMENT, "")
    assert info.value.status_code == 415
    assert message in str(info.value)


##########################################################################
## Invalid requests
##########################################################################

# An object method and its arguments and keyword arguments, with an object ID that is
# not valid, and the message of the InvalidRequest it raises without a request.
INVALID_IDS = [
    pytest.param(
        "update_object",
        ("ducks", "", DOCUMENT, JSON),
        {},
        "the object needs an ID",
        id="update-empty",
    ),
    pytest.param(
        "update_object",
        ("ducks", "mallard", DOCUMENT, JSON),
        {},
        "the object ID must be a ULID, not 'mallard'",
        id="update-not-ulid",
    ),
    pytest.param(
        "update_object",
        ("ducks", "8ZZZZZZZZZZZZZZZZZZZZZZZZZ", DOCUMENT, JSON),
        {},
        "must be a ULID",
        id="update-overflow",
    ),
    pytest.param(
        "update_object",
        ("ducks", f"../{OBJECT_ID[:23]}", DOCUMENT, JSON),
        {},
        "must be a ULID",
        id="update-path",
    ),
    pytest.param(
        "create_object",
        ("ducks", DOCUMENT, JSON),
        {"object_id": ""},
        "the object needs an ID",
        id="create-empty",
    ),
    pytest.param(
        "create_object",
        ("ducks", DOCUMENT, JSON),
        {"object_id": "mallard"},
        "the object ID must be a ULID, not 'mallard'",
        id="create-not-ulid",
    ),
]


@pytest.mark.parametrize("name,args,kwargs,message", INVALID_IDS)
def test_invalid_object_id(
    name: str, args: tuple[Any, ...], kwargs: dict[str, Any], message: str
):
    handler = Replies([])
    with mock_client(handler) as client, pytest.raises(InvalidRequest) as info:
        getattr(client, name)(*args, **kwargs)
    assert message in str(info.value)
    assert handler.requests == []


@pytest.mark.anyio
@pytest.mark.parametrize("name,args,kwargs,message", INVALID_IDS)
async def test_async_invalid_object_id(
    name: str, args: tuple[Any, ...], kwargs: dict[str, Any], message: str
):
    handler = Replies([])
    async with mock_async_client(handler) as client:
        with pytest.raises(InvalidRequest, match=message):
            await getattr(client, name)(*args, **kwargs)
    assert handler.requests == []


# Each object method and its arguments, for a collection given first.
METHODS = [
    pytest.param("create_object", (DOCUMENT, JSON), id="create"),
    pytest.param("update_object", (OBJECT_ID, DOCUMENT, JSON), id="update"),
    pytest.param("count_objects", (), id="count"),
]


@pytest.mark.parametrize("name,args", METHODS)
def test_no_database(name: str, args: tuple[Any, ...]):
    """
    A client whose DSN names no database raises NoDatabase from every object method
    without sending a request.
    """
    handler = Replies([])
    with mock_client(handler, NO_DATABASE_DSN) as client, pytest.raises(NoDatabase):
        getattr(client, name)("ducks", *args)
    assert handler.requests == []


@pytest.mark.anyio
@pytest.mark.parametrize("name,args", METHODS)
async def test_async_no_database(name: str, args: tuple[Any, ...]):
    handler = Replies([])
    async with mock_async_client(handler, NO_DATABASE_DSN) as client:
        with pytest.raises(NoDatabase):
            await getattr(client, name)("ducks", *args)
    assert handler.requests == []


@pytest.mark.parametrize("name,args", METHODS)
def test_empty_collection_id(name: str, args: tuple[Any, ...]):
    handler = Replies([])
    with (
        mock_client(handler) as client,
        pytest.raises(InvalidRequest, match="the collection needs an ID or a name"),
    ):
        getattr(client, name)("", *args)
    assert handler.requests == []


@pytest.mark.anyio
@pytest.mark.parametrize("name,args", METHODS)
async def test_async_empty_collection_id(name: str, args: tuple[Any, ...]):
    handler = Replies([])
    async with mock_async_client(handler) as client:
        with pytest.raises(InvalidRequest, match="needs an ID or a name"):
            await getattr(client, name)("", *args)
    assert handler.requests == []
