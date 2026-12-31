from typing import Any
from dataclasses import replace

import pytest

from honu.lani import Timestamp
from honu.msgp import pack, unpack
from honu.ulid import ulid_to_bytes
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

ULID = "01JAZ8Q3Y7V5K2M9N4P6R8S0T1"
NOW = Timestamp(1_758_024_000_123_456_789)

VERSION = Version(
    scalar=Scalar(1, 2),
    region="lke-us-east-1a",
    parent=Scalar(1, 1),
    tombstone=True,
    destroyed=True,
    created=NOW,
)
PUBLISHER = Publisher(ULID, ULID, "192.168.1.1", "pyhonu")
ENCRYPTION = Encryption(
    encryption_algorithm=EncryptionAlgorithm.AES256_GCM,
    public_key_id="key",
    encryption_key=b"\x01",
    hmac_secret=b"\x02",
    signature=b"\x03",
    sealing_algorithm=EncryptionAlgorithm.RSA_OAEP_SHA512,
    signature_algorithm=EncryptionAlgorithm.ED25519,
)
INDEX = Index(
    name="name",
    type=IndexType.UNIQUE,
    field=Field("name", FieldType.STRING),
    ref=Field("id", FieldType.ULID, ULID),
    id=ULID,
)
DATABASE = Database(
    name="reef",
    id=ULID,
    version=VERSION,
    owner=ULID,
    group=ULID,
    permissions=6,
    acl=(AccessControl(ULID, 4),),
    write_regions=("lke-us-east-1a", "1840099"),
    encryption=ENCRYPTION,
    compression=Compression(CompressionAlgorithm.ZSTD, 200),
    flags=1,
    created=NOW,
    modified=NOW,
)
COLLECTION = Collection(
    **{name: getattr(DATABASE, name) for name in Database.__dataclass_fields__},
    publisher=PUBLISHER,
    schema=SchemaVersion("duck", 1, 2, 3),
    indexes=(INDEX,),
)

# The keys that Go writes for a type whose omitempty fields are all empty.
ALWAYS = ["id", "name", "version", "owner", "group"]


@pytest.mark.parametrize(
    "value",
    [
        pytest.param(Scalar(0, 0), id="scalar-zero"),
        pytest.param(Scalar(2**32 - 1, 2**64 - 1), id="scalar-max"),
        pytest.param(VERSION, id="version"),
        pytest.param(AccessControl(ULID, 6), id="acl"),
        pytest.param(AccessControl(), id="acl-zero"),
        pytest.param(PUBLISHER, id="publisher"),
        pytest.param(replace(PUBLISHER, ipaddr="2001:db8::1"), id="publisher-ipv6"),
        pytest.param(SchemaVersion("duck", 1, 0, 0), id="schema"),
        pytest.param(ENCRYPTION, id="encryption"),
        pytest.param(Compression(CompressionAlgorithm.GZIP, -1), id="compression"),
        pytest.param(INDEX, id="index"),
        pytest.param(DATABASE, id="database"),
        pytest.param(Database(), id="database-zero"),
        pytest.param(COLLECTION, id="collection"),
        pytest.param(Collection(), id="collection-zero"),
    ],
)
def test_round_trip(value: Any):  # noqa: ANN401
    assert type(value).from_msgp(unpack(pack(value.to_msgp()))) == value


@pytest.mark.parametrize(
    "value, keys",
    [
        pytest.param(Version(Scalar(1, 1)), ["scalar", "region"], id="version"),
        pytest.param(
            Publisher(), ["publisher_id", "client_id", "ipaddr"], id="publisher"
        ),
        pytest.param(Encryption(), ["encryption_algorithm"], id="encryption"),
        pytest.param(Compression(), ["algorithm"], id="compression"),
        pytest.param(Index(""), ["id", "name", "type", "field", "ref"], id="index"),
        pytest.param(Database(), ALWAYS, id="database"),
        pytest.param(Collection(), ALWAYS, id="collection"),
        pytest.param(
            COLLECTION,
            [
                *ALWAYS,
                "permissions",
                "acl",
                "write_regions",
                "publisher",
                "schema",
                "encryption",
                "compression",
                "flags",
                "indexes",
                "created",
                "modified",
            ],
            id="collection-full",
        ),
    ],
)
def test_keys(value: Any, keys: list[str]):  # noqa: ANN401
    assert list(value.to_msgp()) == keys


def test_wire_forms():
    data = unpack(pack(COLLECTION.to_msgp()))
    assert data["id"] == ulid_to_bytes(ULID)
    assert data["version"]["region"] == 1840060
    assert data["publisher"]["ipaddr"] == b"\xc0\xa8\x01\x01"
    assert data["encryption"]["encryption_algorithm"] == 101
    assert data["created"] == NOW

    # The zero ULID is 16 zero bytes, and no IP address is empty binary.
    assert unpack(pack(Collection().to_msgp()))["id"] == bytes(16)
    assert unpack(pack(Publisher().to_msgp()))["ipaddr"] == b""


def test_signed_level():
    data = pack(Compression(CompressionAlgorithm.ZSTD, 200).to_msgp())
    assert data.endswith(b"level\xd1\x00\xc8")


def test_nil_items_are_skipped():
    data = {"acl": [None], "indexes": [None]}
    assert Collection.from_msgp(data) == Collection()


@pytest.mark.parametrize(
    "kind, data",
    [
        pytest.param(Version, {}, id="no-scalar"),
        pytest.param(Scalar, {"pid": "1"}, id="pid-string"),
        pytest.param(AccessControl, {"client_id": b"\x01"}, id="short-ulid"),
        pytest.param(AccessControl, {"client_id": ULID}, id="ulid-string"),
        pytest.param(Publisher, {"ipaddr": b"\x01"}, id="bad-ip"),
        pytest.param(Compression, {"algorithm": 99}, id="unknown-code"),
        pytest.param(Database, {"write_regions": ["east"]}, id="region-name"),
        pytest.param(Database, {"created": "2026-01-01"}, id="time-string"),
        pytest.param(Collection, [], id="not-a-map"),
    ],
)
def test_from_msgp_invalid(kind: Any, data: object):  # noqa: ANN401
    with pytest.raises(InvalidReply):
        kind.from_msgp(data)
