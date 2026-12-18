"""
Test the database methods of the blocking and asyncio clients against a mocked
transport: the requests they send, the replies they decode, and their errors. The
replies in tests/testdata/databases were captured from a v0.8.0 replica, and the error
replies have its messages.
"""

import json

from typing import Any
from pathlib import Path
from collections.abc import Callable

import httpx
import pytest

from mocks import DSN, Replies

from honu.lani import marshal, unmarshal
from honu.client import Client, AsyncClient
from honu.request import DEFAULT_FORMAT
from honu.metadata import Scalar, Database, Compression, CompressionAlgorithm
from honu.exceptions import (
    JSON,
    LANI,
    APIError,
    NotFound,
    ErrorDetail,
    InvalidETag,
    NotModified,
    InvalidReply,
    AlreadyExists,
    InvalidRequest,
)

DATABASES = Path(__file__).parent / "testdata" / "databases"


def load(name: str) -> Any:  # noqa: ANN401 (any JSON value)
    return json.loads((DATABASES / name).read_text())


def reply(status: int = 200, name: str | None = "minimal.json") -> httpx.Response:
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


# Each database method: its name and arguments, the reply it gets, and the method,
# path (escaped), and JSON body of the request it sends.
OPERATIONS = [
    pytest.param(
        "list_databases",
        (),
        lambda: reply(name="list.json"),
        "GET",
        "/v1/db",
        None,
        id="list",
    ),
    pytest.param(
        "create_database",
        ("reef",),
        lambda: reply(201),
        "POST",
        "/v1/db",
        {"name": "reef"},
        id="create-by-name",
    ),
    pytest.param(
        "create_database",
        (
            Database(
                "Lagoon",
                flags=1,
                compression=Compression(CompressionAlgorithm.GZIP, level=5),
            ),
        ),
        lambda: reply(201),
        "POST",
        "/v1/db",
        {
            "name": "Lagoon",
            "flags": 1,
            "compression": {"algorithm": "GZIP", "level": 5},
        },
        id="create-with-metadata",
    ),
    pytest.param(
        "retrieve_database",
        ("reef",),
        reply,
        "GET",
        "/v1/db/reef",
        None,
        id="retrieve",
    ),
    pytest.param(
        "retrieve_database",
        ("café",),
        reply,
        "GET",
        "/v1/db/caf%C3%A9",
        None,
        id="retrieve-escaped",
    ),
    pytest.param(
        "retrieve_database",
        ("a/b",),
        reply,
        "GET",
        "/v1/db/a%2Fb",
        None,
        id="retrieve-slash-escaped",
    ),
    pytest.param(
        "retrieve_database",
        ("50%",),
        reply,
        "GET",
        "/v1/db/50%25",
        None,
        id="retrieve-percent-escaped",
    ),
    pytest.param(
        "retrieve_database",
        ("a?b#c",),
        reply,
        "GET",
        "/v1/db/a%3Fb%23c",
        None,
        id="retrieve-query-and-fragment-escaped",
    ),
    pytest.param(
        "retrieve_database",
        ("two words",),
        reply,
        "GET",
        "/v1/db/two%20words",
        None,
        id="retrieve-space-escaped",
    ),
    pytest.param(
        "drop_database",
        ("reef",),
        lambda: reply(204, None),
        "DELETE",
        "/v1/db/reef",
        None,
        id="drop",
    ),
    pytest.param(
        "drop_database",
        ("../reef",),
        lambda: reply(204, None),
        "DELETE",
        "/v1/db/..%2Freef",
        None,
        id="drop-dot-segment-escaped",
    ),
    pytest.param(
        "drop_database",
        ("café",),
        lambda: reply(204, None),
        "DELETE",
        "/v1/db/caf%C3%A9",
        None,
        id="drop-escaped",
    ),
]


def check_request(
    request: httpx.Request,
    method: str,
    path: str,
    body: dict[str, Any] | None,
):
    assert request.method == method
    assert request.url.raw_path.decode() == path
    assert request.headers["Accept"] == LANI
    if body is None:
        assert request.content == b""
        assert "Content-Type" not in request.headers
    else:
        assert request.headers["Content-Type"] == LANI
        assert unmarshal(request.content, Database) == Database.from_json(body)


@pytest.mark.parametrize("name,args,factory,method,path,body", OPERATIONS)
def test_requests(
    name: str,
    args: tuple[Any, ...],
    factory: Callable[[], httpx.Response],
    method: str,
    path: str,
    body: dict[str, Any] | None,
):
    handler = Replies([factory()])
    with mock_client(handler) as client:
        getattr(client, name)(*args)
    check_request(handler.requests[0], method, path, body)


@pytest.mark.anyio
@pytest.mark.parametrize("name,args,factory,method,path,body", OPERATIONS)
async def test_async_requests(
    name: str,
    args: tuple[Any, ...],
    factory: Callable[[], httpx.Response],
    method: str,
    path: str,
    body: dict[str, Any] | None,
):
    handler = Replies([factory()])
    async with mock_async_client(handler) as client:
        await getattr(client, name)(*args)
    check_request(handler.requests[0], method, path, body)


@pytest.mark.parametrize(
    "dsn",
    [
        pytest.param("honu://localhost?tlsmode=disable", id="no-database"),
        pytest.param("honu://localhost/reef?tlsmode=disable", id="reef"),
    ],
)
def test_requests_ignore_dsn_database(dsn: str):
    """
    The database methods work whether or not the DSN names a database, and can
    manage databases other than the DSN's.
    """
    handler = Replies([reply(name="list.json"), reply(), reply(204, None)])
    with mock_client(handler, dsn) as client:
        client.list_databases()
        client.retrieve_database("lagoon")
        client.drop_database("lagoon")
    paths = [request.url.raw_path.decode() for request in handler.requests]
    assert paths == ["/v1/db", "/v1/db/lagoon", "/v1/db/lagoon"]


##########################################################################
## Replies
##########################################################################


def test_list_databases():
    with mock_client(Replies([reply(name="list.json")])) as client:
        databases = client.list_databases()
    assert [database.name for database in databases] == ["reef", "lagoon"]
    assert all(isinstance(database, Database) for database in databases)


@pytest.mark.anyio
async def test_async_list_databases():
    async with mock_async_client(Replies([reply(name="list.json")])) as client:
        databases = await client.list_databases()
    assert [database.name for database in databases] == ["reef", "lagoon"]


def test_list_databases_empty():
    """
    A new replica has no databases, and the system database is never listed.
    """
    with mock_client(Replies([httpx.Response(200, json=[])])) as client:
        assert client.list_databases() == []


def test_create_database_json_format():
    handler = Replies([reply(201)])
    with mock_client(handler, format=JSON) as client:
        client.create_database(Database("reef", flags=1))

    request = handler.requests[0]
    assert request.headers["Accept"] == JSON
    assert request.headers["Content-Type"] == JSON
    assert json.loads(request.content) == {"name": "reef", "flags": 1}


def test_list_databases_lani():
    databases = [Database.from_json(item) for item in load("list.json")]
    content = b"".join(marshal(database) for database in databases)
    handler = Replies(
        [httpx.Response(200, headers={"Content-Type": LANI}, content=content)]
    )
    with mock_client(handler) as client:
        assert client.list_databases() == databases


def test_list_databases_not_a_list():
    handler = Replies([httpx.Response(200, json={})])
    with (
        mock_client(handler) as client,
        pytest.raises(InvalidReply, match="expected a list"),
    ):
        client.list_databases()


def test_create_database():
    with mock_client(Replies([reply(201)])) as client:
        reef = client.create_database("Reef")
    assert reef.name == "reef"
    assert reef.id == "5FJZAP7ZR45VWHW37SFJ7R8Z8G"
    assert reef.version is not None
    assert reef.version.scalar == Scalar(1, 1)


@pytest.mark.anyio
async def test_async_create_database():
    async with mock_async_client(Replies([reply(201)])) as client:
        reef = await client.create_database(Database("reef"))
    assert reef.name == "reef"


def test_retrieve_database():
    with mock_client(Replies([reply()])) as client:
        reef = client.retrieve_database("REEF")
    assert reef == Database.from_json(load("minimal.json"))


@pytest.mark.anyio
async def test_async_retrieve_database():
    async with mock_async_client(Replies([reply()])) as client:
        reef = await client.retrieve_database("reef")
    assert reef.name == "reef"


def test_retrieve_database_if_none_match():
    handler = Replies([reply()])
    with mock_client(handler) as client:
        reef = client.retrieve_database("reef", if_none_match=Scalar(9, 9))

    assert reef.name == "reef"
    assert handler.requests[0].headers["If-None-Match"] == '"9.9"'


@pytest.mark.anyio
async def test_async_retrieve_database_if_none_match():
    handler = Replies([reply()])
    async with mock_async_client(handler) as client:
        reef = await client.retrieve_database("reef", if_none_match=Scalar(9, 9))

    assert reef.name == "reef"
    assert handler.requests[0].headers["If-None-Match"] == '"9.9"'


def test_retrieve_database_not_modified():
    handler = Replies([httpx.Response(304, content=b"not json")])
    with mock_client(handler) as client, pytest.raises(NotModified):
        client.retrieve_database("reef", if_none_match="1.1")
    assert handler.requests[0].headers["If-None-Match"] == '"1.1"'


@pytest.mark.anyio
async def test_async_retrieve_database_not_modified():
    handler = Replies([httpx.Response(304, content=b"not json")])
    async with mock_async_client(handler) as client:
        with pytest.raises(NotModified):
            await client.retrieve_database("reef", if_none_match="1.1")
    assert handler.requests[0].headers["If-None-Match"] == '"1.1"'


def test_retrieve_database_conditional_not_found():
    handler = Replies([error(404, NO_DATABASE)()])
    with mock_client(handler) as client, pytest.raises(NotFound):
        client.retrieve_database("kelp", if_none_match="*")
    assert handler.requests[0].headers["If-None-Match"] == "*"


@pytest.mark.anyio
async def test_async_retrieve_database_conditional_not_found():
    handler = Replies([error(404, NO_DATABASE)()])
    async with mock_async_client(handler) as client:
        with pytest.raises(NotFound):
            await client.retrieve_database("kelp", if_none_match="*")
    assert handler.requests[0].headers["If-None-Match"] == "*"


def test_retrieve_database_invalid_etag():
    handler = Replies([])
    with mock_client(handler) as client, pytest.raises(InvalidETag):
        client.retrieve_database("reef", if_none_match='"1.1"')
    assert handler.requests == []


@pytest.mark.anyio
async def test_async_retrieve_database_invalid_etag():
    handler = Replies([])
    async with mock_async_client(handler) as client:
        with pytest.raises(InvalidETag):
            await client.retrieve_database("reef", if_none_match='"1.1"')
    assert handler.requests == []


def test_drop_database():
    with mock_client(Replies([reply(204, None)])) as client:
        assert client.drop_database("reef") is None


@pytest.mark.anyio
async def test_async_drop_database():
    async with mock_async_client(Replies([reply(204, None)])) as client:
        assert await client.drop_database("reef") is None


##########################################################################
## Errors
##########################################################################


def error(
    status: int, message: str, errors: list[dict[str, str]] | None = None
) -> Callable[[], httpx.Response]:
    body: dict[str, Any] = {"success": False, "error": message}
    if errors is not None:
        body["errors"] = errors
    return lambda: httpx.Response(status, json=body)


NO_DATABASE = "database with specified name does not exist"
RESERVED = "identifier name is reserved by the system"

# A database method, its arguments, an error reply, and the exception it raises.
ERRORS = [
    pytest.param(
        "create_database",
        ("REEF",),
        error(409, "database with specified name already exists"),
        AlreadyExists,
        id="create-exists",
    ),
    pytest.param(
        "create_database",
        ("honu",),
        error(
            400,
            f"invalid field name: {RESERVED}",
            [{"field": "name", "error": RESERVED}],
        ),
        APIError,
        id="create-reserved",
    ),
    pytest.param(
        "retrieve_database",
        ("honu",),
        error(404, NO_DATABASE),
        NotFound,
        id="retrieve-system-database",
    ),
    pytest.param(
        "retrieve_database",
        ("kelp",),
        error(404, NO_DATABASE),
        NotFound,
        id="retrieve-not-found",
    ),
    pytest.param(
        "drop_database",
        ("kelp",),
        error(404, NO_DATABASE),
        NotFound,
        id="drop-not-found",
    ),
    pytest.param(
        "list_databases",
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


def test_create_database_invalid_name():
    """
    The replica, not the client, validates the name of a new database, and its 400
    reply names the field.
    """
    message = "identifier names cannot contain spaces or punctuation"
    details = [{"field": "name", "error": message}]
    handler = Replies([error(400, f"invalid field name: {message}", details)()])
    with mock_client(handler) as client, pytest.raises(APIError) as info:
        client.create_database("two words")
    assert info.value.status_code == 400
    assert info.value.details == (ErrorDetail(field="name", error=message),)
    assert unmarshal(handler.requests[0].content, Database) == Database(
        name="two words"
    )


@pytest.mark.parametrize("name", ["retrieve_database", "drop_database"])
def test_empty_database_name(name: str):
    """
    An empty name raises InvalidRequest without sending a request, since /v1/db/
    does not name a database.
    """
    handler = Replies([])
    with (
        mock_client(handler) as client,
        pytest.raises(InvalidRequest, match="the database needs a name"),
    ):
        getattr(client, name)("")
    assert handler.requests == []


@pytest.mark.anyio
@pytest.mark.parametrize("name", ["retrieve_database", "drop_database"])
async def test_async_empty_database_name(name: str):
    handler = Replies([])
    async with mock_async_client(handler) as client:
        with pytest.raises(InvalidRequest, match="the database needs a name"):
            await getattr(client, name)("")
    assert handler.requests == []
