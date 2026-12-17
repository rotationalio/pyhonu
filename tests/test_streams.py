"""
Tests for the object stream and collection list readers. The golden bodies in
tests/lani/test_golden.py check the encodings; these tests check the errors.
"""

import pytest

from honu.api import StreamStatus
from honu.objects import Object
from honu.streams import (
    ObjectStreamReader,
    CollectionListReader,
    encode_object_stream,
    encode_collection_list,
)
from honu.metadata import Metadata, Collection
from honu.lani.exceptions import (
    LaniTruncated,
    LaniUnknownCode,
    LaniTrailingData,
)

OBJECTS = [Object(Metadata(mime="text/plain"), b"quack"), Object(Metadata(), b"")]
STATUS = StreamStatus(code=200, message="", count=2)
STREAM = encode_object_stream(OBJECTS, STATUS)
STATUS_ONLY = encode_object_stream([], STATUS)


def read(reader: ObjectStreamReader, data: bytes) -> list[Object]:
    reader.feed(data)
    return list(reader)


def test_object_stream():
    reader = ObjectStreamReader()
    assert reader.status is None
    assert read(reader, STREAM) == OBJECTS
    assert reader.status == STATUS
    assert reader.close() == STATUS

    # Feeding nothing after the status frame is not an error.
    reader.feed(b"")
    assert list(reader) == []


def test_object_stream_status_only():
    reader = ObjectStreamReader()
    assert read(reader, STATUS_ONLY) == []
    assert reader.close() == STATUS


@pytest.mark.parametrize(
    ("data", "match"),
    [
        pytest.param(b"", "before its status frame", id="empty"),
        pytest.param(
            STREAM[: len(STREAM) - len(STATUS_ONLY)],
            "before its status frame",
            id="no-status",
        ),
        pytest.param(STREAM[:-1], "incomplete frame", id="inside-status"),
        pytest.param(STREAM[:3], "incomplete frame", id="inside-object"),
    ],
)
def test_object_stream_truncated(data: bytes, match: str):
    reader = ObjectStreamReader()
    read(reader, data)
    with pytest.raises(LaniTruncated, match=match):
        reader.close()


def test_object_stream_trailing_data():
    """
    Bytes after the status frame are an error, in the same chunk or a later one.
    """
    reader = ObjectStreamReader()
    with pytest.raises(LaniTrailingData, match="1 bytes follow the status frame"):
        read(reader, STREAM + b"\x01")

    reader = ObjectStreamReader()
    read(reader, STREAM)
    with pytest.raises(LaniTrailingData, match="data follows the status frame"):
        reader.feed(b"\x01")


@pytest.mark.parametrize(
    "kind", [pytest.param(0, id="zero"), pytest.param(3, id="three")]
)
def test_object_stream_unknown_kind(kind: int):
    reader = ObjectStreamReader()
    with pytest.raises(LaniUnknownCode, match=f"{kind:02x} is not the kind"):
        read(reader, bytes([kind, 0]))


def test_collection_list():
    collections = [Collection(name="people"), Collection(name="places")]
    reader = CollectionListReader()
    data = encode_collection_list(collections)

    # Fed a byte at a time, each collection is read as soon as its frame is whole.
    read_collections: list[Collection] = []
    for index in range(len(data)):
        reader.feed(data[index : index + 1])
        read_collections.extend(reader)
    assert read_collections == collections
    reader.close()


def test_collection_list_empty():
    reader = CollectionListReader()
    reader.feed(b"")
    assert list(reader) == []
    reader.close()


def test_collection_list_truncated():
    reader = CollectionListReader()
    reader.feed(encode_collection_list([Collection(name="people")])[:-1])
    assert list(reader) == []
    with pytest.raises(LaniTruncated, match="incomplete frame"):
        reader.close()
