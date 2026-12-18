"""
Test the database methods, and the collections of clients with and without a database,
against each test replica with both clients. They mirror TestDatabases and
TestDatabaseClients of the Go client (pkg/client/databases_test.go).
"""

from collections.abc import Iterator, AsyncIterator

import pytest

from honu.client import Client, AsyncClient
from honu.metadata import Scalar, Database
from honu.exceptions import (
    APIError,
    NotFound,
    NoDatabase,
    NotModified,
    AlreadyExists,
)

from .conftest import DATABASE, Replica

pytestmark = pytest.mark.integration

# The process ID of the replicas (HONU_PID in docker-compose.yaml).
PID = 1


def clean(client: Client) -> None:
    """
    Drops every database except the test database, and every collection of the test
    database, so that each test starts as if the replica were new.
    """
    for database in client.list_databases():
        if database.name != DATABASE:
            client.drop_database(database.name)

    for collection in client.list_collections():
        client.delete_collection(collection.id or collection.name)


@pytest.fixture
def honu(client: Client) -> Iterator[Client]:
    """
    A blocking client of the test database on each test replica, which starts and
    ends with only the test database and no collections.
    """
    clean(client)
    yield client
    clean(client)


@pytest.fixture
async def async_honu(
    honu: Client, async_client: AsyncClient
) -> AsyncIterator[AsyncClient]:
    """
    An asyncio client of the test database on each test replica, which starts and
    ends as honu does.
    """
    yield async_client
    clean(honu)


def names(databases: list[Database]) -> list[str]:
    return sorted(database.name for database in databases)


##########################################################################
## Databases
##########################################################################


def test_databases(honu: Client):
    """
    A database is created, listed, retrieved, and dropped by its name in any case, and
    the system database cannot be reached.
    """
    assert names(honu.list_databases()) == [DATABASE]

    lagoon = honu.create_database(Database("Lagoon", flags=1))
    assert lagoon.name == "lagoon"
    assert lagoon.id is not None
    assert lagoon.flags == 1
    assert lagoon.version is not None
    assert lagoon.version.scalar.pid == PID

    retrieved = honu.retrieve_database("LAGOON")
    assert retrieved.id == lagoon.id
    assert names(honu.list_databases()) == ["lagoon", DATABASE]

    with pytest.raises(AlreadyExists):
        honu.create_database("LAGOON")

    for name in ("honu", "HONU", "two words"):
        with pytest.raises(APIError) as info:
            honu.create_database(name)
        assert info.value.status_code == 400, name

    with pytest.raises(NotFound):
        honu.retrieve_database("honu")
    with pytest.raises(NotFound):
        honu.drop_database("honu")

    honu.drop_database("Lagoon")

    with pytest.raises(NotFound):
        honu.retrieve_database("lagoon")
    with pytest.raises(NotFound):
        honu.drop_database("lagoon")


@pytest.mark.anyio
async def test_async_databases(async_honu: AsyncClient):
    assert names(await async_honu.list_databases()) == [DATABASE]

    lagoon = await async_honu.create_database("Lagoon")
    assert lagoon.name == "lagoon"
    assert (await async_honu.retrieve_database("LAGOON")).id == lagoon.id

    with pytest.raises(AlreadyExists):
        await async_honu.create_database("lagoon")
    with pytest.raises(NotFound):
        await async_honu.retrieve_database("honu")

    await async_honu.drop_database("LAGOON")
    with pytest.raises(NotFound):
        await async_honu.drop_database("lagoon")


##########################################################################
## Clients of databases
##########################################################################


def test_database_clients(honu: Client, replica: Replica):
    """
    A client whose DSN names a database reads and writes the collections of that
    database, and can still manage the other databases. A client whose DSN names no
    database can manage databases but cannot reach collections.
    """
    honu.create_database("lagoon")
    honu.create_collection("ducks")

    with replica.client("LAGOON") as lagoon, replica.client("") as admin:
        assert lagoon.database == "lagoon"
        lagoon.create_collection("ducks")
        lagoon.create_collection("geese")

        assert len(lagoon.list_collections()) == 2
        assert [c.name for c in honu.list_collections()] == ["ducks"]

        # A client without a database manages databases, but has no collections.
        assert names(admin.list_databases()) == ["lagoon", DATABASE]
        with pytest.raises(NoDatabase):
            admin.list_collections()

        # The lagoon client can drop another database, and then its own.
        lagoon.create_database("kelp")
        lagoon.drop_database("kelp")
        admin.drop_database("lagoon")

        with pytest.raises(NotFound):
            lagoon.list_collections()

    assert [c.name for c in honu.list_collections()] == ["ducks"]


@pytest.mark.anyio
async def test_async_database_clients(async_honu: AsyncClient, replica: Replica):
    await async_honu.create_database("lagoon")
    await async_honu.create_collection("ducks")

    async with replica.async_client("lagoon") as lagoon:
        await lagoon.create_collection("geese")
        assert [c.name for c in await lagoon.list_collections()] == ["geese"]
        assert [c.name for c in await async_honu.list_collections()] == ["ducks"]

        await async_honu.drop_database("lagoon")
        with pytest.raises(NotFound):
            await lagoon.list_collections()

    async with replica.async_client("") as admin:
        with pytest.raises(NoDatabase):
            await admin.create_collection("ducks")


##########################################################################
## Conditional retrieves
##########################################################################


def test_retrieve_database_if_none_match(honu: Client):
    lagoon = honu.create_database("lagoon")
    assert lagoon.version is not None
    current = lagoon.version.scalar

    with pytest.raises(NotModified):
        honu.retrieve_database("lagoon", if_none_match=current)
    with pytest.raises(NotModified):
        honu.retrieve_database("LAGOON", if_none_match=(Scalar(PID, 99), current))

    stale = honu.retrieve_database("lagoon", if_none_match=Scalar(PID, 99))
    assert stale.id == lagoon.id

    with pytest.raises(NotFound):
        honu.retrieve_database("kelp", if_none_match="*")


@pytest.mark.anyio
async def test_async_retrieve_database_if_none_match(async_honu: AsyncClient):
    lagoon = await async_honu.create_database("lagoon")
    assert lagoon.version is not None
    current = lagoon.version.scalar

    with pytest.raises(NotModified):
        await async_honu.retrieve_database("lagoon", if_none_match=current)
    with pytest.raises(NotModified):
        await async_honu.retrieve_database(
            "LAGOON", if_none_match=(Scalar(PID, 99), current)
        )

    stale = await async_honu.retrieve_database("lagoon", if_none_match=Scalar(PID, 99))
    assert stale.id == lagoon.id

    with pytest.raises(NotFound):
        await async_honu.retrieve_database("kelp", if_none_match="*")
