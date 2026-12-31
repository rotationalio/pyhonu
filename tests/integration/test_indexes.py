"""
Test the index and index query methods against each test replica, with both clients.
They mirror the index and query tests of the Go client (pkg/client/indexes_test.go and
queries_test.go), and add the writes that an index rejects.
"""

import json

from typing import Any
from datetime import UTC, datetime
from contextlib import AbstractContextManager
from dataclasses import dataclass
from collections.abc import Iterator, AsyncIterator

import pytest

from honu.ulid import new_ulid
from honu.client import Client, AsyncClient
from honu.objects import Object
from honu.metadata import Field, Index, FieldType, IndexType, Collection
from honu.exceptions import APIError, NotFound, AlreadyExists

pytestmark = pytest.mark.integration

NO_INDEX = "collection does not have an index with the specified name"
NO_COLLECTION = "collection with specified ID or name does not exist"


def string_index(name: str, index_type: IndexType) -> Index:
    """
    Returns the definition of an index on the STRING field with the same name.
    """
    return Index(name, index_type, Field(name, FieldType.STRING))


BAND = string_index("band", IndexType.UNIQUE)
SPECIES = string_index("species", IndexType.INDEX)

TURTLE_INDEXES = (
    string_index("tag", IndexType.UNIQUE),
    Index("length", IndexType.INDEX, Field("length", FieldType.INT)),
    Index("seen", IndexType.INDEX, Field("seen", FieldType.TIME)),
)

# The documents of the turtles, in object ID order. The last one is deleted.
TURTLES = (
    {"tag": "leatherback", "length": 180, "seen": "2026-12-16T00:00:00Z"},
    {"tag": "loggerhead", "length": 95, "seen": "2026-12-14T00:00:00Z"},
    {"tag": "green", "length": 95, "seen": "2026-12-15T00:00:00Z"},
    {"tag": "olive", "length": 70},
)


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


@pytest.fixture
def ducks(honu: Client) -> Client:
    """
    The client of a replica with an empty ducks collection.
    """
    honu.create_collection("ducks")
    return honu


def add_duck(client: Client, **doc: str) -> str:
    meta = client.create_object("ducks", json.dumps(doc).encode())
    assert meta.object_id is not None
    return meta.object_id


def requires[E: APIError](
    error: type[E], status_code: int, message: str
) -> AbstractContextManager[pytest.ExceptionInfo[E]]:
    """
    Expects the error of a reply with the status code and a message that has the text.
    """
    return pytest.raises(error, match=rf"\[{status_code}\].*{message}")


def fields(error: APIError) -> list[str]:
    return [detail.field for detail in error.details]


##########################################################################
## Management
##########################################################################


def test_create_index(ducks: Client):
    add_duck(ducks, band="a1", species="teal")
    add_duck(ducks, band="a2", species="teal")

    band = ducks.create_index("ducks", BAND)
    assert band.id is not None
    assert band.name == "band"
    assert band.field == BAND.field

    # Both ducks have the same species, so a unique index cannot hold them.
    with requires(AlreadyExists, 409, 'index "species"'):
        ducks.create_index("ducks", string_index("species", IndexType.UNIQUE))
    with requires(NotFound, 404, NO_INDEX):
        ducks.retrieve_index("ducks", "species")

    with pytest.raises(APIError) as info:
        ducks.create_index("ducks", Index("species", IndexType.INDEX, id=new_ulid()))
    assert info.value.status_code == 400

    with pytest.raises(APIError) as info:
        ducks.create_index("ducks", Index("by species", IndexType.BLOOM))
    assert info.value.status_code == 400
    assert fields(info.value) == ["name", "type", "field"]

    # A taken name is a 400 until the replica replies 409 (SC-42529).
    with requires(APIError, 400, "index names must be unique"):
        ducks.create_index("ducks", string_index("BAND", IndexType.INDEX))

    with requires(NotFound, 404, NO_COLLECTION):
        ducks.create_index("geese", BAND)


def test_list_indexes(ducks: Client):
    assert ducks.list_indexes("ducks") == []

    band = ducks.create_index("ducks", BAND)
    species = ducks.create_index("ducks", SPECIES)
    assert ducks.list_indexes("ducks") == [band, species]

    with requires(NotFound, 404, NO_COLLECTION):
        ducks.list_indexes("geese")


def test_retrieve_index(ducks: Client):
    collection_id = ducks.retrieve_collection("ducks").id
    assert collection_id is not None

    band = ducks.create_index("ducks", BAND)
    assert band.id is not None
    cafe = ducks.create_index("ducks", string_index("café", IndexType.INDEX))

    for identifier in ("band", "BAND", band.id):
        assert ducks.retrieve_index(collection_id, identifier) == band
    assert ducks.retrieve_index("ducks", "café") == cafe

    with requires(NotFound, 404, NO_INDEX):
        ducks.retrieve_index("ducks", "species")


def test_update_index(ducks: Client):
    band = ducks.create_index("ducks", BAND)

    # An update that changes nothing is accepted, by name or by ID.
    for index in (Index("band"), Index("", id=band.id), band):
        assert ducks.update_index("ducks", index) == band

    with pytest.raises(APIError) as info:
        ducks.update_index("ducks", Index("ring", IndexType.INDEX, id=band.id))
    assert info.value.status_code == 400
    assert fields(info.value) == ["name", "type"]

    with requires(NotFound, 404, NO_INDEX):
        ducks.update_index("ducks", Index("species"))


def test_delete_index(ducks: Client):
    ducks.create_index("ducks", BAND)
    species = ducks.create_index("ducks", SPECIES)
    assert species.id is not None

    ducks.delete_index("ducks", "band")
    with requires(NotFound, 404, NO_INDEX):
        ducks.retrieve_index("ducks", "band")
    with requires(NotFound, 404, NO_INDEX):
        ducks.delete_index("ducks", "band")

    ducks.delete_index("ducks", species.id)
    assert ducks.list_indexes("ducks") == []


def test_reindex(ducks: Client):
    add_duck(ducks, band="a1")
    band = ducks.create_index("ducks", BAND)
    assert band.id is not None

    ducks.reindex("ducks", "band")
    ducks.reindex("ducks", band.id)
    ducks.reindex("ducks")

    with requires(NotFound, 404, NO_INDEX):
        ducks.reindex("ducks", "species")
    with requires(NotFound, 404, NO_COLLECTION):
        ducks.reindex("geese")


def test_rejected_writes(ducks: Client):
    ducks.create_index("ducks", BAND)
    add_duck(ducks, band="a1")

    with pytest.raises(AlreadyExists):
        add_duck(ducks, band="a1")

    # Only JSON and msgpack documents can be indexed.
    with pytest.raises(APIError) as info:
        ducks.create_object("ducks", b"a2", "text/plain")
    assert info.value.status_code == 415

    # The indexed value must have the type of the field.
    with pytest.raises(APIError) as info:
        ducks.create_object("ducks", b'{"band": 5}')
    assert info.value.status_code == 422

    assert ducks.count_objects("ducks") == 1


@pytest.mark.anyio
async def test_async_manage_indexes(async_honu: AsyncClient):
    await async_honu.create_collection("ducks")
    band = await async_honu.create_index("ducks", BAND)
    assert band.id is not None

    assert await async_honu.list_indexes("ducks") == [band]
    assert await async_honu.retrieve_index("ducks", band.id) == band
    assert await async_honu.update_index("ducks", band) == band

    await async_honu.reindex("ducks", "band")
    await async_honu.reindex("ducks")
    await async_honu.delete_index("ducks", "band")

    with requires(NotFound, 404, NO_INDEX):
        await async_honu.retrieve_index("ducks", "band")


##########################################################################
## Queries
##########################################################################


@dataclass(frozen=True)
class Turtles:
    """
    The client of a replica with the turtles collection, and the IDs of its objects.
    """

    client: Client
    leatherback: str
    loggerhead: str
    green: str
    olive: str


def turtle_ids() -> list[str]:
    return sorted(new_ulid() for _ in TURTLES)


@pytest.fixture
def turtles(honu: Client) -> Turtles:
    """
    A turtles collection with a UNIQUE tag index and INT length and TIME seen
    indexes, and the four turtles, of which the last is deleted.
    """
    honu.create_collection(Collection("turtles", indexes=TURTLE_INDEXES))
    ids = turtle_ids()
    for object_id, doc in zip(ids, TURTLES, strict=True):
        data = json.dumps(doc).encode()
        honu.create_object("turtles", data, object_id=object_id)
    honu.delete_object("turtles", ids[3])
    return Turtles(honu, *ids)


def object_ids(objects: list[Object]) -> list[str | None]:
    return [obj.metadata.object_id for obj in objects]


@pytest.mark.parametrize(
    "index,query,expected",
    [
        pytest.param("tag", {"value": "green"}, ["green"], id="exact"),
        pytest.param("tag", {"value": "olive"}, [], id="exact-deleted"),
        pytest.param(
            "length", {"value": 95}, ["loggerhead", "green"], id="exact-shared"
        ),
        pytest.param(
            "tag", {"prefix": "l"}, ["leatherback", "loggerhead"], id="prefix"
        ),
        # The end of a range is not part of it.
        pytest.param(
            "length",
            {"start": 95, "end": 180},
            ["loggerhead", "green"],
            id="range",
        ),
        pytest.param("length", {"end": 100}, ["loggerhead", "green"], id="open-start"),
        pytest.param("length", {"start": 100}, ["leatherback"], id="open-end"),
        pytest.param(
            "seen",
            {
                "start": datetime(2026, 12, 14, 12, tzinfo=UTC),
                "end": datetime(2026, 12, 16, tzinfo=UTC),
            },
            ["green"],
            id="time-range",
        ),
        pytest.param(
            "seen", {}, ["loggerhead", "green", "leatherback"], id="whole-index"
        ),
    ],
)
def test_query_index(
    turtles: Turtles,
    index: str,
    query: dict[str, Any],
    expected: list[str],
):
    objects = list(turtles.client.query_index("turtles", index, **query))

    assert object_ids(objects) == [getattr(turtles, name) for name in expected]
    assert all(obj.data for obj in objects)


def test_query_index_by_id(turtles: Turtles):
    tag = turtles.client.retrieve_index("turtles", "tag")
    assert tag.id is not None

    objects = turtles.client.query_index("turtles", tag.id, value="leatherback")
    assert object_ids(list(objects)) == [turtles.leatherback]


def test_query_index_without_data(turtles: Turtles):
    query = turtles.client.query_index("turtles", "length", value=95, data=False)
    objects = list(query)

    assert object_ids(objects) == [turtles.loggerhead, turtles.green]
    for obj in objects:
        assert obj.data == b""
        assert obj.metadata.mime == "application/json"


def test_query_index_stop_early(turtles: Turtles):
    with turtles.client.query_index("turtles", "seen") as objects:
        assert next(objects).metadata.object_id == turtles.loggerhead

    assert len(list(turtles.client.query_index("turtles", "seen"))) == 3


@pytest.mark.parametrize(
    "collection,index,query,error,status_code,message",
    [
        pytest.param(
            "turtles",
            "length",
            {"value": "long"},
            APIError,
            400,
            'index "length"',
            id="wrong-type",
        ),
        pytest.param("turtles", "species", {}, NotFound, 404, NO_INDEX, id="no-index"),
        pytest.param(
            "tortoises", "tag", {}, NotFound, 404, NO_COLLECTION, id="no-collection"
        ),
    ],
)
def test_query_index_errors(
    turtles: Turtles,
    collection: str,
    index: str,
    query: dict[str, Any],
    error: type[APIError],
    status_code: int,
    message: str,
):
    with requires(error, status_code, message):
        list(turtles.client.query_index(collection, index, **query))


def test_query_index_two_matches(turtles: Turtles):
    with pytest.raises(APIError) as info:
        list(turtles.client.query_index("turtles", "tag", value="green", prefix="g"))
    assert info.value.status_code == 400
    assert fields(info.value) == ["value or prefix"]


def test_lookup_unique(turtles: Turtles):
    obj = turtles.client.lookup_unique("turtles", "tag", "loggerhead")
    assert obj.metadata.object_id == turtles.loggerhead
    assert json.loads(obj.data) == TURTLES[1]

    for tag in ("kemp", "olive"):
        with pytest.raises(NotFound, match="no object has the value"):
            turtles.client.lookup_unique("turtles", "tag", tag)

    with requires(NotFound, 404, NO_INDEX):
        turtles.client.lookup_unique("turtles", "species", "green")


@pytest.mark.anyio
async def test_async_queries(async_honu: AsyncClient):
    collection = Collection("turtles", indexes=TURTLE_INDEXES)
    await async_honu.create_collection(collection)
    ids = turtle_ids()
    for object_id, doc in zip(ids, TURTLES, strict=True):
        data = json.dumps(doc).encode()
        await async_honu.create_object("turtles", data, object_id=object_id)
    await async_honu.delete_object("turtles", ids[3])

    query = async_honu.query_index("turtles", "length", start=90, end=180)
    assert object_ids([obj async for obj in query]) == ids[1:3]

    async with async_honu.query_index("turtles", "seen") as objects:
        assert (await anext(objects)).metadata.object_id == ids[1]

    obj = await async_honu.lookup_unique("turtles", "tag", "green")
    assert obj.metadata.object_id == ids[2]
    with pytest.raises(NotFound, match="no object has the value"):
        await async_honu.lookup_unique("turtles", "tag", "olive")
