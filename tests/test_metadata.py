"""
Test the metadata types: decoding the JSON that a replica sends (tests/testdata/
collections holds replies of a v0.7.0 replica, and tests/testdata/databases holds
replies of a v0.8.0 replica and the database fixture of the Go tests), encoding them
for requests, and rejecting replies that are not valid.
"""

import json

from typing import Any
from pathlib import Path
from datetime import UTC, datetime, timezone, timedelta

import pytest

from honu.metadata import (
    Field,
    Index,
    Scalar,
    Version,
    Database,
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
)
from honu.exceptions import InvalidReply

TESTDATA = Path(__file__).parent / "testdata"
COLLECTIONS = TESTDATA / "collections"
DATABASES = TESTDATA / "databases"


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
            created=datetime(2026, 12, 14, 2, 49, 12, 864979, tzinfo=UTC),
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
        created=datetime(2026, 12, 14, 2, 49, 12, 862587, tzinfo=UTC),
        modified=datetime(2026, 12, 14, 2, 49, 12, 864979, tzinfo=UTC),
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
            datetime(2026, 12, 14, 1, 42, 13, 49077, tzinfo=UTC),
            id="nanoseconds",
        ),
        pytest.param(
            "2026-12-14T01:42:13Z",
            datetime(2026, 12, 14, 1, 42, 13, tzinfo=UTC),
            id="seconds",
        ),
        pytest.param(
            "2026-12-14T03:42:13.5+02:00",
            datetime(2026, 12, 14, 3, 42, 13, 500000, timezone(timedelta(hours=2))),
            id="offset",
        ),
        pytest.param(
            "2026-12-14T01:42:13",
            datetime(2026, 12, 14, 1, 42, 13, tzinfo=UTC),
            id="naive-is-utc",
        ),
        pytest.param("0001-01-01T00:00:00Z", None, id="go-zero-time"),
        pytest.param("", None, id="empty"),
    ],
)
def test_times(value: str, expected: datetime | None):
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
            created=datetime(2024, 11, 28, 21, 3, 51, tzinfo=UTC),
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
        created=datetime(2024, 11, 28, 21, 3, 51, tzinfo=UTC),
        modified=datetime(2024, 11, 28, 21, 3, 51, tzinfo=UTC),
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
    A collection decoded from a reply encodes back to the same JSON, except for the
    unset ULIDs and null references that Go sends, and the nanoseconds of times.
    """
    data = load("full.json")
    encoded = Collection.from_json(data).to_json()

    for index in data["indexes"]:
        del index["ref"], index["field"]["collection"]
    for item in (data, data["version"]):
        for key in ("created", "modified"):
            if key in item:
                item[key] = item[key][:26] + "Z"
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
            datetime(2026, 12, 14, 1, 42, 13, 49077, tzinfo=UTC),
            "2026-12-14T01:42:13.049077Z",
            id="utc",
        ),
        pytest.param(
            datetime(2026, 12, 14, 1, 42, 13),
            "2026-12-14T01:42:13Z",
            id="naive-is-utc",
        ),
        pytest.param(
            datetime(2026, 12, 14, 3, 42, 13, tzinfo=timezone(timedelta(hours=2))),
            "2026-12-14T03:42:13+02:00",
            id="offset",
        ),
    ],
)
def test_time_to_json(value: datetime, expected: str):
    assert Collection(created=value).to_json() == {"created": expected}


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
