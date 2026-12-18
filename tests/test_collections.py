"""
Test the collection methods of the blocking and asyncio clients against a mocked
transport: the requests they send, the replies they decode, and their errors.
"""

import json

from typing import Any
from pathlib import Path
from collections.abc import Callable

import httpx
import pytest

from mocks import DSN as NO_DATABASE_DSN
from mocks import Replies

from honu.dsn import DSN as DSNType
from honu.dsn import TLSMode, parse_dsn
from honu.lani import marshal, unmarshal
from honu.client import Client, AsyncClient
from honu.request import DEFAULT_FORMAT
from honu.streams import encode_collection_list
from honu.metadata import Scalar, Collection
from honu.exceptions import (
    JSON,
    LANI,
    APIError,
    NotFound,
    InvalidDSN,
    NoDatabase,
    InvalidETag,
    NotModified,
    InvalidReply,
    AlreadyExists,
    InvalidRequest,
)

COLLECTIONS = Path(__file__).parent / "testdata" / "collections"
ENDPOINT = "http://localhost:3264"
DSN = "honu://localhost/reef?tlsmode=disable"
DUCKS_ID = "5M22SJZQ5TS0P53BPPCJAJ2ER6"
IDENTIFIERS = [
    pytest.param("ducks", id="name"),
    pytest.param(DUCKS_ID, id="id"),
]


def load(name: str) -> Any:  # noqa: ANN401 (any JSON value)
    return json.loads((COLLECTIONS / name).read_text())


def reply(status: int = 200, name: str | None = "full.json") -> httpx.Response:
    if name is None:
        return httpx.Response(status)
    return httpx.Response(status, json=load(name))


def mock_client(
    handler: Replies, dsn: str = DSN, format: str = DEFAULT_FORMAT
) -> Client:
    return Client(dsn, format=format, transport=httpx.MockTransport(handler))


def mock_async_client(
    handler: Replies, dsn: str = DSN, format: str = DEFAULT_FORMAT
) -> AsyncClient:
    return AsyncClient(dsn, format=format, transport=httpx.MockTransport(handler))


# Each collection method: its name and arguments, the reply it gets, and the method,
# path (escaped), query, and JSON body of the request it sends to the database of the
# DSN.
OPERATIONS = [
    pytest.param(
        "list_collections",
        (),
        lambda: reply(name="list.json"),
        "GET",
        "/v1/db/reef/clct",
        "",
        None,
        id="list",
    ),
    pytest.param(
        "create_collection",
        ("ducks",),
        lambda: reply(201),
        "POST",
        "/v1/db/reef/clct",
        "",
        {"name": "ducks"},
        id="create-by-name",
    ),
    pytest.param(
        "create_collection",
        (Collection("ducks", permissions=6, write_regions=("localhost",)),),
        lambda: reply(201),
        "POST",
        "/v1/db/reef/clct",
        "",
        {"name": "ducks", "permissions": 6, "write_regions": ["localhost"]},
        id="create-with-metadata",
    ),
    pytest.param(
        "retrieve_collection",
        ("ducks",),
        reply,
        "GET",
        "/v1/db/reef/clct/ducks",
        "",
        None,
        id="retrieve-by-name",
    ),
    pytest.param(
        "retrieve_collection",
        (DUCKS_ID,),
        reply,
        "GET",
        f"/v1/db/reef/clct/{DUCKS_ID}",
        "",
        None,
        id="retrieve-by-id",
    ),
    pytest.param(
        "retrieve_collection",
        ("café",),
        reply,
        "GET",
        "/v1/db/reef/clct/caf%C3%A9",
        "",
        None,
        id="retrieve-escaped",
    ),
    pytest.param(
        "update_collection",
        (Collection("ducks", permissions=6),),
        reply,
        "PUT",
        "/v1/db/reef/clct/ducks",
        "",
        {"name": "ducks", "permissions": 6},
        id="update-by-name",
    ),
    pytest.param(
        "update_collection",
        (Collection(id=DUCKS_ID, permissions=4),),
        reply,
        "PUT",
        f"/v1/db/reef/clct/{DUCKS_ID}",
        "",
        {"id": DUCKS_ID, "permissions": 4},
        id="update-by-id",
    ),
    pytest.param(
        "delete_collection",
        ("ducks",),
        lambda: reply(204, None),
        "DELETE",
        "/v1/db/reef/clct/ducks",
        "operation=drop",
        None,
        id="delete",
    ),
    pytest.param(
        "delete_collection",
        ("café",),
        lambda: reply(204, None),
        "DELETE",
        "/v1/db/reef/clct/caf%C3%A9",
        "operation=drop",
        None,
        id="delete-escaped",
    ),
]


def check_request(
    request: httpx.Request,
    method: str,
    path: str,
    query: str,
    body: dict[str, Any] | None,
):
    assert request.method == method
    assert request.url.raw_path.decode() == path + (f"?{query}" if query else "")
    assert request.headers["Accept"] == LANI
    if body is None:
        assert request.content == b""
        assert "Content-Type" not in request.headers
    else:
        assert request.headers["Content-Type"] == LANI
        assert unmarshal(request.content, Collection) == Collection.from_json(body)


@pytest.mark.parametrize("name,args,factory,method,path,query,body", OPERATIONS)
def test_requests(
    name: str,
    args: tuple[Any, ...],
    factory: Callable[[], httpx.Response],
    method: str,
    path: str,
    query: str,
    body: dict[str, Any] | None,
):
    handler = Replies([factory()])
    with mock_client(handler) as client:
        getattr(client, name)(*args)
    check_request(handler.requests[0], method, path, query, body)


@pytest.mark.anyio
@pytest.mark.parametrize("name,args,factory,method,path,query,body", OPERATIONS)
async def test_async_requests(
    name: str,
    args: tuple[Any, ...],
    factory: Callable[[], httpx.Response],
    method: str,
    path: str,
    query: str,
    body: dict[str, Any] | None,
):
    handler = Replies([factory()])
    async with mock_async_client(handler) as client:
        await getattr(client, name)(*args)
    check_request(handler.requests[0], method, path, query, body)


##########################################################################
## Replies
##########################################################################


def test_list_collections():
    with mock_client(Replies([reply(name="list.json")])) as client:
        collections = client.list_collections()
    assert [collection.name for collection in collections] == ["ducks", "geese"]
    assert all(isinstance(collection, Collection) for collection in collections)


@pytest.mark.anyio
async def test_async_list_collections():
    async with mock_async_client(Replies([reply(name="list.json")])) as client:
        collections = await client.list_collections()
    assert [collection.name for collection in collections] == ["ducks", "geese"]


def test_list_collections_empty():
    with mock_client(Replies([httpx.Response(200, json=[])])) as client:
        assert client.list_collections() == []


def test_create_collection_json_format():
    handler = Replies([reply(201)])
    with mock_client(handler, format=JSON) as client:
        client.create_collection(Collection("ducks", permissions=6))

    request = handler.requests[0]
    assert request.headers["Accept"] == JSON
    assert request.headers["Content-Type"] == JSON
    assert json.loads(request.content) == {"name": "ducks", "permissions": 6}


def test_list_collections_lani():
    collections = [Collection.from_json(item) for item in load("list.json")]
    handler = Replies(
        [
            httpx.Response(
                200,
                headers={"Content-Type": LANI},
                content=encode_collection_list(collections),
            )
        ]
    )
    with mock_client(handler) as client:
        assert client.list_collections() == collections


def test_retrieve_collection_lani():
    collection = Collection.from_json(load("full.json"))
    handler = Replies(
        [
            httpx.Response(
                200, headers={"Content-Type": LANI}, content=marshal(collection)
            )
        ]
    )
    with mock_client(handler) as client:
        assert client.retrieve_collection("ducks") == collection


def test_list_collections_not_a_list():
    handler = Replies([httpx.Response(200, json={})])
    with (
        mock_client(handler) as client,
        pytest.raises(InvalidReply, match="expected a list"),
    ):
        client.list_collections()


def test_create_collection():
    with mock_client(Replies([reply(201, "minimal.json")])) as client:
        geese = client.create_collection("geese")
    assert geese.name == "geese"
    assert geese.id is not None
    assert geese.version is not None
    assert geese.version.scalar == Scalar(1, 1)


@pytest.mark.anyio
async def test_async_create_collection():
    async with mock_async_client(Replies([reply(201, "minimal.json")])) as client:
        geese = await client.create_collection(Collection("geese"))
    assert geese.name == "geese"


def test_retrieve_and_update_collection():
    with mock_client(Replies([reply(), reply()])) as client:
        ducks = client.retrieve_collection("ducks")
        assert ducks.id == DUCKS_ID
        assert ducks.permissions == 4

        updated = client.update_collection(ducks)
    assert updated == ducks


@pytest.mark.anyio
async def test_async_retrieve_and_update_collection():
    async with mock_async_client(Replies([reply(), reply()])) as client:
        ducks = await client.retrieve_collection("ducks")
        assert await client.update_collection(ducks) == ducks


@pytest.mark.parametrize("identifier", IDENTIFIERS)
def test_retrieve_collection_if_none_match(identifier: str):
    handler = Replies([reply()])
    with mock_client(handler) as client:
        ducks = client.retrieve_collection(identifier, if_none_match=Scalar(9, 9))

    assert ducks.name == "ducks"
    assert handler.requests[0].headers["If-None-Match"] == '"9.9"'


@pytest.mark.anyio
@pytest.mark.parametrize("identifier", IDENTIFIERS)
async def test_async_retrieve_collection_if_none_match(identifier: str):
    handler = Replies([reply()])
    async with mock_async_client(handler) as client:
        ducks = await client.retrieve_collection(identifier, if_none_match=Scalar(9, 9))

    assert ducks.name == "ducks"
    assert handler.requests[0].headers["If-None-Match"] == '"9.9"'


@pytest.mark.parametrize("identifier", IDENTIFIERS)
def test_retrieve_collection_not_modified(identifier: str):
    handler = Replies([httpx.Response(304, content=b"not json")])
    with mock_client(handler) as client, pytest.raises(NotModified):
        client.retrieve_collection(identifier, if_none_match="1.1")
    assert handler.requests[0].headers["If-None-Match"] == '"1.1"'


@pytest.mark.anyio
@pytest.mark.parametrize("identifier", IDENTIFIERS)
async def test_async_retrieve_collection_not_modified(identifier: str):
    handler = Replies([httpx.Response(304, content=b"not json")])
    async with mock_async_client(handler) as client:
        with pytest.raises(NotModified):
            await client.retrieve_collection(identifier, if_none_match="1.1")
    assert handler.requests[0].headers["If-None-Match"] == '"1.1"'


def test_retrieve_collection_conditional_not_found():
    handler = Replies([error(404, NO_COLLECTION)()])
    with mock_client(handler) as client, pytest.raises(NotFound):
        client.retrieve_collection("geese", if_none_match="*")
    assert handler.requests[0].headers["If-None-Match"] == "*"


@pytest.mark.anyio
async def test_async_retrieve_collection_conditional_not_found():
    handler = Replies([error(404, NO_COLLECTION)()])
    async with mock_async_client(handler) as client:
        with pytest.raises(NotFound):
            await client.retrieve_collection("geese", if_none_match="*")
    assert handler.requests[0].headers["If-None-Match"] == "*"


def test_retrieve_collection_invalid_etag():
    handler = Replies([])
    with mock_client(handler) as client, pytest.raises(InvalidETag):
        client.retrieve_collection("ducks", if_none_match='"1.1"')
    assert handler.requests == []


@pytest.mark.anyio
async def test_async_retrieve_collection_invalid_etag():
    handler = Replies([])
    async with mock_async_client(handler) as client:
        with pytest.raises(InvalidETag):
            await client.retrieve_collection("ducks", if_none_match='"1.1"')
    assert handler.requests == []


def test_delete_collection():
    with mock_client(Replies([reply(204, None)])) as client:
        assert client.delete_collection("ducks") is None


##########################################################################
## Errors
##########################################################################


def error(status: int, message: str) -> Callable[[], httpx.Response]:
    return lambda: httpx.Response(status, json={"success": False, "error": message})


NO_COLLECTION = "collection with specified ID or name does not exist"

# A collection method, its arguments, an error reply, and the exception it raises.
ERRORS = [
    pytest.param(
        "create_collection",
        ("ducks",),
        error(409, "collection with specified name already exists"),
        AlreadyExists,
        id="create-exists",
    ),
    pytest.param(
        "create_collection",
        ("bad name!",),
        error(400, "identifier names cannot contain spaces or punctuation"),
        APIError,
        id="create-invalid-name",
    ),
    pytest.param(
        "retrieve_collection",
        ("geese",),
        error(404, NO_COLLECTION),
        NotFound,
        id="retrieve-not-found",
    ),
    pytest.param(
        "update_collection",
        (Collection("geese"),),
        error(404, NO_COLLECTION),
        NotFound,
        id="update-not-found",
    ),
    pytest.param(
        "delete_collection",
        ("geese",),
        error(404, NO_COLLECTION),
        NotFound,
        id="delete-not-found",
    ),
    pytest.param(
        "list_collections",
        (),
        lambda: httpx.Response(500, text="internal error"),
        APIError,
        id="list-server-error",
    ),
]


@pytest.mark.parametrize("name,args,factory,cls", ERRORS)
def test_errors(
    name: str,
    args: tuple[Any, ...],
    factory: Callable[[], httpx.Response],
    cls: type[APIError],
):
    with mock_client(Replies([factory()])) as client, pytest.raises(cls) as info:
        getattr(client, name)(*args)
    assert type(info.value) is cls


@pytest.mark.anyio
@pytest.mark.parametrize("name,args,factory,cls", ERRORS)
async def test_async_errors(
    name: str,
    args: tuple[Any, ...],
    factory: Callable[[], httpx.Response],
    cls: type[APIError],
):
    async with mock_async_client(Replies([factory()])) as client:
        with pytest.raises(cls) as info:
            await getattr(client, name)(*args)
    assert type(info.value) is cls


def test_update_collection_without_identifier():
    """
    A collection without an ID or a name cannot be updated, and no request is sent.
    """
    handler = Replies([])
    with (
        mock_client(handler) as client,
        pytest.raises(InvalidRequest, match="needs an ID or a name"),
    ):
        client.update_collection(Collection(permissions=6))
    assert handler.requests == []


@pytest.mark.anyio
async def test_async_update_collection_without_identifier():
    async with mock_async_client(Replies([])) as client:
        with pytest.raises(InvalidRequest):
            await client.update_collection(Collection())


##########################################################################
## Databases
##########################################################################


@pytest.mark.parametrize(
    "dsn,path",
    [
        pytest.param("honu://localhost/reef", "/v1/db/reef/clct", id="reef"),
        pytest.param("honu://localhost/REEF", "/v1/db/reef/clct", id="canonical"),
        pytest.param(
            "honu://localhost/Cafe%CC%81", "/v1/db/caf%C3%A9/clct", id="composed"
        ),
        pytest.param(
            "honu://localhost:3264/Reef?tlsmode=disable",
            "/v1/db/reef/clct",
            id="options",
        ),
    ],
)
def test_collections_path(dsn: str, path: str):
    """
    The collections are under the DSN's database, in its canonical form and escaped.
    """
    handler = Replies([reply(name="list.json")])
    with mock_client(handler, dsn) as client:
        client.list_collections()
    assert handler.requests[0].url.raw_path.decode() == path


def test_database_dsn_object():
    """
    A parsed DSN keeps the database as written, and the client uses its canonical
    form.
    """
    dsn = parse_dsn("honu://localhost/REEF?tlsmode=disable")
    assert dsn.database == "REEF"
    with Client(dsn, transport=httpx.MockTransport(Replies([]))) as client:
        assert client.database == "reef"


def test_invalid_database_dsn_object():
    """
    A DSN created without parse_dsn is checked too, as Go's NewDSN does.
    """
    dsn = DSNType(host="localhost", database="two words", tls_mode=TLSMode.DISABLE)
    with pytest.raises(InvalidDSN, match='database "two words"'):
        Client(dsn, transport=httpx.MockTransport(Replies([])))


# Each collection method and its arguments.
METHODS = [
    pytest.param("list_collections", (), id="list"),
    pytest.param("create_collection", ("ducks",), id="create"),
    pytest.param("retrieve_collection", ("ducks",), id="retrieve"),
    pytest.param("update_collection", (Collection("ducks"),), id="update"),
    pytest.param("delete_collection", ("ducks",), id="delete"),
]


@pytest.mark.parametrize("name,args", METHODS)
def test_no_database(name: str, args: tuple[Any, ...]):
    """
    A client whose DSN names no database raises NoDatabase from every collection
    method without sending a request.
    """
    handler = Replies([])
    with (
        mock_client(handler, NO_DATABASE_DSN) as client,
        pytest.raises(NoDatabase) as info,
    ):
        getattr(client, name)(*args)
    assert handler.requests == []
    assert str(info.value) == (
        "the dsn must name a database to access its collections, objects, and indexes"
    )


@pytest.mark.anyio
@pytest.mark.parametrize("name,args", METHODS)
async def test_async_no_database(name: str, args: tuple[Any, ...]):
    handler = Replies([])
    async with mock_async_client(handler, NO_DATABASE_DSN) as client:
        with pytest.raises(NoDatabase):
            await getattr(client, name)(*args)
    assert handler.requests == []


@pytest.mark.parametrize("name", ["retrieve_collection", "delete_collection"])
def test_empty_collection_id(name: str):
    """
    An empty ID or name raises InvalidRequest without sending a request, since
    /v1/db/{db}/clct/ names no collection.
    """
    handler = Replies([])
    with (
        mock_client(handler) as client,
        pytest.raises(InvalidRequest, match="the collection needs an ID or a name"),
    ):
        getattr(client, name)("")
    assert handler.requests == []


@pytest.mark.anyio
@pytest.mark.parametrize("name", ["retrieve_collection", "delete_collection"])
async def test_async_empty_collection_id(name: str):
    handler = Replies([])
    async with mock_async_client(handler) as client:
        with pytest.raises(InvalidRequest, match="needs an ID or a name"):
            await getattr(client, name)("")
    assert handler.requests == []
