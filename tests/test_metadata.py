"""
Test the metadata types: decoding the JSON that a replica sends (tests/testdata/
collections holds replies of a v0.7.0 replica; tests/testdata/databases and
tests/testdata/objects hold replies of a v0.8.0 replica and the fixtures of the Go
tests), encoding them for requests, and rejecting replies that are not valid.
"""

import json

from typing import Any
from pathlib import Path

import httpx
import pytest

from honu.lani import Decoder, Encoder, Timestamp, marshal, unmarshal
from honu.metadata import (
    Field,
    Index,
    Scalar,
    Version,
    Database,
    LaniEnum,
    Metadata,
    FieldType,
    IndexType,
    Publisher,
    Collection,
    Encryption,
    Compression,
    AccessControl,
    SchemaVersion,
    EncryptionAlgorithm,
    CompressionAlgorithm,
    decode_list,
    decode_regions,
)
from honu.exceptions import InvalidReply
from honu.lani.exceptions import (
    LaniTruncated,
    LaniUnknownCode,
    LaniInvalidIPAddress,
)

TESTDATA = Path(__file__).parent / "testdata"
COLLECTIONS = TESTDATA / "collections"
DATABASES = TESTDATA / "databases"
OBJECTS = TESTDATA / "objects"

# The IDs of the objects that a v0.8.0 replica created in tests/testdata/objects.
OBJECT_ID = "01KCDH9B8XQ0A1N7V5JZQ2R3T0"
COLLECTION_ID = "5M22SJZQ5TS0P53BPPCJAJ2ER6"


def load(name: str, folder: Path = COLLECTIONS) -> Any:  # noqa: ANN401 (any JSON)
    return json.loads((folder / name).read_text())


##########################################################################
## Decoding replies
##########################################################################


def test_collection_full():
    collection = Collection.from_json(load("full.json"))
    assert collection == Collection(
        name="ducks",
        id="5M22SJZQ5TS0P53BPPCJAJ2ER6",
        version=Version(
            scalar=Scalar(1, 2),
            region="localhost",
            parent=Scalar(1, 1),
            created=Timestamp.parse("2026-12-14T02:49:12.864979583Z"),
        ),
        owner="01KCDH9B8XQ0A1N7V5JZQ2R3S4",
        group="01KCDH9B8XQ0A1N7V5JZQ2R3S5",
        permissions=4,
        acl=(AccessControl(client_id="01KCDH9B8XQ0A1N7V5JZQ2R3S6", permissions=7),),
        write_regions=("localhost",),
        publisher=Publisher(
            publisher_id="01KCDH9B8XQ0A1N7V5JZQ2R3S7",
            client_id="01KCDH9B8XQ0A1N7V5JZQ2R3S6",
            ipaddr="192.0.2.10",
            user_agent="pyhonu/0.1.0",
        ),
        schema=SchemaVersion(name="duck", major=1, minor=2, patch=3),
        encryption=Encryption(
            encryption_algorithm=EncryptionAlgorithm.AES256_GCM,
            public_key_id="key-1",
            encryption_key=b"secret",
            hmac_secret=b"hmac",
            signature=b"sig",
            sealing_algorithm=EncryptionAlgorithm.RSA_OAEP_SHA512,
            signature_algorithm=EncryptionAlgorithm.HMAC_SHA256,
        ),
        compression=Compression(algorithm=CompressionAlgorithm.GZIP, level=5),
        flags=1,
        indexes=(
            Index(
                name="email",
                type=IndexType.UNIQUE,
                field=Field(name="email", type=FieldType.STRING),
                id="6ZHPJ8Z77H43XQT8XBY85KCH4X",
            ),
            Index(
                name="breed",
                type=IndexType.INDEX,
                field=Field(name="breed", type=FieldType.STRING),
                id="6HQQ0840E0DKF4WF6PDEB5G3ZF",
            ),
        ),
        created=Timestamp.parse("2026-12-14T02:49:12.862587083Z"),
        modified=Timestamp.parse("2026-12-14T02:49:12.864979583Z"),
    )


def test_collection_minimal():
    """
    A new collection has the zero ULID as its owner and group, which are None.
    """
    collection = Collection.from_json(load("minimal.json"))
    assert collection.name == "geese"
    assert collection.id is not None
    assert collection.version is not None
    assert collection.version.scalar == Scalar(1, 1)
    assert collection.version.parent is None
    assert collection.owner is None
    assert collection.group is None
    assert collection.permissions == 0
    assert collection.acl == ()
    assert collection.compression is None
    assert collection.indexes == ()
    assert str(collection) == "geese"


def test_encryption():
    """
    Encryption keys are base64 in JSON, and algorithms are read in any case, as Go
    reads them.
    """
    encryption = Encryption.from_json(
        {
            "public_key_id": "key-1",
            "encryption_key": "c2VjcmV0",
            "hmac_secret": "aG1hYw==",
            "signature": "c2ln",
            "sealing_algorithm": "RSA_OAEP_SHA512",
            "encryption_algorithm": "aes256_gcm",
            "signature_algorithm": "HMAC_SHA256",
        }
    )
    assert encryption == Encryption(
        encryption_algorithm=EncryptionAlgorithm.AES256_GCM,
        public_key_id="key-1",
        encryption_key=b"secret",
        hmac_secret=b"hmac",
        signature=b"sig",
        sealing_algorithm=EncryptionAlgorithm.RSA_OAEP_SHA512,
        signature_algorithm=EncryptionAlgorithm.HMAC_SHA256,
    )
    assert Encryption.from_json({}) == Encryption()


@pytest.mark.parametrize(
    "value,expected",
    [
        pytest.param(
            "2026-12-14T01:42:13.049077667Z",
            Timestamp.parse("2026-12-14T01:42:13.049077667Z"),
            id="nanoseconds",
        ),
        pytest.param(
            "2026-12-14T01:42:13Z",
            Timestamp.parse("2026-12-14T01:42:13Z"),
            id="seconds",
        ),
        pytest.param(
            "2026-12-14T03:42:13.5+02:00",
            Timestamp.parse("2026-12-14T01:42:13.5Z"),
            id="offset",
        ),
        pytest.param(
            "2026-12-14T01:42:13",
            Timestamp.parse("2026-12-14T01:42:13Z"),
            id="naive-is-utc",
        ),
        pytest.param("0001-01-01T00:00:00Z", None, id="go-zero-time"),
        pytest.param("", None, id="empty"),
    ],
)
def test_times(value: str, expected: Timestamp | None):
    assert Collection.from_json({"created": value}).created == expected


@pytest.mark.parametrize(
    "value,expected",
    [
        pytest.param("1.2", Scalar(1, 2), id="scalar"),
        pytest.param("42.1000", Scalar(42, 1000), id="large"),
    ],
)
def test_scalar(value: str, expected: Scalar):
    assert Scalar.parse(value) == expected
    assert str(expected) == value


def test_scalar_order():
    assert Scalar(1, 2) < Scalar(1, 10) < Scalar(2, 1)


def test_schema_version_str():
    assert str(SchemaVersion("duck", 1, 2, 3)) == "duck v1.2.3"


@pytest.mark.parametrize(
    "value,expected",
    [
        pytest.param("duck@1.2.3", SchemaVersion("duck", 1, 2, 3), id="schema"),
        pytest.param("duck@0.0.0", SchemaVersion("duck"), id="zero"),
        pytest.param(
            "user@example@10.20.30",
            SchemaVersion("user@example", 10, 20, 30),
            id="at-in-name",
        ),
    ],
)
def test_schema_version_header(value: str, expected: SchemaVersion):
    assert SchemaVersion.parse_header(value) == expected
    assert expected.header() == value


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("", id="empty"),
        pytest.param("duck", id="no-version"),
        pytest.param("@1.2.3", id="no-name"),
        pytest.param("duck@", id="empty-version"),
        pytest.param("duck@1.2", id="two-numbers"),
        pytest.param("duck@1.2.3.4", id="four-numbers"),
        pytest.param("duck@v1.2.3", id="v-prefix"),
        pytest.param("duck@1.-2.3", id="negative"),
        pytest.param("duck v1.2.3", id="str-format"),
        pytest.param("duck@\u0661.2.3", id="non-ascii-digit"),
    ],
)
def test_schema_version_header_invalid(value: str):
    with pytest.raises(InvalidReply, match="name@major.minor.patch"):
        SchemaVersion.parse_header(value)


@pytest.mark.parametrize(
    "value,expected",
    [
        pytest.param('"1.2"', Scalar(1, 2), id="etag"),
        pytest.param('"42.1000"', Scalar(42, 1000), id="large"),
    ],
)
def test_scalar_etag(value: str, expected: Scalar):
    assert Scalar.parse_etag(value) == expected
    assert expected.etag() == value


@pytest.mark.parametrize(
    "value,message",
    [
        pytest.param("", "an ETag must be a quoted", id="empty"),
        pytest.param('"', "an ETag must be a quoted", id="one-quote"),
        pytest.param("1.2", "an ETag must be a quoted", id="unquoted"),
        pytest.param('W/"1.2"', "an ETag must be a quoted", id="weak"),
        pytest.param('"1"', "a version scalar must be", id="no-vid"),
        pytest.param('""', "a version scalar must be", id="empty-quotes"),
    ],
)
def test_scalar_etag_invalid(value: str, message: str):
    with pytest.raises(InvalidReply, match=message):
        Scalar.parse_etag(value)


def test_collection_str_without_name():
    assert str(Collection(id="5M22SJZQ5TS0P53BPPCJAJ2ER6")) == (
        "5M22SJZQ5TS0P53BPPCJAJ2ER6"
    )


def test_database_full():
    """
    The database fixture of the Go tests (pkg/metadata/testdata/database.json).
    """
    database = Database.from_json(load("full.json", DATABASES))
    assert database == Database(
        name="reef",
        id="5FJZAP7ZR45VWHW37SFJ7R8Z8G",
        version=Version(
            scalar=Scalar(9, 3),
            region="gcp-us-west-1a",
            parent=Scalar(9, 2),
            created=Timestamp.parse("2024-11-28T21:03:51Z"),
        ),
        owner="01JDYY8VJHHXJKVD5RF5W7MQ15",
        group="01JDYY94S6D3W15CYXQTSRPRNB",
        permissions=155,
        acl=(
            AccessControl(client_id="01JDZ1C8PFCTTFH0NYYQPRJYZ3", permissions=84),
            AccessControl(client_id="01JDYY8VJHHXJKVD5RF5W7MQ15", permissions=76),
        ),
        write_regions=("gcp-us-west-1a", "gcp-us-east-1b"),
        encryption=Encryption(
            encryption_algorithm=EncryptionAlgorithm.PLAINTEXT,
            sealing_algorithm=EncryptionAlgorithm.PLAINTEXT,
            signature_algorithm=EncryptionAlgorithm.PLAINTEXT,
        ),
        compression=Compression(algorithm=CompressionAlgorithm.NONE, level=1),
        flags=12,
        created=Timestamp.parse("2024-11-28T21:03:51Z"),
        modified=Timestamp.parse("2024-11-28T21:03:51Z"),
    )


def test_database_minimal():
    """
    A new database, as a v0.8.0 replica creates it, has the zero ULID as its owner
    and group, which are None.
    """
    database = Database.from_json(load("minimal.json", DATABASES))
    assert database.name == "reef"
    assert database.id == "5FJZAP7ZR45VWHW37SFJ7R8Z8G"
    assert database.version is not None
    assert database.version.scalar == Scalar(1, 1)
    assert database.version.parent is None
    assert database.owner is None
    assert database.group is None
    assert database.permissions == 0
    assert database.acl == ()
    assert database.encryption is None
    assert database.compression is None
    assert database.created is not None
    assert str(database) == "reef"


def test_database_str_without_name():
    assert str(Database(id="5FJZAP7ZR45VWHW37SFJ7R8Z8G")) == (
        "5FJZAP7ZR45VWHW37SFJ7R8Z8G"
    )
    assert str(Database()) == ""


def test_metadata_full():
    """
    The object metadata fixture of the Go tests (pkg/metadata/testdata/metadata.json).
    """
    created = Timestamp.parse("2024-11-30T10:29:59Z")
    metadata = Metadata.from_json(load("full.json", OBJECTS))
    assert metadata == Metadata(
        object_id="01JDYY8VJHHXJKVD5RF5W7R8A3",
        collection_id="01JDYY8VJHHXJKVD5RF5WYQ32A",
        version=Version(
            scalar=Scalar(8, 12),
            region="gcp-us-central-1a",
            parent=Scalar(3, 11),
            created=created,
        ),
        schema=SchemaVersion(name="Comment", major=1, minor=3, patch=0),
        mime="application/json",
        owner="01JDYY8VJHHXJKVD5RF5W7MQ15",
        group="01JDYY94S6D3W15CYXQTSRPRNB",
        permissions=23,
        acl=(
            AccessControl(client_id="01JDZ1C8PFCTTFH0NYYQPRJYZ3", permissions=84),
            AccessControl(client_id="01JDYY8VJHHXJKVD5RF5W7MQ15", permissions=76),
        ),
        write_regions=("gcp-us-central-1a",),
        publisher=Publisher(
            publisher_id="01JDZ187FNTJANGYVSBKEAQ0RT",
            client_id="01JDZ18DE4RH4N3TWY7QRPTCYX",
            ipaddr="10.42.10.123",
            user_agent="PyHonu v1",
        ),
        encryption=Encryption.from_json(load("full.json", OBJECTS)["encryption"]),
        compression=Compression(algorithm=CompressionAlgorithm.GZIP, level=9),
        flags=42,
        created=created,
        modified=created,
    )
    assert metadata.encryption is not None
    assert metadata.encryption.encryption_algorithm == EncryptionAlgorithm.AES256_GCM
    assert not metadata.is_tombstone
    assert not metadata.is_destroyed


def test_metadata_created():
    """
    An object created with a schema, an owner, and a group by a v0.8.0 replica.
    """
    created = Timestamp.parse("2026-12-17T00:17:47.837742876Z")
    metadata = Metadata.from_json(load("created.json", OBJECTS))
    assert metadata == Metadata(
        object_id=OBJECT_ID,
        collection_id=COLLECTION_ID,
        version=Version(scalar=Scalar(1, 1), region="localhost", created=created),
        schema=SchemaVersion(name="duck", major=1, minor=2, patch=3),
        mime="application/json",
        owner="01KCDH9B8XQ0A1N7V5JZQ2R3S4",
        group="01KCDH9B8XQ0A1N7V5JZQ2R3S5",
        created=created,
        modified=created,
    )


def test_metadata_minimal():
    """
    An object created with only a document and its MIME type has the zero ULID as
    its owner and group, which are None, and no schema.
    """
    metadata = Metadata.from_json(load("minimal.json", OBJECTS))
    assert metadata.object_id == "01MA0NSETB3PRS81YRQR89GBYH"
    assert metadata.collection_id == COLLECTION_ID
    assert metadata.mime == "text/plain"
    assert metadata.schema is None
    assert metadata.owner is None
    assert metadata.group is None
    assert metadata.version is not None
    assert metadata.version.parent is None


def test_metadata_updated():
    """
    An update writes a new version whose parent is the version it replaced, and
    keeps the time the object was created.
    """
    created = Metadata.from_json(load("created.json", OBJECTS))
    updated = Metadata.from_json(load("updated.json", OBJECTS))
    modified = Timestamp.parse("2026-12-17T00:17:47.863902959Z")
    assert updated.version == Version(
        scalar=Scalar(1, 2),
        region="localhost",
        parent=Scalar(1, 1),
        created=modified,
    )
    assert updated.created == created.created
    assert updated.modified == modified


@pytest.mark.parametrize(
    "version,tombstone,destroyed",
    [
        pytest.param(None, False, False, id="no-version"),
        pytest.param(Version(Scalar(1, 1)), False, False, id="live"),
        pytest.param(Version(Scalar(1, 2), tombstone=True), True, False, id="deleted"),
        pytest.param(
            Version(Scalar(1, 3), tombstone=True, destroyed=True),
            True,
            True,
            id="destroyed",
        ),
        pytest.param(
            Version(Scalar(1, 3), destroyed=True), False, False, id="destroyed-only"
        ),
    ],
)
def test_metadata_tombstone(version: Version | None, tombstone: bool, destroyed: bool):
    """
    A destroy marker is a tombstone with the destroyed flag; as in Go, the flag alone
    does not make a version a tombstone.
    """
    metadata = Metadata(version=version)
    assert metadata.is_tombstone is tombstone
    assert metadata.is_destroyed is destroyed


##########################################################################
## Invalid replies
##########################################################################


@pytest.mark.parametrize(
    "data,message",
    [
        pytest.param([], "collection must be an object", id="not-an-object"),
        pytest.param({"name": 1}, "collection.name must be a string", id="name"),
        pytest.param(
            {"permissions": "6"}, "collection.permissions must be an integer", id="int"
        ),
        pytest.param(
            {"permissions": True},
            "collection.permissions must be an integer",
            id="bool-is-not-int",
        ),
        pytest.param({"id": "abc"}, "collection.id must be a ULID", id="ulid"),
        pytest.param(
            {"created": "yesterday"},
            "collection.created must be an RFC 3339 time",
            id="time",
        ),
        pytest.param(
            {"created": "2300-01-01T00:00:00Z"},
            "collection.created must be an RFC 3339 time",
            id="after-int64-nanoseconds",
        ),
        pytest.param({"acl": {}}, "collection.acl must be a list", id="list"),
        pytest.param(
            {"write_regions": [1]},
            "collection.write_regions must be a list of strings",
            id="strings",
        ),
        pytest.param(
            {"version": {"region": "localhost"}},
            "version.scalar is required",
            id="scalar-required",
        ),
        pytest.param(
            {"version": {"scalar": "12"}},
            "a version scalar must be \"pid.vid\", not '12'",
            id="scalar-format",
        ),
        pytest.param(
            {"version": {"scalar": "1.1", "tombstone": "yes"}},
            "version.tombstone must be a boolean",
            id="bool",
        ),
        pytest.param(
            {"compression": {"algorithm": "ZIP"}},
            "compression.algorithm is not a known value: 'ZIP'",
            id="enum",
        ),
        pytest.param(
            {"encryption": {"encryption_key": "not base64!"}},
            "encryption.encryption_key must be base64",
            id="blob",
        ),
        pytest.param(
            {"indexes": [{"name": "email", "field": "email"}]},
            "field must be an object",
            id="nested-object",
        ),
    ],
)
def test_collection_invalid(data: Any, message: str):  # noqa: ANN401 (any JSON value)
    with pytest.raises(InvalidReply, match="could not decode the reply") as info:
        Collection.from_json(data)
    assert message in str(info.value)


@pytest.mark.parametrize(
    "data,message",
    [
        pytest.param([], "database must be an object", id="not-an-object"),
        pytest.param({"name": 1}, "database.name must be a string", id="name"),
        pytest.param({"owner": "abc"}, "database.owner must be a ULID", id="ulid"),
        pytest.param({"flags": "1"}, "database.flags must be an integer", id="int"),
        pytest.param(
            {"modified": "yesterday"},
            "database.modified must be an RFC 3339 time",
            id="time",
        ),
        pytest.param(
            {"compression": {"algorithm": "ZIP"}},
            "compression.algorithm is not a known value: 'ZIP'",
            id="nested",
        ),
    ],
)
def test_database_invalid(data: Any, message: str):  # noqa: ANN401 (any JSON value)
    with pytest.raises(InvalidReply, match="could not decode the reply") as info:
        Database.from_json(data)
    assert message in str(info.value)


@pytest.mark.parametrize(
    "data,message",
    [
        pytest.param(None, "metadata must be an object", id="null"),
        pytest.param({"oid": "abc"}, "metadata.oid must be a ULID", id="oid"),
        pytest.param(
            {"collection": 1}, "metadata.collection must be a string", id="collection"
        ),
        pytest.param({"mime": 1}, "metadata.mime must be a string", id="mime"),
        pytest.param(
            {"schema": "duck@1.2.3"}, "schema must be an object", id="schema-header"
        ),
        pytest.param({"flags": 1.5}, "metadata.flags must be an integer", id="flags"),
    ],
)
def test_metadata_invalid(data: Any, message: str):  # noqa: ANN401 (any JSON value)
    with pytest.raises(InvalidReply, match="could not decode the reply") as info:
        Metadata.from_json(data)
    assert message in str(info.value)


##########################################################################
## Encoding requests
##########################################################################


def test_new_database_to_json():
    """
    A new database sends only the fields that are set.
    """
    assert Database("reef").to_json() == {"name": "reef"}
    assert Database("reef", flags=1, permissions=6).to_json() == {
        "name": "reef",
        "permissions": 6,
        "flags": 1,
    }


def test_database_round_trip():
    """
    The Go fixture encodes back to the same JSON, since it has no nanoseconds or
    unset fields.
    """
    data = load("full.json", DATABASES)
    assert Database.from_json(data).to_json() == data


def test_new_collection_to_json():
    """
    A new collection sends only its name; unset fields are left out.
    """
    assert Collection("ducks").to_json() == {"name": "ducks"}


def test_collection_round_trip():
    """
    A collection decoded from a reply encodes back to the same JSON, nanoseconds and
    all, except for the unset ULIDs and null references that Go sends.
    """
    data = load("full.json")
    encoded = Collection.from_json(data).to_json()

    for index in data["indexes"]:
        del index["ref"], index["field"]["collection"]
    assert encoded == data
    assert Collection.from_json(encoded) == Collection.from_json(load("full.json"))


def test_encryption_to_json():
    encryption = Encryption(
        encryption_algorithm=EncryptionAlgorithm.AES256_GCM,
        encryption_key=b"secret",
        sealing_algorithm=EncryptionAlgorithm.RSA_OAEP_SHA512,
    )
    assert encryption.to_json() == {
        "encryption_algorithm": "AES256_GCM",
        "encryption_key": "c2VjcmV0",
        "sealing_algorithm": "RSA_OAEP_SHA512",
    }
    assert Encryption().to_json() == {"encryption_algorithm": "PLAINTEXT"}


@pytest.mark.parametrize(
    "value,expected",
    [
        pytest.param(
            Timestamp.parse("2026-12-14T01:42:13.049077667Z"),
            "2026-12-14T01:42:13.049077667Z",
            id="nanoseconds",
        ),
        pytest.param(
            Timestamp.parse("2026-12-14T01:42:13Z"),
            "2026-12-14T01:42:13Z",
            id="seconds",
        ),
        pytest.param(
            Timestamp.parse("2026-12-14T01:42:13.5Z"),
            "2026-12-14T01:42:13.5Z",
            id="fraction",
        ),
    ],
)
def test_time_to_json(value: Timestamp, expected: str):
    """
    Times are written in RFC 3339 in UTC with their nanoseconds, as Go writes them.
    """
    assert Collection(created=value).to_json() == {"created": expected}
    assert Collection.from_json({"created": expected}).created == value


def test_version_to_json():
    version = Version(
        scalar=Scalar(1, 2),
        region="localhost",
        parent=Scalar(1, 1),
        tombstone=True,
        destroyed=True,
    )
    assert version.to_json() == {
        "scalar": "1.2",
        "region": "localhost",
        "parent": "1.1",
        "tombstone": True,
        "destroyed": True,
    }
    assert Version.from_json(version.to_json()) == version


def test_schema_version_to_json():
    """
    A schema version sends every field, as Go does.
    """
    assert SchemaVersion("duck").to_json() == {
        "name": "duck",
        "major": 0,
        "minor": 0,
        "patch": 0,
    }


def test_index_to_json():
    index = Index(
        name="owner",
        type=IndexType.FOREIGN_KEY,
        field=Field(name="owner_id", type=FieldType.ULID),
        ref=Field(
            name="id", type=FieldType.ULID, collection="5M22SJZQ5TS0P53BPPCJAJ2ER6"
        ),
    )
    assert index.to_json() == {
        "name": "owner",
        "type": "FOREIGN_KEY",
        "field": {"name": "owner_id", "type": "ULID"},
        "ref": {
            "name": "id",
            "type": "ULID",
            "collection": "5M22SJZQ5TS0P53BPPCJAJ2ER6",
        },
    }
    assert Index.from_json(index.to_json()) == index


def test_metadata_round_trip():
    """
    The Go fixture encodes back to the same JSON, with the object and collection IDs
    under the keys "oid" and "collection".
    """
    data = load("full.json", OBJECTS)
    assert Metadata.from_json(data).to_json() == data


def test_metadata_to_json_unset():
    """
    Unset fields are left out, as are the zero owner and group of a minimal object.
    """
    assert Metadata().to_json() == {}
    assert Metadata.from_json(load("minimal.json", OBJECTS)).to_json() == {
        "oid": "01MA0NSETB3PRS81YRQR89GBYH",
        "collection": COLLECTION_ID,
        "version": {
            "scalar": "1.1",
            "region": "localhost",
            "created": "2026-12-17T00:17:47.851368334Z",
        },
        "mime": "text/plain",
        "created": "2026-12-17T00:17:47.851368334Z",
        "modified": "2026-12-17T00:17:47.851368334Z",
    }


##########################################################################
## Metadata from headers
##########################################################################

# The headers of a v0.8.0 replica's reply to a retrieve.
HEADERS = {
    "Content-Type": "application/json",
    "ETag": '"1.2"',
    "Honu-Created": "2026-12-17T00:17:47.837742876Z",
    "Honu-Group": "01KCDH9B8XQ0A1N7V5JZQ2R3S5",
    "Honu-Object-ID": OBJECT_ID,
    "Honu-Owner": "01KCDH9B8XQ0A1N7V5JZQ2R3S4",
    "Honu-Schema": "duck@1.2.3",
    "Last-Modified": "Thu, 17 Dec 2026 00:17:47 GMT",
}


def test_metadata_from_headers():
    metadata = Metadata.from_headers(httpx.Headers(HEADERS))
    assert metadata == Metadata(
        object_id=OBJECT_ID,
        version=Version(Scalar(1, 2)),
        schema=SchemaVersion("duck", 1, 2, 3),
        mime="application/json",
        owner="01KCDH9B8XQ0A1N7V5JZQ2R3S4",
        group="01KCDH9B8XQ0A1N7V5JZQ2R3S5",
        created=Timestamp.parse("2026-12-17T00:17:47.837742876Z"),
        modified=Timestamp.parse("2026-12-17T00:17:47Z"),
    )


def test_metadata_from_headers_minimal():
    """
    An object without a schema, owner, or group has no headers for them; the
    replica's reply has only these.
    """
    headers = httpx.Headers(
        {
            "content-type": "text/plain",
            "etag": '"1.1"',
            "honu-object-id": OBJECT_ID,
        }
    )
    assert Metadata.from_headers(headers) == Metadata(
        object_id=OBJECT_ID, version=Version(Scalar(1, 1)), mime="text/plain"
    )


def test_metadata_from_headers_zero_owner():
    headers = {**HEADERS, "Honu-Owner": "0" * 26, "Honu-Group": ""}
    metadata = Metadata.from_headers(headers)
    assert metadata.owner is None
    assert metadata.group is None


@pytest.mark.parametrize(
    "key,value,message",
    [
        pytest.param("ETag", "", "the ETag header is required", id="no-etag"),
        pytest.param("ETag", "1.2", "an ETag must be a quoted", id="etag"),
        pytest.param(
            "Honu-Object-ID", "", "the Honu-Object-ID header is required", id="no-oid"
        ),
        pytest.param(
            "Honu-Object-ID",
            "mallard",
            "the Honu-Object-ID header must be a ULID",
            id="oid",
        ),
        pytest.param(
            "Honu-Owner", "me", "the Honu-Owner header must be a ULID", id="owner"
        ),
        pytest.param("Honu-Schema", "duck", "name@major.minor.patch", id="schema"),
        pytest.param(
            "Honu-Created",
            "yesterday",
            "the Honu-Created header must be an RFC 3339 time",
            id="created",
        ),
        pytest.param(
            "Last-Modified",
            "yesterday",
            "the Last-Modified header must be an HTTP date",
            id="modified",
        ),
    ],
)
def test_metadata_from_headers_invalid(key: str, value: str, message: str):
    with pytest.raises(InvalidReply, match="could not decode the reply") as info:
        Metadata.from_headers({**HEADERS, key: value})
    assert message in str(info.value)


def test_metadata_from_headers_naive_date():
    """
    An HTTP date with -0000 as its zone has no zone, and is read as UTC.
    """
    headers = {**HEADERS, "Last-Modified": "Thu, 17 Dec 2026 00:17:47 -0000"}
    modified = Metadata.from_headers(headers).modified
    assert modified == Timestamp.parse("2026-12-17T00:17:47Z")


def test_metadata_from_tombstone_headers():
    """
    The headers of a 410 reply describe the tombstone of a deleted object; their
    Content-Type is that of the error reply, not a MIME type.
    """
    headers = {
        **HEADERS,
        "Content-Type": "application/json; charset=utf-8",
        "ETag": '"1.3"',
    }
    del headers["Honu-Schema"]
    tombstone = Metadata.from_headers(headers, tombstone=True)
    assert tombstone.version == Version(Scalar(1, 3), tombstone=True)
    assert tombstone.mime == ""
    assert tombstone.object_id == OBJECT_ID
    assert tombstone.is_tombstone
    assert not tombstone.is_destroyed


@pytest.mark.parametrize(
    "member,code",
    [
        pytest.param(CompressionAlgorithm.NONE, 0, id="compression-none"),
        pytest.param(CompressionAlgorithm.GZIP, 1, id="compression-gzip"),
        pytest.param(CompressionAlgorithm.XZ, 9, id="compression-xz"),
        pytest.param(EncryptionAlgorithm.PLAINTEXT, 0, id="encryption-plaintext"),
        pytest.param(EncryptionAlgorithm.RSA_OAEP_SHA512, 2, id="sealing"),
        pytest.param(EncryptionAlgorithm.HPKE_MLKEM1024, 10, id="sealing-last"),
        pytest.param(EncryptionAlgorithm.AES256_GCM, 101, id="encryption"),
        pytest.param(EncryptionAlgorithm.XCHACHA20_POLY1305, 105, id="encryption-last"),
        pytest.param(EncryptionAlgorithm.HMAC_SHA256, 201, id="signature"),
        pytest.param(EncryptionAlgorithm.ML_DSA_87, 209, id="signature-last"),
        pytest.param(IndexType.UNKNOWN, 0, id="index-unknown"),
        pytest.param(IndexType.FOREIGN_KEY, 3, id="index-foreign-key"),
        pytest.param(IndexType.BLOOM, 6, id="index-bloom"),
        pytest.param(FieldType.ULID, 3, id="field-ulid"),
        pytest.param(FieldType.VECTOR, 10, id="field-vector"),
    ],
)
def test_lani_enum_codes(member: LaniEnum, code: int):
    assert member.code == code
    assert type(member).from_code(code) is member


@pytest.mark.parametrize(
    "cls,code",
    [
        pytest.param(CompressionAlgorithm, 10, id="compression"),
        pytest.param(EncryptionAlgorithm, 11, id="encryption-gap"),
        pytest.param(EncryptionAlgorithm, 255, id="encryption-max"),
        pytest.param(IndexType, 7, id="index"),
        pytest.param(FieldType, 11, id="field"),
    ],
)
def test_lani_enum_unknown_code(cls: type[LaniEnum], code: int):
    with pytest.raises(LaniUnknownCode, match=f"{code} is not the lani code of a"):
        cls.from_code(code)


@pytest.mark.parametrize(
    "cls",
    [CompressionAlgorithm, EncryptionAlgorithm, IndexType, FieldType],
)
def test_lani_enum_codes_complete(cls: type[LaniEnum]):
    """
    Every member has a code that fits in a uint8, and no two members share one.
    """
    codes = [member.code for member in cls]
    assert len(set(codes)) == len(codes)
    assert all(0 <= code <= 255 for code in codes)


##########################################################################
## Lani
##########################################################################


@pytest.mark.parametrize(
    "value",
    [
        pytest.param(Metadata(), id="metadata"),
        pytest.param(Collection(), id="collection"),
        pytest.param(Database(), id="database"),
        pytest.param(Index(name="by_name"), id="index"),
        pytest.param(Encryption(), id="encryption"),
        pytest.param(Publisher(), id="publisher"),
    ],
)
def test_lani_unset_fields(value: Any):  # noqa: ANN401 (any model)
    """
    Unset ULIDs, times, algorithms, and structs round trip as None, as Go's zero
    values do.
    """
    assert unmarshal(marshal(value), type(value)) == value


@pytest.mark.parametrize(
    "region",
    [
        pytest.param("lke-us-east-1a", id="known"),
        pytest.param("1840099", id="unknown-code"),
        pytest.param("", id="unset"),
    ],
)
def test_lani_version_region(region: str):
    version = Version(Scalar(8, 12), region=region)
    assert unmarshal(marshal(version), Version) == version


def test_lani_version_unknown_region_name():
    with pytest.raises(LaniUnknownCode, match="'lke-mars-1a' is not a known region"):
        marshal(Version(Scalar(1, 1), region="lke-mars-1a"))


@pytest.mark.parametrize(
    "ipaddr",
    [
        pytest.param("192.0.2.1", id="ipv4"),
        pytest.param("2001:db8::1", id="ipv6"),
        pytest.param("", id="unset"),
    ],
)
def test_lani_publisher_ipaddr(ipaddr: str):
    publisher = Publisher(publisher_id=OBJECT_ID, ipaddr=ipaddr)
    assert unmarshal(marshal(publisher), Publisher) == publisher


def test_lani_publisher_ipv4_mapped():
    """
    An IPv4 address in its 16-byte IPv6 form is written as IPv4, as Go writes it.
    """
    encoder = Encoder()
    Publisher().encode_lani(encoder)
    data = bytearray(encoder.getvalue())
    data[32:33] = bytes([16]) + bytes(10) + b"\xff\xff" + bytes([192, 0, 2, 1])
    assert Publisher.decode_lani(Decoder(data)).ipaddr == "192.0.2.1"


def test_lani_publisher_invalid_ipaddr():
    with pytest.raises(LaniInvalidIPAddress, match="'localhost' is not an IP address"):
        marshal(Publisher(ipaddr="localhost"))

    encoder = Encoder()
    Publisher().encode_lani(encoder)
    data = bytearray(encoder.getvalue())
    data[32:33] = bytes([5]) + bytes(5)
    with pytest.raises(LaniInvalidIPAddress, match="4 or 16 bytes, not 5"):
        Publisher.decode_lani(Decoder(data))


def test_lani_regions_truncated():
    """
    A count of regions larger than the data is truncated, and leaves the offset
    before the count.
    """
    decoder = Decoder(bytes.fromhex("ff0101"))
    with pytest.raises(LaniTruncated):
        decode_regions(decoder)
    assert decoder.offset == 0


def test_lani_list_without_nil_items():
    """
    The models cannot hold a nil item in a list, so it is left out.
    """
    acl = AccessControl(client_id=OBJECT_ID, permissions=6)
    encoder = Encoder()
    encoder.encode_struct_list([acl, None, acl])
    assert decode_list(Decoder(encoder.getvalue()), AccessControl) == (acl, acl)


@pytest.mark.parametrize("kind", [Database, Collection, Metadata])
def test_unknown_region_json(kind: type[Database | Collection | Metadata]):
    """
    Go writes region 0 as "unknown" in JSON and rejects an empty name. It is "" in
    pyhonu, as it is when it is decoded from lani or msgpack.
    """
    data = {
        "version": {"scalar": "1.1", "region": "unknown"},
        "write_regions": ["unknown", "lke-us-east-1a"],
    }
    value = kind.from_json(data)

    assert value.version is not None and value.version.region == ""
    assert value.write_regions == ("", "lke-us-east-1a")

    encoded = value.to_json()
    assert "region" not in encoded["version"]
    assert encoded["write_regions"] == ["unknown", "lke-us-east-1a"]
