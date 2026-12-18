"""
Test the collection methods against each test replica, with both clients. They mirror
the collection tests of the Go client (pkg/client/collections_test.go).
"""

from collections.abc import Iterator, AsyncIterator

import pytest

from honu.ulid import new_ulid
from honu.client import Client, AsyncClient
from honu.metadata import Scalar, Collection
from honu.exceptions import APIError, NotFound, NotModified, AlreadyExists

pytestmark = pytest.mark.integration

# The process ID of the replicas (HONU_PID in docker-compose.yaml).
PID = 1


def drop_all(client: Client) -> None:
    for collection in client.list_collections():
        client.delete_collection(collection.id or collection.name)


async def async_drop_all(client: AsyncClient) -> None:
    for collection in await client.list_collections():
        await client.delete_collection(collection.id or collection.name)


@pytest.fixture
def honu(client: Client) -> Iterator[Client]:
    """
    A blocking client of each test replica, which starts and ends with no collections.
    """
    drop_all(client)
    yield client
    drop_all(client)


@pytest.fixture
async def async_honu(async_client: AsyncClient) -> AsyncIterator[AsyncClient]:
    """
    An asyncio client of each test replica, which starts and ends with no collections.
    """
    await async_drop_all(async_client)
    yield async_client
    await async_drop_all(async_client)


##########################################################################
## Create
##########################################################################


def test_create_collection(honu: Client):
    ducks = honu.create_collection("ducks")
    assert ducks.name == "ducks"
    assert ducks.id is not None
    assert ducks.version is not None
    assert ducks.version.scalar.pid == PID
    assert ducks.version.region == "localhost"
    assert ducks.created is not None

    cafe = honu.create_collection(Collection("café"))
    assert cafe.name == "café"

    with pytest.raises(AlreadyExists):
        honu.create_collection("ducks")


@pytest.mark.anyio
async def test_async_create_collection(async_honu: AsyncClient):
    ducks = await async_honu.create_collection("ducks")
    assert ducks.name == "ducks"
    assert ducks.id is not None

    cafe = await async_honu.create_collection(Collection("café"))
    assert cafe.name == "café"

    with pytest.raises(AlreadyExists):
        await async_honu.create_collection("ducks")


def test_create_collection_invalid_name(honu: Client):
    with pytest.raises(APIError) as info:
        honu.create_collection("no spaces allowed")
    assert info.value.status_code == 400


##########################################################################
## List
##########################################################################


def test_list_collections(honu: Client):
    assert honu.list_collections() == []

    honu.create_collection("ducks")
    honu.create_collection("café")

    names = sorted(collection.name for collection in honu.list_collections())
    assert names == ["café", "ducks"]


@pytest.mark.anyio
async def test_async_list_collections(async_honu: AsyncClient):
    assert await async_honu.list_collections() == []

    await async_honu.create_collection("ducks")
    await async_honu.create_collection("café")

    collections = await async_honu.list_collections()
    names = sorted(collection.name for collection in collections)
    assert names == ["café", "ducks"]


##########################################################################
## Retrieve
##########################################################################


def test_retrieve_collection(honu: Client):
    ducks = honu.create_collection("ducks")
    cafe = honu.create_collection("café")
    assert ducks.id is not None
    assert ducks.version is not None

    for identifier in ("ducks", ducks.id):
        retrieved = honu.retrieve_collection(identifier)
        assert retrieved.id == ducks.id
        assert retrieved.version is not None
        assert retrieved.version.scalar == ducks.version.scalar
        assert retrieved.version.created == ducks.version.created

    assert honu.retrieve_collection("café").id == cafe.id

    with pytest.raises(NotFound):
        honu.retrieve_collection("geese")


@pytest.mark.anyio
async def test_async_retrieve_collection(async_honu: AsyncClient):
    ducks = await async_honu.create_collection("ducks")
    cafe = await async_honu.create_collection("café")
    assert ducks.id is not None

    for identifier in ("ducks", ducks.id):
        assert (await async_honu.retrieve_collection(identifier)).id == ducks.id

    assert (await async_honu.retrieve_collection("café")).id == cafe.id

    with pytest.raises(NotFound):
        await async_honu.retrieve_collection("geese")


##########################################################################
## Update
##########################################################################


def test_update_collection(honu: Client):
    ducks = honu.create_collection("ducks")
    assert ducks.version is not None
    owner = new_ulid()

    updated = honu.update_collection(
        Collection("ducks", owner=owner, permissions=6),
    )
    assert updated.owner == owner
    assert updated.permissions == 6
    assert updated.version is not None
    assert updated.version.scalar.vid == ducks.version.scalar.vid + 1

    updated = honu.update_collection(
        Collection(id=ducks.id, owner=owner, permissions=4),
    )
    assert updated.permissions == 4
    assert updated.name == "ducks"

    with pytest.raises(APIError, match="cannot be changed") as info:
        honu.update_collection(Collection("geese", id=ducks.id))
    assert info.value.status_code == 400

    with pytest.raises(NotFound):
        honu.update_collection(Collection("geese"))


@pytest.mark.anyio
async def test_async_update_collection(async_honu: AsyncClient):
    ducks = await async_honu.create_collection("ducks")

    updated = await async_honu.update_collection(Collection("ducks", permissions=6))
    assert updated.permissions == 6

    updated = await async_honu.update_collection(Collection(id=ducks.id, permissions=4))
    assert updated.permissions == 4
    assert updated.name == "ducks"

    with pytest.raises(APIError, match="cannot be changed"):
        await async_honu.update_collection(Collection("geese", id=ducks.id))

    with pytest.raises(NotFound):
        await async_honu.update_collection(Collection("geese"))


##########################################################################
## Delete
##########################################################################


def test_delete_collection(honu: Client):
    honu.create_collection("ducks")
    cafe = honu.create_collection("café")
    assert cafe.id is not None

    assert honu.delete_collection("ducks") is None
    with pytest.raises(NotFound):
        honu.retrieve_collection("ducks")
    with pytest.raises(NotFound):
        honu.delete_collection("ducks")

    honu.delete_collection(cafe.id)
    assert honu.list_collections() == []


@pytest.mark.anyio
async def test_async_delete_collection(async_honu: AsyncClient):
    await async_honu.create_collection("ducks")
    cafe = await async_honu.create_collection("café")
    assert cafe.id is not None

    await async_honu.delete_collection("ducks")
    with pytest.raises(NotFound):
        await async_honu.retrieve_collection("ducks")
    with pytest.raises(NotFound):
        await async_honu.delete_collection("ducks")

    await async_honu.delete_collection(cafe.id)
    assert await async_honu.list_collections() == []


##########################################################################
## Conditional retrieves
##########################################################################


def test_retrieve_collection_if_none_match(honu: Client):
    ducks = honu.create_collection("ducks")
    assert ducks.id is not None
    assert ducks.version is not None
    current = ducks.version.scalar

    for identifier in ("ducks", ducks.id):
        with pytest.raises(NotModified):
            honu.retrieve_collection(identifier, if_none_match=current)

    stale = honu.retrieve_collection("ducks", if_none_match=Scalar(PID, 99))
    assert stale.id == ducks.id

    updated = honu.update_collection(Collection("ducks", permissions=6))
    changed = honu.retrieve_collection("ducks", if_none_match=current)
    assert changed.permissions == 6
    assert changed.version == updated.version

    with pytest.raises(NotFound):
        honu.retrieve_collection("geese", if_none_match="*")


@pytest.mark.anyio
async def test_async_retrieve_collection_if_none_match(async_honu: AsyncClient):
    ducks = await async_honu.create_collection("ducks")
    assert ducks.id is not None
    assert ducks.version is not None
    current = ducks.version.scalar

    for identifier in ("ducks", ducks.id):
        with pytest.raises(NotModified):
            await async_honu.retrieve_collection(identifier, if_none_match=current)

    stale = await async_honu.retrieve_collection("ducks", if_none_match=Scalar(PID, 99))
    assert stale.id == ducks.id

    updated = await async_honu.update_collection(Collection("ducks", permissions=6))
    changed = await async_honu.retrieve_collection("ducks", if_none_match=current)
    assert changed.permissions == 6
    assert changed.version == updated.version

    with pytest.raises(NotFound):
        await async_honu.retrieve_collection("geese", if_none_match="*")
