"""
Test that the encoder and decoder match the golden vectors byte for byte, in both
directions: the primitives, and the types, whose expected values are the JSON of the
REST API, parsed with each model's from_json.

The golden vectors (https://honudb.dev/lani/golden.zip) are downloaded once per test
session into the pytest cache. If the download fails, the tests use the copy cached
by an earlier session, and fail if there is none. To test against a local zip
instead, set HONU_LANI_GOLDEN to its path.
"""

import io
import os
import json
import base64
import zipfile
import warnings

from uuid import UUID
from typing import Any
from pathlib import Path
from dataclasses import dataclass
from collections.abc import Mapping, Callable, Sequence

import httpx
import pytest

from honu.api import Reply, CountReply, StatusReply, StreamStatus, RestoreRequest
from honu.lani import Decoder, Encoder, Timestamp, marshal, unmarshal
from honu.objects import Object
from honu.streams import (
    ObjectStreamReader,
    CollectionListReader,
    encode_object_stream,
    encode_collection_list,
)
from honu.metadata import (
    Field,
    Index,
    Scalar,
    Version,
    Database,
    Metadata,
    Publisher,
    Collection,
    Encryption,
    Compression,
    AccessControl,
    SchemaVersion,
)
from honu.exceptions import ErrorDetail

GOLDEN_URL = "https://honudb.dev/lani/golden.zip"
GOLDEN_ENV = "HONU_LANI_GOLDEN"

# The format of the manifest that these tests read.
GOLDEN_FORMAT = 1


@dataclass(frozen=True)
class Vector:
    """
    One golden vector: the encoding of a value of a type, with the value as JSON.
    The decoded value is the value that decoding returns, if it is not the value.
    """

    name: str
    type: str
    file: str
    description: str
    value: Any
    decoded: Any
    data: bytes


@pytest.fixture(scope="session")
def golden(pytestconfig: pytest.Config) -> list[Vector]:
    """
    Returns the golden vectors, from HONU_LANI_GOLDEN, a download, or the cache.
    """
    if path := os.environ.get(GOLDEN_ENV):
        return read_golden(Path(path).read_bytes())

    cached = pytestconfig.cache.mkdir("lani-golden") / "golden.zip"
    try:
        reply = httpx.get(GOLDEN_URL, follow_redirects=True, timeout=30)
        reply.raise_for_status()
    except httpx.HTTPError as err:
        if not cached.exists():
            pytest.fail(f"could not download {GOLDEN_URL} and none is cached: {err}")
        warnings.warn(
            f"could not download {GOLDEN_URL}, so the cached copy is used: {err}",
            stacklevel=1,
        )
        return read_golden(cached.read_bytes())

    vectors = read_golden(reply.content)
    cached.write_bytes(reply.content)
    return vectors


def read_golden(data: bytes) -> list[Vector]:
    """
    Returns the vectors of a golden zip, read in memory, after checking that its
    manifest has the format these tests read.
    """
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        if manifest.get("format") != GOLDEN_FORMAT:
            pytest.fail(
                f"the golden manifest has format {manifest.get('format')!r}, but "
                f"these tests read format {GOLDEN_FORMAT}"
            )

        return [
            Vector(
                name=vector["name"],
                type=vector["type"],
                file=vector["file"],
                description=vector["description"],
                value=vector["value"],
                decoded=vector.get("decoded", vector["value"]),
                data=archive.read(vector["file"]),
            )
            for vector in manifest["vectors"]
        ]


def parse_time(value: str | None) -> Timestamp | None:
    """
    Returns a golden time, in RFC 3339 or null for the zero time.
    """
    return Timestamp.parse(value) if value is not None else None


def parse_scalar(value: str | None) -> Scalar | None:
    return Scalar.parse(value) if value is not None else None


@dataclass(frozen=True)
class Primitive:
    """
    How to test the vectors of a primitive type: parse converts the JSON of a
    vector's value and its decoded value, and encode and decode are the methods of
    the type. Python has no nil slices, so empty stands in for a decoded nil.
    """

    parse: Callable[[Any], Any]
    encode: Callable[[Encoder, Any], None]
    decode: Callable[[Decoder], Any]
    empty: Any = None


PRIMITIVES: dict[str, Primitive] = {
    "bytes": Primitive(
        lambda v: bytes.fromhex(v) if v is not None else None,
        Encoder.encode_bytes,
        Decoder.decode_bytes,
        empty=b"",
    ),
    "string": Primitive(str, Encoder.encode_string, Decoder.decode_string),
    "string_slice": Primitive(
        lambda v: tuple(v) if v is not None else None,
        Encoder.encode_string_slice,
        Decoder.decode_string_slice,
        empty=(),
    ),
    "bool": Primitive(bool, Encoder.encode_bool, Decoder.decode_bool),
    "uint8": Primitive(int, Encoder.encode_uint8, Decoder.decode_uint8),
    "uint32": Primitive(int, Encoder.encode_uint32, Decoder.decode_uint32),
    "uint64": Primitive(int, Encoder.encode_uint64, Decoder.decode_uint64),
    "int64": Primitive(int, Encoder.encode_int64, Decoder.decode_int64),
    "ulid": Primitive(str, Encoder.encode_ulid, Decoder.decode_ulid),
    "uuid": Primitive(UUID, Encoder.encode_uuid, Decoder.decode_uuid),
    "time": Primitive(parse_time, Encoder.encode_time, Decoder.decode_time),
    "nested:Scalar": Primitive(
        parse_scalar,
        Encoder.encode_struct,
        lambda decoder: decoder.decode_struct(Scalar),
    ),
}


def primitives(golden: list[Vector]) -> list[Vector]:
    return [vector for vector in golden if vector.file.startswith("primitives/")]


def test_golden_primitive_types(golden: list[Vector]):
    """
    Every primitive vector has a type that these tests know, so that a new type in
    the golden vectors is not skipped without notice.
    """
    vectors = primitives(golden)
    assert vectors
    assert {vector.type for vector in vectors} <= PRIMITIVES.keys()


def test_golden_primitives(golden: list[Vector], subtests: pytest.Subtests):
    for vector in primitives(golden):
        with subtests.test(vector.name, description=vector.description):
            primitive = PRIMITIVES[vector.type]

            encoder = Encoder()
            primitive.encode(encoder, primitive.parse(vector.value))
            assert encoder.getvalue().hex() == vector.data.hex()

            expected = primitive.parse(vector.decoded)
            if expected is None and primitive.empty is not None:
                expected = primitive.empty

            decoder = Decoder(vector.data)
            decoded = primitive.decode(decoder)
            assert decoded == expected
            assert decoder.remaining == 0

            # A time is written in the vectors as Go's RFC3339Nano writes it.
            if isinstance(decoded, Timestamp):
                assert str(decoded) == vector.decoded


# How to parse the JSON of each type's vectors into the model it is encoded from.
TYPES: dict[str, Callable[[Any], Any]] = {
    "Scalar": Scalar.parse,
    "Version": Version.from_json,
    "SchemaVersion": SchemaVersion.from_json,
    "AccessControl": AccessControl.from_json,
    "Publisher": Publisher.from_json,
    "Encryption": Encryption.from_json,
    "Compression": Compression.from_json,
    "Field": Field.from_json,
    "Index": Index.from_json,
    "Metadata": Metadata.from_json,
    "Collection": Collection.from_json,
    "Database": Database.from_json,
    "Reply": Reply.from_json,
    "DetailError": lambda value: ErrorDetail(**value),
    "StatusReply": StatusReply.from_json,
    "CountReply": CountReply.from_json,
    "RestoreRequest": RestoreRequest.from_json,
    "StreamStatus": StreamStatus.from_json,
}


# The types in the golden vectors that pyhonu does not have yet: sc-42105 adds them with
# authentication. Their vectors are not checked until then.
AUTHENTICATION_TYPES = frozenset(("AuthenticateRequest", "AuthenticateReply"))


def types(golden: list[Vector]) -> list[Vector]:
    return [vector for vector in golden if vector.file.startswith("types/")]


@pytest.mark.xfail(reason="to be fixed in sc-42105 (authentication)", strict=True)
def test_golden_authentication_types():
    """
    The authentication types are known to these tests. Once sc-42105 adds them, this
    test passes, which fails the run: remove it and AUTHENTICATION_TYPES.
    """
    assert TYPES.keys() >= AUTHENTICATION_TYPES


def test_golden_types(golden: list[Vector], subtests: pytest.Subtests):
    """
    Each type vector is the frame of the model parsed from its JSON, and decodes to
    the same model.
    """
    vectors = [v for v in types(golden) if v.type not in AUTHENTICATION_TYPES]
    assert vectors
    assert {vector.type for vector in vectors} <= TYPES.keys()
    for vector in vectors:
        with subtests.test(vector.name, description=vector.description):
            parse = TYPES[vector.type]
            value = parse(vector.value)
            assert marshal(value).hex() == vector.data.hex()
            assert unmarshal(vector.data, type(value)) == parse(vector.decoded)


def parse_object(value: Mapping[str, Any]) -> Object:
    """
    Returns the object of a golden body: its metadata, and its data in base64, which
    is null or empty for no data.
    """
    return Object(
        metadata=Metadata.from_json(value["metadata"]),
        data=base64.b64decode(value["data"] or ""),
    )


def parse_object_stream(
    value: Sequence[Mapping[str, Any]],
) -> tuple[list[Object], StreamStatus]:
    """
    Returns the objects and the status of a golden object stream, a list of
    {"object": ...} items that ends with one {"status": ...} item.
    """
    *objects, status = value
    return (
        [parse_object(item["object"]) for item in objects],
        StreamStatus.from_json(status["status"]),
    )


def read_object_stream(data: bytes, chunk: int) -> tuple[list[Object], StreamStatus]:
    """
    Returns the objects and the status of an object stream, fed to the reader in
    chunks of the given size.
    """
    reader = ObjectStreamReader()
    objects: list[Object] = []
    for start in range(0, len(data), chunk):
        reader.feed(data[start : start + chunk])
        objects.extend(reader)
    return objects, reader.close()


def bodies(golden: list[Vector]) -> list[Vector]:
    return [vector for vector in golden if vector.file.startswith("bodies/")]


def test_golden_files(golden: list[Vector]):
    """
    Every golden vector is a primitive, a type, or a body, so none is skipped.
    """
    assert len(primitives(golden)) + len(types(golden)) + len(bodies(golden)) == len(
        golden
    )


def test_golden_bodies(golden: list[Vector], subtests: pytest.Subtests):
    """
    Each body vector is the encoding of the objects or collections parsed from its
    JSON, and decodes to the same values, whether it arrives whole or a byte at a
    time.
    """
    vectors = bodies(golden)
    assert vectors
    assert {vector.type for vector in vectors} <= {
        "Object",
        "ObjectStream",
        "CollectionList",
    }
    for vector in vectors:
        with subtests.test(vector.name, description=vector.description):
            match vector.type:
                case "Object":
                    value = parse_object(vector.value)
                    assert marshal(value).hex() == vector.data.hex()
                    decoded = unmarshal(vector.data, Object)
                    assert decoded == parse_object(vector.decoded)

                case "ObjectStream":
                    objects, status = parse_object_stream(vector.value)
                    data = encode_object_stream(objects, status)
                    assert data.hex() == vector.data.hex()
                    expected = parse_object_stream(vector.decoded)
                    for chunk in (len(vector.data) or 1, 1):
                        assert read_object_stream(vector.data, chunk) == expected

                case _:
                    collections = [Collection.from_json(item) for item in vector.value]
                    data = encode_collection_list(collections)
                    assert data.hex() == vector.data.hex()
                    expected = [Collection.from_json(c) for c in vector.decoded]
                    reader = CollectionListReader()
                    reader.feed(vector.data)
                    assert list(reader) == expected
                    reader.close()
