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

from honu.api import RestoreRequest
from honu.lani import Timestamp, marshal, unmarshal
from honu.client import Client, AsyncClient
from honu.objects import Object, ObjectState
from honu.metadata import Scalar, Version, Metadata, SchemaVersion
from honu.exceptions import (
    LANI,
    Deleted,
    APIError,
    NotFound,
    NoDatabase,
    InvalidETag,
    NotModified,
    InvalidReply,
    AlreadyExists,
    InvalidRequest,
    VersionMismatch,
    ServiceUnavailable,
)
from honu.lani.exceptions import LaniUnknownCode

OBJECTS = Path(__file__).parent / "testdata" / "objects"
DSN = "honu://localhost/reef?tlsmode=disable"
OBJECT_ID = "01KCDH9B8XQ0A1N7V5JZQ2R3T0"
OWNER = "01KCDH9B8XQ0A1N7V5JZQ2R3S4"
GROUP = "01KCDH9B8XQ0A1N7V5JZQ2R3S5"
JSON = "application/json"
DOCUMENT = b'{"name": "Mallard"}'
OBJECT_PATH = f"/v1/db/reef/clct/ducks/obj/{OBJECT_ID}"
VERSION_PATH = f"{OBJECT_PATH}/ver/1.2"

# The headers that send an object's ID, metadata, and expected version.
OBJECT_HEADERS = (
    "Honu-Object-ID",
    "Honu-Schema",
    "Honu-Owner",
    "Honu-Group",
    "If-Match",
    "If-None-Match",
    "Honu-Destroy",
)

# The headers of a v0.8.0 replica's reply to a retrieve, and its document.
RETRIEVED = b'{"name":"Mallard","sound":"quack"}'
RETRIEVE_HEADERS = {
    "Content-Type": "application/json",
    "ETag": '"1.2"',
    "Honu-Created": "2026-12-17T00:17:47.837742876Z",
    "Honu-Group": GROUP,
    "Honu-Object-ID": OBJECT_ID,
    "Honu-Owner": OWNER,
    "Honu-Schema": "duck@1.2.3",
    "Last-Modified": "Thu, 17 Dec 2026 00:17:47 GMT",
}


def load(name: str) -> Any:  # noqa: ANN401 (any JSON value)
    return json.loads((OBJECTS / name).read_text())


def reply(status: int = 200, name: str = "created.json") -> httpx.Response:
    return httpx.Response(status, json=load(name))


def count_reply(count: int = 2) -> httpx.Response:
    return httpx.Response(200, json={"count": count})


def retrieve_reply() -> httpx.Response:
    return httpx.Response(200, headers=RETRIEVE_HEADERS, content=RETRIEVED)


def empty_reply(status: int) -> Callable[[], httpx.Response]:
    return lambda: httpx.Response(status)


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


def test_object_lani():
    """
    A stored object is the storage version, the document, and the metadata, and a
    tombstone stores no document.
    """
    metadata = Metadata(
        object_id=OBJECT_ID, version=Version(Scalar(1, 1)), mime="text/plain"
    )
    for obj in (Object(metadata, b"quack"), Object(metadata, b"")):
        data = marshal(obj)
        assert unmarshal(data, Object) == obj


def test_object_lani_storage_version():
    """
    An object stored in a storage version this client does not know is an error,
    not a misread.
    """
    data = bytearray(marshal(Object(Metadata(), b"quack")))
    data[1] = 2  # the byte after the frame's one-byte length
    with pytest.raises(LaniUnknownCode, match="storage version 2"):
        unmarshal(bytes(data), Object)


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
    pytest.param(
        "object_exists",
        ("ducks", OBJECT_ID.lower()),
        {},
        empty_reply(200),
        "HEAD",
        OBJECT_PATH,
        b"",
        None,
        {},
        id="exists",
    ),
    pytest.param(
        "retrieve_object",
        ("café", OBJECT_ID),
        {},
        retrieve_reply,
        "GET",
        f"/v1/db/reef/clct/caf%C3%A9/obj/{OBJECT_ID}",
        b"",
        None,
        {},
        id="retrieve",
    ),
    pytest.param(
        "retrieve_version",
        ("ducks", OBJECT_ID, Scalar(1, 2)),
        {},
        retrieve_reply,
        "GET",
        VERSION_PATH,
        b"",
        None,
        {},
        id="retrieve-version",
    ),
    pytest.param(
        "retrieve_metadata",
        ("ducks", OBJECT_ID),
        {},
        lambda: reply(200, "updated.json"),
        "GET",
        f"{OBJECT_PATH}/meta",
        b"",
        None,
        {},
        id="retrieve-metadata",
    ),
    pytest.param(
        "retrieve_version_metadata",
        ("ducks", OBJECT_ID, Scalar(1, 2)),
        {},
        lambda: reply(200, "updated.json"),
        "GET",
        f"{VERSION_PATH}/meta",
        b"",
        None,
        {},
        id="retrieve-version-metadata",
    ),
    pytest.param(
        "retrieve_object",
        ("ducks", OBJECT_ID),
        {"if_none_match": Scalar(1, 2)},
        retrieve_reply,
        "GET",
        OBJECT_PATH,
        b"",
        None,
        {"If-None-Match": '"1.2"'},
        id="retrieve-conditional",
    ),
    pytest.param(
        "retrieve_version",
        ("ducks", OBJECT_ID, Scalar(1, 2)),
        {"if_none_match": "1.2"},
        retrieve_reply,
        "GET",
        VERSION_PATH,
        b"",
        None,
        {"If-None-Match": '"1.2"'},
        id="retrieve-version-conditional",
    ),
    pytest.param(
        "retrieve_metadata",
        ("ducks", OBJECT_ID),
        {"if_none_match": (Scalar(1, 1), "1.2")},
        lambda: reply(200, "updated.json"),
        "GET",
        f"{OBJECT_PATH}/meta",
        b"",
        None,
        {"If-None-Match": '"1.1", "1.2"'},
        id="retrieve-metadata-conditional",
    ),
    pytest.param(
        "retrieve_version_metadata",
        ("ducks", OBJECT_ID, Scalar(1, 2)),
        {"if_none_match": "*"},
        lambda: reply(200, "updated.json"),
        "GET",
        f"{VERSION_PATH}/meta",
        b"",
        None,
        {"If-None-Match": "*"},
        id="retrieve-version-metadata-conditional",
    ),
    pytest.param(
        "restore_version",
        ("ducks", OBJECT_ID, Scalar(1, 2)),
        {},
        lambda: reply(200, "updated.json"),
        "POST",
        f"{OBJECT_PATH}/ver",
        marshal(RestoreRequest(version="1.2")),
        LANI,
        {},
        id="restore-version",
    ),
    pytest.param(
        "delete_object",
        ("ducks", OBJECT_ID),
        {},
        empty_reply(204),
        "DELETE",
        OBJECT_PATH,
        b"",
        None,
        {},
        id="delete",
    ),
    pytest.param(
        "destroy_object",
        ("ducks", OBJECT_ID),
        {},
        empty_reply(204),
        "DELETE",
        OBJECT_PATH,
        b"",
        None,
        {"Honu-Destroy": "true"},
        id="destroy",
    ),
]


CONDITIONAL_METHODS = [
    pytest.param("retrieve_object", ("ducks", OBJECT_ID), id="object"),
    pytest.param("retrieve_metadata", ("ducks", OBJECT_ID), id="metadata"),
    pytest.param(
        "retrieve_version",
        ("ducks", OBJECT_ID, Scalar(1, 2)),
        id="version",
    ),
    pytest.param(
        "retrieve_version_metadata",
        ("ducks", OBJECT_ID, Scalar(1, 2)),
        id="version-metadata",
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
    # A retrieve, the only GET of an object's path, accepts the document in any
    # type, since the replica sends it as it was stored. A version retrieve
    # (.../ver/{ver}) is the same; a metadata reply (.../meta) is lani.
    retrieve = method == "GET" and "/obj/" in path and not path.endswith("/meta")
    accept = "*/*" if retrieve else LANI
    assert request.headers["Accept"] == accept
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


@pytest.mark.parametrize("name,args", CONDITIONAL_METHODS)
def test_conditional_not_modified(name: str, args: tuple[Any, ...]):
    handler = Replies([httpx.Response(304, content=b"not a reply")])
    with mock_client(handler) as client, pytest.raises(NotModified):
        getattr(client, name)(*args, if_none_match="1.2")
    assert handler.requests[0].headers["If-None-Match"] == '"1.2"'


@pytest.mark.anyio
@pytest.mark.parametrize("name,args", CONDITIONAL_METHODS)
async def test_async_conditional_not_modified(name: str, args: tuple[Any, ...]):
    handler = Replies([httpx.Response(304, content=b"not a reply")])
    async with mock_async_client(handler) as client:
        with pytest.raises(NotModified):
            await getattr(client, name)(*args, if_none_match="1.2")
    assert handler.requests[0].headers["If-None-Match"] == '"1.2"'


@pytest.mark.parametrize("name,args", CONDITIONAL_METHODS)
def test_conditional_invalid_etag(name: str, args: tuple[Any, ...]):
    handler = Replies([])
    with mock_client(handler) as client, pytest.raises(InvalidETag):
        getattr(client, name)(*args, if_none_match='"1.2"')
    assert handler.requests == []


@pytest.mark.anyio
@pytest.mark.parametrize("name,args", CONDITIONAL_METHODS)
async def test_async_conditional_invalid_etag(name: str, args: tuple[Any, ...]):
    handler = Replies([])
    async with mock_async_client(handler) as client:
        with pytest.raises(InvalidETag):
            await getattr(client, name)(*args, if_none_match='"1.2"')
    assert handler.requests == []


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


def test_retrieve_metadata_lani():
    metadata = Metadata.from_json(load("full.json"))
    handler = Replies(
        [httpx.Response(200, headers={"Content-Type": LANI}, content=marshal(metadata))]
    )
    with mock_client(handler) as client:
        assert client.retrieve_metadata("ducks", OBJECT_ID) == metadata


def test_retrieve_object():
    with mock_client(Replies([retrieve_reply()])) as client:
        obj = client.retrieve_object("ducks", OBJECT_ID)
    assert obj == Object(
        metadata=Metadata(
            object_id=OBJECT_ID,
            version=Version(Scalar(1, 2)),
            schema=SchemaVersion("duck", 1, 2, 3),
            mime="application/json",
            owner=OWNER,
            group=GROUP,
            created=Timestamp.parse("2026-12-17T00:17:47.837742876Z"),
            modified=Timestamp.parse("2026-12-17T00:17:47Z"),
        ),
        data=RETRIEVED,
    )


@pytest.mark.anyio
async def test_async_retrieve_object():
    async with mock_async_client(Replies([retrieve_reply()])) as client:
        obj = await client.retrieve_object("ducks", OBJECT_ID)
    assert obj.data == RETRIEVED
    assert obj.metadata.object_id == OBJECT_ID


def test_retrieve_version():
    with mock_client(Replies([retrieve_reply()])) as client:
        obj = client.retrieve_version("ducks", OBJECT_ID, Scalar(1, 2))
    assert obj == Object(
        metadata=Metadata(
            object_id=OBJECT_ID,
            version=Version(Scalar(1, 2)),
            schema=SchemaVersion("duck", 1, 2, 3),
            mime="application/json",
            owner=OWNER,
            group=GROUP,
            created=Timestamp.parse("2026-12-17T00:17:47.837742876Z"),
            modified=Timestamp.parse("2026-12-17T00:17:47Z"),
        ),
        data=RETRIEVED,
    )


@pytest.mark.anyio
async def test_async_retrieve_version():
    async with mock_async_client(Replies([retrieve_reply()])) as client:
        obj = await client.retrieve_version("ducks", OBJECT_ID, Scalar(1, 2))
    assert obj.data == RETRIEVED
    assert obj.metadata.object_id == OBJECT_ID


def test_retrieve_object_invalid_headers():
    """
    A retrieve whose headers are not valid metadata raises InvalidReply.
    """
    headers = {**RETRIEVE_HEADERS, "ETag": "1.2"}
    response = httpx.Response(200, headers=headers, content=RETRIEVED)
    with mock_client(Replies([response])) as client, pytest.raises(InvalidReply):
        client.retrieve_object("ducks", OBJECT_ID)


def test_retrieve_metadata():
    with mock_client(Replies([reply(200, "updated.json")])) as client:
        metadata = client.retrieve_metadata("ducks", OBJECT_ID)
    assert metadata == Metadata.from_json(load("updated.json"))


@pytest.mark.anyio
async def test_async_retrieve_metadata():
    async with mock_async_client(Replies([reply(200, "updated.json")])) as client:
        metadata = await client.retrieve_metadata("ducks", OBJECT_ID)
    assert metadata.collection_id == "5M22SJZQ5TS0P53BPPCJAJ2ER6"


def test_retrieve_version_metadata():
    with mock_client(Replies([reply(200, "updated.json")])) as client:
        metadata = client.retrieve_version_metadata("ducks", OBJECT_ID, Scalar(1, 2))
    assert metadata == Metadata.from_json(load("updated.json"))


@pytest.mark.anyio
async def test_async_retrieve_version_metadata():
    async with mock_async_client(Replies([reply(200, "updated.json")])) as client:
        metadata = await client.retrieve_version_metadata(
            "ducks", OBJECT_ID, Scalar(1, 2)
        )
    assert metadata.collection_id == "5M22SJZQ5TS0P53BPPCJAJ2ER6"


def test_restore_version():
    with mock_client(Replies([reply(200, "updated.json")])) as client:
        metadata = client.restore_version("ducks", OBJECT_ID, Scalar(1, 2))
    assert metadata == Metadata.from_json(load("updated.json"))


@pytest.mark.anyio
async def test_async_restore_version():
    async with mock_async_client(Replies([reply(200, "updated.json")])) as client:
        metadata = await client.restore_version("ducks", OBJECT_ID, Scalar(1, 2))
    assert metadata.collection_id == "5M22SJZQ5TS0P53BPPCJAJ2ER6"


# The status of a reply to HEAD and the state of the object.
STATES = [
    pytest.param(200, ObjectState.LIVE, id="live"),
    pytest.param(410, ObjectState.DELETED, id="deleted"),
    pytest.param(404, ObjectState.NOT_FOUND, id="not-found"),
]


@pytest.mark.parametrize("status,state", STATES)
def test_object_exists(status: int, state: ObjectState):
    with mock_client(Replies([httpx.Response(status)])) as client:
        assert client.object_exists("ducks", OBJECT_ID) is state


@pytest.mark.anyio
@pytest.mark.parametrize("status,state", STATES)
async def test_async_object_exists(status: int, state: ObjectState):
    async with mock_async_client(Replies([httpx.Response(status)])) as client:
        assert await client.object_exists("ducks", OBJECT_ID) is state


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
    pytest.param(
        "object_exists",
        ("ducks", OBJECT_ID),
        {},
        empty_reply(500),
        APIError,
        id="exists-server-error",
    ),
    pytest.param(
        "object_exists",
        ("ducks", OBJECT_ID),
        {},
        empty_reply(503),
        ServiceUnavailable,
        id="exists-unavailable",
    ),
    pytest.param(
        "retrieve_object",
        ("ducks", OBJECT_ID),
        {},
        error(404, "object not found"),
        NotFound,
        id="retrieve-not-found",
    ),
    pytest.param(
        "retrieve_object",
        ("ducks", OBJECT_ID),
        {},
        error(410, "object has been deleted"),
        Deleted,
        id="retrieve-deleted",
    ),
    pytest.param(
        "retrieve_version",
        ("ducks", OBJECT_ID, Scalar(1, 2)),
        {},
        error(404, "object not found"),
        NotFound,
        id="retrieve-version-not-found",
    ),
    pytest.param(
        "retrieve_version",
        ("ducks", OBJECT_ID, Scalar(1, 2)),
        {},
        error(410, "object has been deleted"),
        Deleted,
        id="retrieve-version-deleted",
    ),
    pytest.param(
        "retrieve_metadata",
        ("ducks", OBJECT_ID),
        {},
        error(404, "object not found"),
        NotFound,
        id="metadata-not-found",
    ),
    pytest.param(
        "retrieve_metadata",
        ("ducks", OBJECT_ID),
        {},
        error(410, "object has been deleted"),
        Deleted,
        id="metadata-deleted",
    ),
    pytest.param(
        "retrieve_version_metadata",
        ("ducks", OBJECT_ID, Scalar(1, 2)),
        {},
        error(404, "object not found"),
        NotFound,
        id="retrieve-version-metadata-not-found",
    ),
    pytest.param(
        "retrieve_version_metadata",
        ("ducks", OBJECT_ID, Scalar(1, 2)),
        {},
        error(410, "object has been deleted"),
        Deleted,
        id="retrieve-version-metadata-deleted",
    ),
    pytest.param(
        "restore_version",
        ("ducks", OBJECT_ID, Scalar(1, 2)),
        {},
        error(404, "object not found"),
        NotFound,
        id="restore-version-not-found",
    ),
    pytest.param(
        "restore_version",
        ("ducks", OBJECT_ID, Scalar(1, 2)),
        {},
        error(400, "cannot restore a tombstone"),
        APIError,
        id="restore-version-tombstone",
    ),
    pytest.param(
        "delete_object",
        ("ducks", OBJECT_ID),
        {},
        error(404, "object not found"),
        NotFound,
        id="delete-not-found",
    ),
    pytest.param(
        "destroy_object",
        ("ducks", OBJECT_ID),
        {},
        error(404, "object not found"),
        NotFound,
        id="destroy-not-found",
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


CONDITIONAL_ERRORS = [
    pytest.param(
        "retrieve_object",
        ("ducks", OBJECT_ID),
        error(404, "object not found"),
        NotFound,
        id="object-not-found",
    ),
    pytest.param(
        "retrieve_object",
        ("ducks", OBJECT_ID),
        error(410, "object has been deleted"),
        Deleted,
        id="object-deleted",
    ),
    pytest.param(
        "retrieve_metadata",
        ("ducks", OBJECT_ID),
        error(404, "object not found"),
        NotFound,
        id="metadata-not-found",
    ),
    pytest.param(
        "retrieve_metadata",
        ("ducks", OBJECT_ID),
        error(410, "object has been deleted"),
        Deleted,
        id="metadata-deleted",
    ),
    pytest.param(
        "retrieve_version",
        ("ducks", OBJECT_ID, Scalar(1, 2)),
        error(404, "object not found"),
        NotFound,
        id="version-not-found",
    ),
    pytest.param(
        "retrieve_version",
        ("ducks", OBJECT_ID, Scalar(1, 2)),
        error(410, "object has been deleted"),
        Deleted,
        id="version-deleted",
    ),
    pytest.param(
        "retrieve_version_metadata",
        ("ducks", OBJECT_ID, Scalar(1, 2)),
        error(404, "object not found"),
        NotFound,
        id="version-metadata-not-found",
    ),
    pytest.param(
        "retrieve_version_metadata",
        ("ducks", OBJECT_ID, Scalar(1, 2)),
        error(410, "object has been deleted"),
        Deleted,
        id="version-metadata-deleted",
    ),
]


@pytest.mark.parametrize("name,args,factory,cls", CONDITIONAL_ERRORS)
def test_conditional_errors(
    name: str,
    args: tuple[Any, ...],
    factory: Callable[[], httpx.Response],
    cls: type[APIError],
):
    handler = Replies([factory()])
    with mock_client(handler) as client, pytest.raises(cls) as info:
        getattr(client, name)(*args, if_none_match="*")
    assert type(info.value) is cls
    assert handler.requests[0].headers["If-None-Match"] == "*"


@pytest.mark.anyio
@pytest.mark.parametrize("name,args,factory,cls", CONDITIONAL_ERRORS)
async def test_async_conditional_errors(
    name: str,
    args: tuple[Any, ...],
    factory: Callable[[], httpx.Response],
    cls: type[APIError],
):
    handler = Replies([factory()])
    async with mock_async_client(handler) as client:
        with pytest.raises(cls) as info:
            await getattr(client, name)(*args, if_none_match="*")
    assert type(info.value) is cls
    assert handler.requests[0].headers["If-None-Match"] == "*"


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
    *(
        pytest.param(
            name,
            ("ducks", object_id),
            {},
            message,
            id=f"{name}-{case}",
        )
        for name in (
            "object_exists",
            "retrieve_object",
            "retrieve_metadata",
            "delete_object",
            "destroy_object",
        )
        for object_id, message, case in (
            ("", "the object needs an ID", "empty"),
            ("mallard", "must be a ULID", "not-ulid"),
        )
    ),
    *(
        pytest.param(
            "retrieve_version",
            ("ducks", object_id, Scalar(1, 2)),
            {},
            message,
            id=f"retrieve_version-{case}",
        )
        for object_id, message, case in (
            ("", "the object needs an ID", "empty"),
            ("mallard", "must be a ULID", "not-ulid"),
        )
    ),
    *(
        pytest.param(
            "retrieve_version_metadata",
            ("ducks", object_id, Scalar(1, 2)),
            {},
            message,
            id=f"retrieve_version_metadata-{case}",
        )
        for object_id, message, case in (
            ("", "the object needs an ID", "empty"),
            ("mallard", "must be a ULID", "not-ulid"),
        )
    ),
    *(
        pytest.param(
            "restore_version",
            ("ducks", object_id, Scalar(1, 2)),
            {},
            message,
            id=f"restore_version-{case}",
        )
        for object_id, message, case in (
            ("", "the object needs an ID", "empty"),
            ("mallard", "must be a ULID", "not-ulid"),
        )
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
    pytest.param("object_exists", (OBJECT_ID,), id="exists"),
    pytest.param("retrieve_object", (OBJECT_ID,), id="retrieve"),
    pytest.param("retrieve_version", (OBJECT_ID, Scalar(1, 2)), id="retrieve-version"),
    pytest.param("retrieve_metadata", (OBJECT_ID,), id="retrieve-metadata"),
    pytest.param(
        "retrieve_version_metadata",
        (OBJECT_ID, Scalar(1, 2)),
        id="retrieve-version-metadata",
    ),
    pytest.param("restore_version", (OBJECT_ID, Scalar(1, 2)), id="restore-version"),
    pytest.param("delete_object", (OBJECT_ID,), id="delete"),
    pytest.param("destroy_object", (OBJECT_ID,), id="destroy"),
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


def test_retrieve_deleted_object_tombstone():
    """
    Retrieving a deleted object raises Deleted with the tombstone from the headers.
    """
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "ETag": '"1.3"',
        "Honu-Created": "2026-12-17T00:17:47.837742876Z",
        "Honu-Group": GROUP,
        "Honu-Object-ID": OBJECT_ID,
        "Honu-Owner": OWNER,
        "Last-Modified": "Thu, 17 Dec 2026 00:17:52 GMT",
    }
    body = {"success": False, "error": "object has been deleted"}
    response = httpx.Response(410, headers=headers, json=body)
    with mock_client(Replies([response])) as client, pytest.raises(Deleted) as info:
        client.retrieve_object("ducks", OBJECT_ID)
    assert info.value.tombstone == Metadata(
        object_id=OBJECT_ID,
        version=Version(Scalar(1, 3), tombstone=True),
        owner=OWNER,
        group=GROUP,
        created=Timestamp.parse("2026-12-17T00:17:47.837742876Z"),
        modified=Timestamp.parse("2026-12-17T00:17:52Z"),
    )


def test_update_deleted_object_no_tombstone():
    """
    A replica's 410 reply to an update has no tombstone headers.
    """
    response = error(410, "object has been deleted")()
    with mock_client(Replies([response])) as client, pytest.raises(Deleted) as info:
        client.update_object("ducks", OBJECT_ID, DOCUMENT)
    assert info.value.tombstone is None
