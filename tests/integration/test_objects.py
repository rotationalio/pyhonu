"""
Test the object methods against each test replica, with both clients. They mirror
the object tests of the Go client (pkg/client/objects_test.go), and add the MIME
types that the client detects and the tombstones of deleted objects.
"""

from datetime import UTC, datetime
from dataclasses import asdict, dataclass
from collections.abc import Iterator, AsyncIterator

import pytest

import honu

from honu.ulid import new_ulid
from honu.client import Client, AsyncClient
from honu.objects import ObjectState
from honu.metadata import Scalar, SchemaVersion
from honu.exceptions import (
    Deleted,
    APIError,
    NotFound,
    NotModified,
    AlreadyExists,
    InvalidRequest,
    VersionMismatch,
)

pytestmark = pytest.mark.integration

# The process ID of the replicas (HONU_PID in docker-compose.yaml).
PID = 1

TEXT = "text/plain"
NO_COLLECTION = "collection with specified ID or name does not exist"


def reset(client: Client) -> None:
    """
    Drops every collection, with its objects, and creates the ducks collection.
    """
    for collection in client.list_collections():
        client.delete_collection(collection.id or collection.name)
    client.create_collection("ducks")


async def async_reset(client: AsyncClient) -> None:
    for collection in await client.list_collections():
        await client.delete_collection(collection.id or collection.name)
    await client.create_collection("ducks")


@pytest.fixture
def honu_client(client: Client) -> Iterator[Client]:
    """
    A blocking client of each test replica with an empty ducks collection.
    """
    reset(client)
    yield client
    reset(client)


@pytest.fixture
async def async_honu(async_client: AsyncClient) -> AsyncIterator[AsyncClient]:
    """
    An asyncio client of each test replica with an empty ducks collection.
    """
    await async_reset(async_client)
    yield async_client
    await async_reset(async_client)


def version(metadata: honu.Metadata) -> Scalar:
    """
    Returns the scalar of the metadata's version, which every stored object has.
    """
    assert metadata.version is not None
    return metadata.version.scalar


def object_id(metadata: honu.Metadata) -> str:
    """
    Returns the object ID of the metadata, which every stored object has.
    """
    assert metadata.object_id is not None
    return metadata.object_id


##########################################################################
## Create
##########################################################################


def test_create_object(honu_client: Client):
    schema = SchemaVersion("duck", 1)
    owner = new_ulid()

    mallard = honu_client.create_object(
        "ducks", b"quack", TEXT, schema=schema, owner=owner
    )
    assert mallard.object_id is not None
    assert version(mallard).pid == PID
    assert mallard.mime == TEXT
    assert mallard.schema == schema
    assert mallard.owner == owner
    assert mallard.collection_id is not None

    teal_id = new_ulid()
    teal = honu_client.create_object("ducks", b"teal", TEXT, object_id=teal_id.lower())
    assert teal.object_id == teal_id

    with pytest.raises(AlreadyExists):
        honu_client.create_object("ducks", b"again", TEXT, object_id=teal_id)

    with pytest.raises(APIError) as info:
        honu_client.create_object("ducks", b"no type", "")
    assert info.value.status_code == 415

    with pytest.raises(NotFound, match=NO_COLLECTION):
        honu_client.create_object("geese", b"honk", TEXT)


@pytest.mark.anyio
async def test_async_create_object(async_honu: AsyncClient):
    mallard = await async_honu.create_object(
        "ducks", b"quack", TEXT, schema=SchemaVersion("duck", 1)
    )
    assert mallard.object_id is not None
    assert version(mallard).pid == PID
    assert mallard.schema == SchemaVersion("duck", 1)

    with pytest.raises(AlreadyExists):
        await async_honu.create_object(
            "ducks", b"again", TEXT, object_id=object_id(mallard)
        )

    with pytest.raises(NotFound):
        await async_honu.create_object("geese", b"honk", TEXT)


@pytest.mark.parametrize(
    "data,mime",
    [
        pytest.param(b'{"name": "Mallard"}', "application/json", id="json"),
        pytest.param("quack 🦆".encode(), "text/plain; charset=utf-8", id="text"),
        pytest.param(b"\x00\x01\x02", "application/octet-stream", id="binary"),
    ],
)
def test_create_object_detects_mime(honu_client: Client, data: bytes, mime: str):
    """
    The replica stores the MIME type that the client detects, and returns the
    document with it.
    """
    created = honu_client.create_object("ducks", data)
    assert created.mime == mime

    obj = honu_client.retrieve_object("ducks", object_id(created))
    assert obj.data == data
    assert obj.metadata.mime == mime


##########################################################################
## Exists
##########################################################################


def test_object_exists(honu_client: Client):
    live = honu_client.create_object("ducks", b"live", TEXT)
    deleted = honu_client.create_object("ducks", b"deleted", TEXT)
    destroyed = honu_client.create_object("ducks", b"destroyed", TEXT)
    honu_client.delete_object("ducks", object_id(deleted))
    honu_client.destroy_object("ducks", object_id(destroyed))

    for metadata, state in (
        (live, ObjectState.LIVE),
        (deleted, ObjectState.DELETED),
        (destroyed, ObjectState.DELETED),
    ):
        assert honu_client.object_exists("ducks", object_id(metadata)) is state
    assert honu_client.object_exists("ducks", new_ulid()) is ObjectState.NOT_FOUND

    # The reply to HEAD has no body, so a missing collection cannot be told apart.
    state = honu_client.object_exists("geese", object_id(live))
    assert state is ObjectState.NOT_FOUND


@pytest.mark.anyio
async def test_async_object_exists(async_honu: AsyncClient):
    live = await async_honu.create_object("ducks", b"live", TEXT)
    oid = object_id(live)
    assert await async_honu.object_exists("ducks", oid) is ObjectState.LIVE

    await async_honu.delete_object("ducks", oid)
    assert await async_honu.object_exists("ducks", oid) is ObjectState.DELETED
    assert await async_honu.object_exists("ducks", new_ulid()) is (
        ObjectState.NOT_FOUND
    )


##########################################################################
## Retrieve
##########################################################################


def test_retrieve_object(honu_client: Client):
    owner = new_ulid()
    mallard = honu_client.create_object(
        "ducks", b"quack", TEXT, schema=SchemaVersion("duck", 1, 2, 3), owner=owner
    )
    oid = object_id(mallard)

    obj = honu_client.retrieve_object("ducks", oid)
    assert obj.data == b"quack"
    assert obj.metadata.object_id == oid
    assert version(obj.metadata) == version(mallard)
    assert obj.metadata.mime == TEXT
    assert obj.metadata.schema == SchemaVersion("duck", 1, 2, 3)
    assert obj.metadata.owner == owner
    assert obj.metadata.created == mallard.created

    meta = honu_client.retrieve_metadata("ducks", oid)
    assert meta == mallard

    honu_client.delete_object("ducks", oid)
    with pytest.raises(Deleted):
        honu_client.retrieve_object("ducks", oid)
    with pytest.raises(Deleted):
        honu_client.retrieve_metadata("ducks", oid)

    missing = new_ulid()
    with pytest.raises(NotFound) as info:
        honu_client.retrieve_object("ducks", missing)
    assert type(info.value) is NotFound
    with pytest.raises(NotFound) as info:
        honu_client.retrieve_metadata("ducks", missing)
    assert type(info.value) is NotFound

    with pytest.raises(NotFound, match=NO_COLLECTION):
        honu_client.retrieve_object("geese", missing)


@pytest.mark.anyio
async def test_async_retrieve_object(async_honu: AsyncClient):
    mallard = await async_honu.create_object("ducks", b"quack", TEXT)
    oid = object_id(mallard)

    obj = await async_honu.retrieve_object("ducks", oid)
    assert obj.data == b"quack"
    assert version(obj.metadata) == version(mallard)
    assert await async_honu.retrieve_metadata("ducks", oid) == mallard

    with pytest.raises(NotFound):
        await async_honu.retrieve_object("ducks", new_ulid())


def test_retrieve_deleted_object_tombstone(honu_client: Client):
    """
    Retrieving a deleted object raises Deleted with its tombstone, the version that
    follows the deleted one.
    """
    group = new_ulid()
    mallard = honu_client.create_object("ducks", b"quack", TEXT, group=group)
    oid = object_id(mallard)
    honu_client.delete_object("ducks", oid)

    with pytest.raises(Deleted) as info:
        honu_client.retrieve_object("ducks", oid)

    tombstone = info.value.tombstone
    assert tombstone is not None
    assert tombstone.object_id == oid
    assert tombstone.is_tombstone
    assert version(tombstone) > version(mallard)
    assert tombstone.group == group
    assert tombstone.created == mallard.created


##########################################################################
## Update
##########################################################################


def test_update_object(honu_client: Client):
    owner = new_ulid()
    mallard = honu_client.create_object("ducks", b"quack", TEXT, owner=owner)
    oid = object_id(mallard)

    updated = honu_client.update_object(
        "ducks", oid, b"QUACK", TEXT, expected=version(mallard)
    )
    assert version(updated) > version(mallard)
    assert updated.owner == owner
    assert honu_client.retrieve_object("ducks", oid).data == b"QUACK"

    stale = version(mallard)
    with pytest.raises(VersionMismatch):
        honu_client.update_object("ducks", oid, b"stale", TEXT, expected=stale)

    latest = honu_client.update_object("ducks", oid, b"unconditional", TEXT)
    assert version(latest) > version(updated)

    with pytest.raises(InvalidRequest, match="the object needs an ID"):
        honu_client.update_object("ducks", "", b"no id", TEXT)

    with pytest.raises(NotFound) as info:
        honu_client.update_object("ducks", new_ulid(), b"never stored", TEXT)
    assert type(info.value) is NotFound

    honu_client.delete_object("ducks", oid)
    with pytest.raises(Deleted):
        honu_client.update_object("ducks", oid, b"deleted", TEXT)


@pytest.mark.anyio
async def test_async_update_object(async_honu: AsyncClient):
    mallard = await async_honu.create_object("ducks", b"quack", TEXT)
    oid = object_id(mallard)

    updated = await async_honu.update_object(
        "ducks", oid, b"QUACK", expected=version(mallard)
    )
    assert version(updated) > version(mallard)
    assert updated.mime == "text/plain; charset=utf-8"

    with pytest.raises(VersionMismatch):
        await async_honu.update_object(
            "ducks", oid, b"stale", TEXT, expected=version(mallard)
        )


##########################################################################
## Delete and destroy
##########################################################################


def test_delete_object(honu_client: Client):
    mallard = honu_client.create_object("ducks", b"quack", TEXT)
    oid = object_id(mallard)
    honu_client.delete_object("ducks", oid)

    with pytest.raises(Deleted):
        honu_client.retrieve_object("ducks", oid)

    for missing in (oid, new_ulid()):
        with pytest.raises(NotFound) as info:
            honu_client.delete_object("ducks", missing)
        assert type(info.value) is NotFound


@pytest.mark.anyio
async def test_async_delete_object(async_honu: AsyncClient):
    mallard = await async_honu.create_object("ducks", b"quack", TEXT)
    oid = object_id(mallard)
    await async_honu.delete_object("ducks", oid)

    with pytest.raises(Deleted):
        await async_honu.retrieve_object("ducks", oid)
    with pytest.raises(NotFound):
        await async_honu.delete_object("ducks", oid)


def test_destroy_object(honu_client: Client):
    live = honu_client.create_object("ducks", b"live", TEXT)
    deleted = honu_client.create_object("ducks", b"deleted", TEXT)
    honu_client.delete_object("ducks", object_id(deleted))

    for metadata in (live, deleted):
        oid = object_id(metadata)
        honu_client.destroy_object("ducks", oid)

        with pytest.raises(Deleted):
            honu_client.retrieve_object("ducks", oid)

        with pytest.raises(NotFound) as info:
            honu_client.destroy_object("ducks", oid)
        assert type(info.value) is NotFound

    with pytest.raises(NotFound):
        honu_client.destroy_object("ducks", new_ulid())


@pytest.mark.anyio
async def test_async_destroy_object(async_honu: AsyncClient):
    mallard = await async_honu.create_object("ducks", b"quack", TEXT)
    oid = object_id(mallard)
    await async_honu.destroy_object("ducks", oid)

    assert await async_honu.object_exists("ducks", oid) is ObjectState.DELETED
    with pytest.raises(NotFound):
        await async_honu.destroy_object("ducks", oid)


##########################################################################
## Count
##########################################################################


def test_count_objects(honu_client: Client):
    assert honu_client.count_objects("ducks") == 0

    created = [
        honu_client.create_object("ducks", name, TEXT)
        for name in (b"mallard", b"teal", b"wigeon", b"pintail")
    ]
    honu_client.delete_object("ducks", object_id(created[0]))
    honu_client.destroy_object("ducks", object_id(created[1]))
    assert honu_client.count_objects("ducks") == 2

    with pytest.raises(NotFound, match=NO_COLLECTION):
        honu_client.count_objects("geese")


@pytest.mark.anyio
async def test_async_count_objects(async_honu: AsyncClient):
    assert await async_honu.count_objects("ducks") == 0
    await async_honu.create_object("ducks", b"mallard", TEXT)
    assert await async_honu.count_objects("ducks") == 1

    with pytest.raises(NotFound):
        await async_honu.count_objects("geese")


##########################################################################
## List
##########################################################################

DUCKS = (b"mallard", b"teal", b"wigeon", b"pintail", b"gadwall")


def create_ducks(client: Client) -> list[str]:
    """
    Creates an object for each duck, deletes the second and destroys the fourth in
    object ID order, and returns the object IDs in that order.
    """
    ids = sorted(object_id(client.create_object("ducks", duck, TEXT)) for duck in DUCKS)
    client.delete_object("ducks", ids[1])
    client.destroy_object("ducks", ids[3])
    return ids


def ids_of(objects: list[honu.Object]) -> list[str]:
    return [object_id(obj.metadata) for obj in objects]


def test_list_objects(honu_client: Client):
    """
    The latest version of each object, in object ID order: only live objects by
    default, deleted and destroyed objects if asked, and from a start ID.
    """
    assert list(honu_client.list_objects("ducks")) == []

    ids = create_ducks(honu_client)
    cases = [
        ({}, [ids[0], ids[2], ids[4]]),
        ({"tombstones": True}, [ids[0], ids[1], ids[2], ids[4]]),
        ({"destroyed": True}, ids),
        ({"start": ids[2]}, [ids[2], ids[4]]),
        ({"start": ids[1], "destroyed": True}, ids[1:]),
    ]
    for options, expected in cases:
        assert ids_of(list(honu_client.list_objects("ducks", **options))) == expected

    # The documents and the metadata of the listed objects are decoded.
    objects = honu_client.list_objects("ducks", destroyed=True)
    listed = list(objects)
    for obj in (listed[0], listed[2], listed[4]):
        assert obj.metadata.mime == TEXT
        assert obj.data in DUCKS
    assert listed[1].metadata.is_tombstone
    assert not listed[1].metadata.is_destroyed
    assert listed[3].metadata.is_destroyed
    assert objects.status is not None
    assert objects.status.count == 5

    with pytest.raises(NotFound, match=NO_COLLECTION):
        list(honu_client.list_objects("geese"))


@pytest.mark.anyio
async def test_async_list_objects(async_honu: AsyncClient):
    assert [obj async for obj in async_honu.list_objects("ducks")] == []

    ids = sorted(
        [
            object_id(await async_honu.create_object("ducks", duck, TEXT))
            for duck in DUCKS[:3]
        ]
    )
    await async_honu.delete_object("ducks", ids[1])

    async with async_honu.list_objects("ducks", tombstones=True) as objects:
        listed = [obj async for obj in objects]
    assert ids_of(listed) == ids
    assert listed[1].metadata.is_tombstone

    with pytest.raises(NotFound, match=NO_COLLECTION):
        await anext(async_honu.list_objects("geese"))


def test_list_objects_stops_early(honu_client: Client):
    """
    Stopping a list early closes its stream, so the client can send the next
    request.
    """
    for i in range(20):
        honu_client.create_object("ducks", f"duck {i}".encode(), TEXT)

    read = 0
    for _ in honu_client.list_objects("ducks"):
        read += 1
        if read == 3:
            break
    assert read == 3
    assert honu_client.count_objects("ducks") == 20

    with honu_client.list_objects("ducks") as objects:
        next(objects)
    assert honu_client.count_objects("ducks") == 20


@pytest.mark.anyio
async def test_async_list_objects_stops_early(async_honu: AsyncClient):
    for i in range(20):
        await async_honu.create_object("ducks", f"duck {i}".encode(), TEXT)

    async with async_honu.list_objects("ducks") as objects:
        await anext(objects)
        await anext(objects)
    assert await async_honu.count_objects("ducks") == 20


def test_list_versions(honu_client: Client):
    """
    The versions of an object from the newest to the oldest, including its
    tombstone; a destroyed object has only its destroy marker.
    """
    mallard = object_id(honu_client.create_object("ducks", b"v1", TEXT))
    for doc in (b"v2", b"v3"):
        honu_client.update_object("ducks", mallard, doc, TEXT)
    honu_client.delete_object("ducks", mallard)

    versions = list(honu_client.list_versions("ducks", mallard))
    assert len(versions) == 4
    assert versions[0].metadata.is_tombstone
    assert [obj.data for obj in versions[1:]] == [b"v3", b"v2", b"v1"]
    scalars = [version(obj.metadata) for obj in versions]
    assert scalars == sorted(scalars, reverse=True)
    assert len(set(scalars)) == 4

    honu_client.destroy_object("ducks", mallard)
    versions = list(honu_client.list_versions("ducks", mallard))
    assert len(versions) == 1
    assert versions[0].metadata.is_destroyed

    with pytest.raises(NotFound):
        list(honu_client.list_versions("ducks", new_ulid()))


@pytest.mark.anyio
async def test_async_list_versions(async_honu: AsyncClient):
    mallard = object_id(await async_honu.create_object("ducks", b"v1", TEXT))
    await async_honu.update_object("ducks", mallard, b"v2", TEXT)

    versions = [obj async for obj in async_honu.list_versions("ducks", mallard)]
    assert [obj.data for obj in versions] == [b"v2", b"v1"]

    with pytest.raises(NotFound):
        await anext(async_honu.list_versions("ducks", new_ulid()))


##########################################################################
## Retrieve and restore versions
##########################################################################


def test_retrieve_version(honu_client: Client):
    """
    Retrieve a specific version of an object, including its tombstone after a
    delete, and the errors of retrieving a version that does not exist.
    """
    mallard = honu_client.create_object("ducks", b"v1", TEXT)
    oid = object_id(mallard)
    v1 = version(mallard)
    updated = honu_client.update_object("ducks", oid, b"v2", TEXT)
    v2 = version(updated)

    obj = honu_client.retrieve_version("ducks", oid, v1)
    assert obj.data == b"v1"
    assert version(obj.metadata) == v1

    meta = honu_client.retrieve_version_metadata("ducks", oid, v1)
    assert meta.object_id == oid
    assert version(meta) == v1

    obj = honu_client.retrieve_version("ducks", oid, v2)
    assert obj.data == b"v2"
    assert version(obj.metadata) == v2

    with pytest.raises(NotFound):
        honu_client.retrieve_version("ducks", oid, Scalar(99, 99))
    with pytest.raises(NotFound):
        honu_client.retrieve_version_metadata("ducks", oid, Scalar(99, 99))

    # A deleted object's versions are still retrievable, including its tombstone.
    honu_client.delete_object("ducks", oid)
    obj = honu_client.retrieve_version("ducks", oid, v1)
    assert obj.data == b"v1"

    # The tombstone version (the newest, from list_versions) is also retrievable.
    # Its is_tombstone flag is not set, since retrieve_version reads metadata from
    # headers, not lani; sc-42103 will fix this.
    versions = list(honu_client.list_versions("ducks", oid))
    tombstone_scalar = version(versions[0].metadata)
    honu_client.retrieve_version("ducks", oid, tombstone_scalar)

    with pytest.raises(NotFound):
        honu_client.retrieve_version("ducks", new_ulid(), v1)


@pytest.mark.anyio
async def test_async_retrieve_version(async_honu: AsyncClient):
    mallard = await async_honu.create_object("ducks", b"v1", TEXT)
    oid = object_id(mallard)
    v1 = version(mallard)
    await async_honu.update_object("ducks", oid, b"v2", TEXT)

    obj = await async_honu.retrieve_version("ducks", oid, v1)
    assert obj.data == b"v1"
    assert version(obj.metadata) == v1

    meta = await async_honu.retrieve_version_metadata("ducks", oid, v1)
    assert meta.object_id == oid

    with pytest.raises(NotFound):
        await async_honu.retrieve_version("ducks", oid, Scalar(99, 99))


def test_restore_version(honu_client: Client):
    """
    Restore an earlier version of an object, creating a new version with the
    document of the restored version. Restoring the latest version writes
    nothing, and restoring a version of a deleted object brings it back.
    """
    mallard = honu_client.create_object("ducks", b"v1", TEXT)
    oid = object_id(mallard)
    v1 = version(mallard)
    updated = honu_client.update_object("ducks", oid, b"v2", TEXT)
    v2 = version(updated)

    restored = honu_client.restore_version("ducks", oid, v1)
    assert version(restored) > v2
    assert restored.object_id == oid

    obj = honu_client.retrieve_object("ducks", oid)
    assert obj.data == b"v1"

    # Restoring the latest version writes nothing.
    latest = honu_client.restore_version("ducks", oid, version(restored))
    assert version(latest) == version(restored)

    # Restoring a version of a deleted object brings it back.
    honu_client.delete_object("ducks", oid)
    revived = honu_client.restore_version("ducks", oid, v2)
    assert version(revived) > version(restored)
    assert honu_client.object_exists("ducks", oid) is ObjectState.LIVE

    # Restoring a tombstone raises an error.
    versions = list(honu_client.list_versions("ducks", oid))
    with pytest.raises(APIError):
        honu_client.restore_version("ducks", oid, version(versions[1].metadata))

    with pytest.raises(NotFound):
        honu_client.restore_version("ducks", oid, Scalar(99, 99))

    with pytest.raises(NotFound):
        honu_client.restore_version("ducks", new_ulid(), v1)


@pytest.mark.anyio
async def test_async_restore_version(async_honu: AsyncClient):
    mallard = await async_honu.create_object("ducks", b"v1", TEXT)
    oid = object_id(mallard)
    v0 = version(mallard)
    await async_honu.update_object("ducks", oid, b"v2", TEXT)

    restored = await async_honu.restore_version("ducks", oid, v0)
    assert version(restored) > v0
    assert restored.object_id == oid

    obj = await async_honu.retrieve_object("ducks", oid)
    assert obj.data == b"v1"

    with pytest.raises(NotFound):
        await async_honu.restore_version("ducks", oid, Scalar(99, 99))


##########################################################################
## Conditional retrieves
##########################################################################


def test_retrieve_object_if_none_match(honu_client: Client):
    first = honu_client.create_object("ducks", b"v1", TEXT)
    oid = object_id(first)
    v1 = version(first)
    second = honu_client.update_object("ducks", oid, b"v2", TEXT)
    v2 = version(second)

    for method in ("retrieve_object", "retrieve_metadata"):
        with pytest.raises(NotModified):
            getattr(honu_client, method)("ducks", oid, if_none_match=v2)

    obj = honu_client.retrieve_object("ducks", oid, if_none_match=v1)
    assert obj.data == b"v2"
    meta = honu_client.retrieve_metadata("ducks", oid, if_none_match=v1)
    assert version(meta) == v2

    for scalar in (v1, v2):
        with pytest.raises(NotModified):
            honu_client.retrieve_version("ducks", oid, scalar, if_none_match=scalar)
        with pytest.raises(NotModified):
            honu_client.retrieve_version_metadata(
                "ducks", oid, scalar, if_none_match=scalar
            )

    with pytest.raises(NotFound):
        honu_client.retrieve_version("ducks", oid, Scalar(99, 99), if_none_match="*")
    with pytest.raises(NotFound):
        honu_client.retrieve_version_metadata(
            "ducks", oid, Scalar(99, 99), if_none_match="*"
        )

    honu_client.delete_object("ducks", oid)
    for method in ("retrieve_object", "retrieve_metadata"):
        with pytest.raises(Deleted):
            getattr(honu_client, method)("ducks", oid, if_none_match="*")


@pytest.mark.anyio
async def test_async_retrieve_object_if_none_match(async_honu: AsyncClient):
    first = await async_honu.create_object("ducks", b"v1", TEXT)
    oid = object_id(first)
    v1 = version(first)
    second = await async_honu.update_object("ducks", oid, b"v2", TEXT)
    v2 = version(second)

    for method in ("retrieve_object", "retrieve_metadata"):
        with pytest.raises(NotModified):
            await getattr(async_honu, method)("ducks", oid, if_none_match=v2)

    obj = await async_honu.retrieve_object("ducks", oid, if_none_match=v1)
    assert obj.data == b"v2"
    meta = await async_honu.retrieve_metadata("ducks", oid, if_none_match=v1)
    assert version(meta) == v2

    for scalar in (v1, v2):
        with pytest.raises(NotModified):
            await async_honu.retrieve_version(
                "ducks", oid, scalar, if_none_match=scalar
            )
        with pytest.raises(NotModified):
            await async_honu.retrieve_version_metadata(
                "ducks", oid, scalar, if_none_match=scalar
            )

    with pytest.raises(NotFound):
        await async_honu.retrieve_version(
            "ducks", oid, Scalar(99, 99), if_none_match="*"
        )
    with pytest.raises(NotFound):
        await async_honu.retrieve_version_metadata(
            "ducks", oid, Scalar(99, 99), if_none_match="*"
        )

    await async_honu.delete_object("ducks", oid)
    for method in ("retrieve_object", "retrieve_metadata"):
        with pytest.raises(Deleted):
            await getattr(async_honu, method)("ducks", oid, if_none_match="*")


##########################################################################
## Msgpack Documents
##########################################################################


@dataclass
class Duck:
    name: str
    banded: datetime


MALLARD = Duck("mallard", datetime(2026, 4, 12, 7, 30, tzinfo=UTC))


def test_msgpack_document(honu_client: Client):
    created = honu_client.create_object("ducks", *honu.encode_msgpack(MALLARD))
    assert created.mime == "application/msgpack"

    retrieved = honu_client.retrieve_object("ducks", object_id(created))
    assert honu.decode_msgpack(retrieved) == asdict(MALLARD)

    listed = list(honu_client.list_objects("ducks"))
    assert [honu.decode_msgpack(obj) for obj in listed] == [asdict(MALLARD)]


@pytest.mark.anyio
async def test_async_msgpack_document(async_honu: AsyncClient):
    created = await async_honu.create_object("ducks", *honu.encode_msgpack(MALLARD))
    assert created.mime == "application/msgpack"

    retrieved = await async_honu.retrieve_object("ducks", object_id(created))
    assert honu.decode_msgpack(retrieved) == asdict(MALLARD)

    listed = [obj async for obj in async_honu.list_objects("ducks")]
    assert [honu.decode_msgpack(obj) for obj in listed] == [asdict(MALLARD)]
