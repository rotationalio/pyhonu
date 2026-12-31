"""
The metadata types of a Honu replica, as defined in pkg/metadata of rotationalio/honu:
databases, collections, objects, and the types they are made of.

Each type decodes itself from the JSON of a reply with ``from_json`` and encodes itself
for a request with ``to_json``. The types that Go can encode in msgpack, all but
Metadata, also have ``to_msgp`` and ``from_msgp`` (see honu.msgp). The types are
frozen dataclasses; use ``dataclasses.replace`` to change a field, for example before
updating a collection::

    collection = client.retrieve_collection("ducks")
    client.update_collection(dataclasses.replace(collection, permissions=6))

The Python types differ from Go's in three ways:

- An unset ULID (the zero ULID, all zeros) and an unset time (Go's zero time) are
  None. Set ULIDs are strings of 26 characters.
- Times are honu.lani.Timestamps, which keep the nanoseconds of a replica's times;
  convert one to a datetime with to_datetime().
- Lists are tuples, so that the types can be frozen.

When encoding, fields that are None, empty, zero, or false are left out, as Go leaves
out its omitempty fields; the replica treats a missing field as its zero value.
"""

import re
import base64
import binascii
import ipaddress

from enum import StrEnum
from typing import Any, Self
from datetime import UTC, datetime
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from collections.abc import Mapping, Callable, Iterable

from .api import (
    HEADER_GROUP,
    HEADER_OWNER,
    HEADER_SCHEMA,
    HEADER_CREATED,
    HEADER_OBJECT_ID,
)
from .lani import Decoder, Encoder, Decodable, Timestamp
from .msgp import Signed, encode_timestamp
from .ulid import ulid_to_bytes, ulid_from_bytes
from .regions import region_code, region_name
from .exceptions import InvalidReply
from .lani.exceptions import (
    LaniTruncated,
    LaniUnknownCode,
    LaniInvalidIPAddress,
    LaniUnrepresentableTime,
)

__all__ = [
    "AccessControl",
    "Collection",
    "Compression",
    "CompressionAlgorithm",
    "Database",
    "Encryption",
    "EncryptionAlgorithm",
    "Field",
    "FieldType",
    "Index",
    "IndexType",
    "LaniEnum",
    "Metadata",
    "Publisher",
    "Scalar",
    "SchemaVersion",
    "Version",
]

# The zero ULID, which Go sends for a ULID that is not set.
ZERO_ULID = "0" * 26
ULID_LENGTH = 26

# The name that Go gives region 0 in JSON.
UNKNOWN_REGION = "unknown"

# Go's zero time, which it sends for a time that is not set.
ZERO_TIME_PREFIX = "0001-01-01T00:00:00"

# The version of a schema in the Honu-Schema header: major.minor.patch.
SEMVER = re.compile(r"(\d+)\.(\d+)\.(\d+)", re.ASCII)

type JSONObject = dict[str, Any]


##########################################################################
## Enums
##########################################################################


class LaniEnum(StrEnum):
    """
    An enumeration whose members are names in JSON and uint8 codes in lani. The code
    of a member is its position in the enumeration, unless the enumeration lists its
    codes in LANI_CODES.
    """

    @property
    def code(self) -> int:
        """
        The uint8 code of the member in lani.
        """
        return lani_codes(type(self))[self]

    @classmethod
    def from_code(cls, code: int) -> Self:
        """
        Returns the member with a lani code. Raises LaniUnknownCode if no member has
        the code.
        """
        for member, member_code in lani_codes(cls).items():
            if member_code == code:
                return cls(member)
        raise LaniUnknownCode(f"{code} is not the lani code of a {cls.__name__}")


class CompressionAlgorithm(LaniEnum):
    """
    How the documents of a collection are compressed.
    """

    NONE = "NONE"
    GZIP = "GZIP"
    COMPRESS = "COMPRESS"
    DEFLATE = "DEFLATE"
    BROTLI = "BROTLI"
    ZLIB = "ZLIB"
    ZSTD = "ZSTD"
    LZ4 = "LZ4"
    SNAPPY = "SNAPPY"
    XZ = "XZ"


class EncryptionAlgorithm(LaniEnum):
    """
    How the documents of a collection are sealed, encrypted, or signed. The lani code
    gives the role: sealing algorithms are 1 to 100, encryption algorithms 101 to
    200, and signature algorithms 201 to 255. PLAINTEXT (0) is no algorithm.
    """

    PLAINTEXT = "PLAINTEXT"
    RSA_OAEP_SHA256 = "RSA_OAEP_SHA256"
    RSA_OAEP_SHA512 = "RSA_OAEP_SHA512"
    HPKE_X25519 = "HPKE_X25519"
    HPKE_P256 = "HPKE_P256"
    HPKE_P384 = "HPKE_P384"
    HPKE_MLKEM768_X25519 = "HPKE_MLKEM768_X25519"
    HPKE_MLKEM768_P256 = "HPKE_MLKEM768_P256"
    HPKE_MLKEM1024_P384 = "HPKE_MLKEM1024_P384"
    HPKE_MLKEM768 = "HPKE_MLKEM768"
    HPKE_MLKEM1024 = "HPKE_MLKEM1024"
    AES256_GCM = "AES256_GCM"
    AES192_GCM = "AES192_GCM"
    AES128_GCM = "AES128_GCM"
    CHACHA20_POLY1305 = "CHACHA20_POLY1305"
    XCHACHA20_POLY1305 = "XCHACHA20_POLY1305"
    HMAC_SHA256 = "HMAC_SHA256"
    HMAC_SHA512 = "HMAC_SHA512"
    ED25519 = "ED25519"
    ECDSA_P256_SHA256 = "ECDSA_P256_SHA256"
    ECDSA_P384_SHA384 = "ECDSA_P384_SHA384"
    RSA_PSS_SHA256 = "RSA_PSS_SHA256"
    ML_DSA_44 = "ML_DSA_44"
    ML_DSA_65 = "ML_DSA_65"
    ML_DSA_87 = "ML_DSA_87"


class IndexType(LaniEnum):
    """
    How an index maps the values of a field to objects. Only UNIQUE and INDEX are
    supported by v1 replicas; the other types are reserved.
    """

    UNKNOWN = "UNKNOWN"
    UNIQUE = "UNIQUE"
    INDEX = "INDEX"
    FOREIGN_KEY = "FOREIGN_KEY"
    VECTOR = "VECTOR"
    SEARCH = "SEARCH"
    BLOOM = "BLOOM"


class FieldType(LaniEnum):
    """
    The type that the values of an indexed field are compared as.
    """

    UNKNOWN = "UNKNOWN"
    STRING = "STRING"
    BLOB = "BLOB"
    ULID = "ULID"
    UUID = "UUID"
    INT = "INT"
    UINT = "UINT"
    FLOAT = "FLOAT"
    TIME = "TIME"
    BOOL = "BOOL"
    VECTOR = "VECTOR"


# The lani codes of the enumerations whose codes are not their positions (see the
# enumerations of https://honudb.dev/architecture/lani/).
LANI_CODES: dict[type[LaniEnum], dict[str, int]] = {
    EncryptionAlgorithm: {
        "PLAINTEXT": 0,
        "RSA_OAEP_SHA256": 1,
        "RSA_OAEP_SHA512": 2,
        "HPKE_X25519": 3,
        "HPKE_P256": 4,
        "HPKE_P384": 5,
        "HPKE_MLKEM768_X25519": 6,
        "HPKE_MLKEM768_P256": 7,
        "HPKE_MLKEM1024_P384": 8,
        "HPKE_MLKEM768": 9,
        "HPKE_MLKEM1024": 10,
        "AES256_GCM": 101,
        "AES192_GCM": 102,
        "AES128_GCM": 103,
        "CHACHA20_POLY1305": 104,
        "XCHACHA20_POLY1305": 105,
        "HMAC_SHA256": 201,
        "HMAC_SHA512": 202,
        "ED25519": 203,
        "ECDSA_P256_SHA256": 204,
        "ECDSA_P384_SHA384": 205,
        "RSA_PSS_SHA256": 206,
        "ML_DSA_44": 207,
        "ML_DSA_65": 208,
        "ML_DSA_87": 209,
    },
}


def lani_codes(cls: type[LaniEnum]) -> dict[str, int]:
    """
    Returns the lani code of each member of an enumeration, by the member's value.
    """
    if cls in LANI_CODES:
        return LANI_CODES[cls]
    return {member.value: code for code, member in enumerate(cls)}


def msgp_ulid(value: str | None) -> bytes:
    """
    Returns the 16 bytes of a ULID that may not be set; an unset ULID is the zero
    ULID.
    """
    return ulid_to_bytes(value or ZERO_ULID)


def msgp_time(value: Timestamp | None) -> object:
    """
    Returns a time that Go leaves out of its map when it is not set.
    """
    return None if value is None else encode_timestamp(value)


##########################################################################
## Versions
##########################################################################


@dataclass(frozen=True, order=True)
class Scalar:
    """
    A Lamport scalar: the process ID of the replica that wrote a version, and the
    version number. It is written as "pid.vid", such as "1.2".
    """

    pid: int
    vid: int

    def __str__(self) -> str:
        return f"{self.pid}.{self.vid}"

    @classmethod
    def parse(cls, value: str) -> Self:
        """
        Returns the scalar written as "pid.vid", or raises InvalidReply.
        """
        pid, sep, vid = value.partition(".")
        if not (sep and pid.isdigit() and vid.isdigit()):
            raise invalid(f'a version scalar must be "pid.vid", not {value!r}')
        return cls(pid=int(pid), vid=int(vid))

    def etag(self) -> str:
        """
        Returns the scalar as the strong entity tag of an object's version, such as
        '"1.2"', for the If-Match header of an update.
        """
        return f'"{self}"'

    @classmethod
    def parse_etag(cls, value: str) -> Self:
        """
        Returns the scalar of an object's version from the ETag header of a reply,
        such as '"1.2"', or raises InvalidReply.
        """
        if len(value) < 2 or value[0] != '"' or value[-1] != '"':
            raise invalid(f'an ETag must be a quoted "pid.vid", not {value!r}')
        return cls.parse(value[1:-1])

    def to_msgp(self) -> dict[str, Any]:
        return {"pid": self.pid, "vid": self.vid}

    @classmethod
    def from_msgp(cls, data: Any) -> Self:  # noqa: ANN401 (any msgpack value)
        reader = MsgpReader(data, "scalar")
        return cls(pid=reader.integer("pid"), vid=reader.integer("vid"))

    def encode_lani(self, encoder: Encoder) -> None:
        """
        Encodes the scalar in lani: the PID as a uint32, then the VID as a uint64.
        """
        encoder.encode_uint32(self.pid)
        encoder.encode_uint64(self.vid)

    @classmethod
    def decode_lani(cls, decoder: Decoder) -> Self:
        """
        Decodes a scalar from lani, as encode_lani encodes it.
        """
        return cls(pid=decoder.decode_uint32(), vid=decoder.decode_uint64())


@dataclass(frozen=True)
class Version:
    """
    A version of an object or a collection: its scalar, the region of the replica that
    wrote it, the scalar of the version it replaced (its parent), whether it is a
    tombstone of a deleted object or was destroyed, and when it was created.
    """

    scalar: Scalar
    region: str = ""
    parent: Scalar | None = None
    tombstone: bool = False
    destroyed: bool = False
    created: Timestamp | None = None

    def to_msgp(self) -> dict[str, Any]:
        return {
            "scalar": self.scalar.to_msgp(),
            "region": region_code(self.region),
            **compact(
                parent=self.parent.to_msgp() if self.parent else None,
                tombstone=self.tombstone,
                destroyed=self.destroyed,
                created=msgp_time(self.created),
            ),
        }

    @classmethod
    def from_msgp(cls, data: Any) -> Self:  # noqa: ANN401 (any msgpack value)
        reader = MsgpReader(data, "version")
        return cls(
            scalar=Scalar.from_msgp(reader.value("scalar", required=True)),
            region=reader.region("region"),
            parent=reader.object("parent", Scalar.from_msgp),
            tombstone=reader.boolean("tombstone"),
            destroyed=reader.boolean("destroyed"),
            created=reader.time("created"),
        )

    def encode_lani(self, encoder: Encoder) -> None:
        """
        Encodes the version in lani. Its scalar is written inline, since a version
        always has one, and its parent as a nested scalar.
        """
        self.scalar.encode_lani(encoder)
        encoder.encode_uint32(region_code(self.region))
        encoder.encode_struct(self.parent)
        encoder.encode_bool(self.tombstone)
        encoder.encode_bool(self.destroyed)
        encoder.encode_time(self.created)

    @classmethod
    def decode_lani(cls, decoder: Decoder) -> Self:
        return cls(
            scalar=Scalar.decode_lani(decoder),
            region=region_name(decoder.decode_uint32()),
            parent=decoder.decode_struct(Scalar),
            tombstone=decoder.decode_bool(),
            destroyed=decoder.decode_bool(),
            created=decoder.decode_time(),
        )

    @classmethod
    def from_json(cls, data: Any) -> Self:  # noqa: ANN401 (any JSON value)
        reader = Reader(data, "version")
        parent = reader.string("parent")
        return cls(
            scalar=Scalar.parse(reader.string("scalar", required=True)),
            region=reader.region("region"),
            parent=Scalar.parse(parent) if parent else None,
            tombstone=reader.boolean("tombstone"),
            destroyed=reader.boolean("destroyed"),
            created=reader.time("created"),
        )

    def to_json(self) -> JSONObject:
        return compact(
            scalar=str(self.scalar),
            region=self.region,
            parent=str(self.parent) if self.parent else None,
            tombstone=self.tombstone,
            destroyed=self.destroyed,
            created=encode_time(self.created),
        )


##########################################################################
## Collection settings
##########################################################################


@dataclass(frozen=True)
class AccessControl:
    """
    The permissions of a client on a collection.
    """

    client_id: str | None = None
    permissions: int = 0

    def to_msgp(self) -> dict[str, Any]:
        return {
            "client_id": msgp_ulid(self.client_id),
            "permissions": self.permissions,
        }

    @classmethod
    def from_msgp(cls, data: Any) -> Self:  # noqa: ANN401 (any msgpack value)
        reader = MsgpReader(data, "acl")
        return cls(
            client_id=reader.ulid("client_id"),
            permissions=reader.integer("permissions"),
        )

    def encode_lani(self, encoder: Encoder) -> None:
        encode_ulid(encoder, self.client_id)
        encoder.encode_uint8(self.permissions)

    @classmethod
    def decode_lani(cls, decoder: Decoder) -> Self:
        return cls(client_id=decode_ulid(decoder), permissions=decoder.decode_uint8())

    @classmethod
    def from_json(cls, data: Any) -> Self:  # noqa: ANN401 (any JSON value)
        reader = Reader(data, "acl")
        return cls(
            client_id=reader.ulid("client_id"),
            permissions=reader.integer("permissions"),
        )

    def to_json(self) -> JSONObject:
        return compact(client_id=self.client_id, permissions=self.permissions)


@dataclass(frozen=True)
class Publisher:
    """
    Who published a collection: the publisher and client IDs, and the IP address and
    user agent of the client.
    """

    publisher_id: str | None = None
    client_id: str | None = None
    ipaddr: str = ""
    user_agent: str = ""

    def to_msgp(self) -> dict[str, Any]:
        return {
            "publisher_id": msgp_ulid(self.publisher_id),
            "client_id": msgp_ulid(self.client_id),
            "ipaddr": encode_ip(self.ipaddr),
            **compact(user_agent=self.user_agent),
        }

    @classmethod
    def from_msgp(cls, data: Any) -> Self:  # noqa: ANN401 (any msgpack value)
        reader = MsgpReader(data, "publisher")
        return cls(
            publisher_id=reader.ulid("publisher_id"),
            client_id=reader.ulid("client_id"),
            ipaddr=reader.ip("ipaddr"),
            user_agent=reader.string("user_agent"),
        )

    def encode_lani(self, encoder: Encoder) -> None:
        """
        Encodes the publisher in lani. The IP address is its 4 or 16 bytes.
        """
        encode_ulid(encoder, self.publisher_id)
        encode_ulid(encoder, self.client_id)
        encoder.encode_bytes(encode_ip(self.ipaddr))
        encoder.encode_string(self.user_agent)

    @classmethod
    def decode_lani(cls, decoder: Decoder) -> Self:
        return cls(
            publisher_id=decode_ulid(decoder),
            client_id=decode_ulid(decoder),
            ipaddr=decode_ip(decoder.decode_bytes()),
            user_agent=decoder.decode_string(),
        )

    @classmethod
    def from_json(cls, data: Any) -> Self:  # noqa: ANN401 (any JSON value)
        reader = Reader(data, "publisher")
        return cls(
            publisher_id=reader.ulid("publisher_id"),
            client_id=reader.ulid("client_id"),
            ipaddr=reader.string("ipaddr"),
            user_agent=reader.string("user_agent"),
        )

    def to_json(self) -> JSONObject:
        return compact(
            publisher_id=self.publisher_id,
            client_id=self.client_id,
            ipaddr=self.ipaddr,
            user_agent=self.user_agent,
        )


@dataclass(frozen=True)
class SchemaVersion:
    """
    The name and semantic version of the schema of a collection's documents.
    """

    name: str
    major: int = 0
    minor: int = 0
    patch: int = 0

    def __str__(self) -> str:
        return f"{self.name} v{self.major}.{self.minor}.{self.patch}"

    def header(self) -> str:
        """
        Returns the schema version as the Honu-Schema header of a request:
        name@major.minor.patch, such as "duck@1.2.3".
        """
        return f"{self.name}@{self.major}.{self.minor}.{self.patch}"

    @classmethod
    def parse_header(cls, value: str) -> Self:
        """
        Returns the schema version from the Honu-Schema header of a reply, such as
        "duck@1.2.3", or raises InvalidReply. The name may contain an @, since it is
        split from the version at the last @.
        """
        name, sep, version = value.rpartition("@")
        match = SEMVER.fullmatch(version)
        if not (name and sep and match):
            raise invalid(f'a schema must be "name@major.minor.patch", not {value!r}')
        major, minor, patch = (int(number) for number in match.groups())
        return cls(name=name, major=major, minor=minor, patch=patch)

    def to_msgp(self) -> dict[str, Any]:
        return self.to_json()

    @classmethod
    def from_msgp(cls, data: Any) -> Self:  # noqa: ANN401 (any msgpack value)
        return cls.from_json(data)

    def encode_lani(self, encoder: Encoder) -> None:
        encoder.encode_string(self.name)
        encoder.encode_uint32(self.major)
        encoder.encode_uint32(self.minor)
        encoder.encode_uint32(self.patch)

    @classmethod
    def decode_lani(cls, decoder: Decoder) -> Self:
        return cls(
            name=decoder.decode_string(),
            major=decoder.decode_uint32(),
            minor=decoder.decode_uint32(),
            patch=decoder.decode_uint32(),
        )

    @classmethod
    def from_json(cls, data: Any) -> Self:  # noqa: ANN401 (any JSON value)
        reader = Reader(data, "schema")
        return cls(
            name=reader.string("name"),
            major=reader.integer("major"),
            minor=reader.integer("minor"),
            patch=reader.integer("patch"),
        )

    def to_json(self) -> JSONObject:
        # Go always sends every field of a schema version.
        return {
            "name": self.name,
            "major": self.major,
            "minor": self.minor,
            "patch": self.patch,
        }


@dataclass(frozen=True)
class Encryption:
    """
    How the documents of a collection are encrypted: the key IDs and keys, and the
    algorithms. The keys are bytes, sent as base64 in JSON.
    """

    encryption_algorithm: EncryptionAlgorithm = EncryptionAlgorithm.PLAINTEXT
    public_key_id: str = ""
    encryption_key: bytes = b""
    hmac_secret: bytes = b""
    signature: bytes = b""
    sealing_algorithm: EncryptionAlgorithm | None = None
    signature_algorithm: EncryptionAlgorithm | None = None

    def to_msgp(self) -> dict[str, Any]:
        """
        Returns the encryption as a msgpack map. An algorithm that is PLAINTEXT is
        left out, except for the encryption algorithm, which is always written.
        """
        sealing = self.sealing_algorithm
        signature = self.signature_algorithm
        return {
            **compact(
                public_key_id=self.public_key_id,
                encryption_key=self.encryption_key or None,
                hmac_secret=self.hmac_secret or None,
                signature=self.signature or None,
                sealing_algorithm=sealing.code if sealing else 0,
            ),
            "encryption_algorithm": self.encryption_algorithm.code,
            **compact(signature_algorithm=signature.code if signature else 0),
        }

    @classmethod
    def from_msgp(cls, data: Any) -> Self:  # noqa: ANN401 (any msgpack value)
        reader = MsgpReader(data, "encryption")
        return cls(
            encryption_algorithm=reader.code(
                "encryption_algorithm", EncryptionAlgorithm
            ),
            public_key_id=reader.string("public_key_id"),
            encryption_key=reader.blob("encryption_key"),
            hmac_secret=reader.blob("hmac_secret"),
            signature=reader.blob("signature"),
            sealing_algorithm=reader.optional_code(
                "sealing_algorithm", EncryptionAlgorithm
            ),
            signature_algorithm=reader.optional_code(
                "signature_algorithm", EncryptionAlgorithm
            ),
        )

    def encode_lani(self, encoder: Encoder) -> None:
        """
        Encodes the encryption in lani. An algorithm that is not set is PLAINTEXT.
        """
        encoder.encode_string(self.public_key_id)
        encoder.encode_bytes(self.encryption_key)
        encoder.encode_bytes(self.hmac_secret)
        encoder.encode_bytes(self.signature)
        encode_enum(encoder, self.sealing_algorithm)
        encode_enum(encoder, self.encryption_algorithm)
        encode_enum(encoder, self.signature_algorithm)

    @classmethod
    def decode_lani(cls, decoder: Decoder) -> Self:
        return cls(
            public_key_id=decoder.decode_string(),
            encryption_key=decoder.decode_bytes(),
            hmac_secret=decoder.decode_bytes(),
            signature=decoder.decode_bytes(),
            sealing_algorithm=decode_algorithm(decoder),
            encryption_algorithm=EncryptionAlgorithm.from_code(decoder.decode_uint8()),
            signature_algorithm=decode_algorithm(decoder),
        )

    @classmethod
    def from_json(cls, data: Any) -> Self:  # noqa: ANN401 (any JSON value)
        reader = Reader(data, "encryption")
        return cls(
            encryption_algorithm=reader.enum(
                "encryption_algorithm",
                EncryptionAlgorithm,
                EncryptionAlgorithm.PLAINTEXT,
            ),
            public_key_id=reader.string("public_key_id"),
            encryption_key=reader.blob("encryption_key"),
            hmac_secret=reader.blob("hmac_secret"),
            signature=reader.blob("signature"),
            sealing_algorithm=reader.optional_enum(
                "sealing_algorithm", EncryptionAlgorithm
            ),
            signature_algorithm=reader.optional_enum(
                "signature_algorithm", EncryptionAlgorithm
            ),
        )

    def to_json(self) -> JSONObject:
        return {
            "encryption_algorithm": str(self.encryption_algorithm),
            **compact(
                public_key_id=self.public_key_id,
                encryption_key=encode_blob(self.encryption_key),
                hmac_secret=encode_blob(self.hmac_secret),
                signature=encode_blob(self.signature),
                sealing_algorithm=self.sealing_algorithm,
                signature_algorithm=self.signature_algorithm,
            ),
        }


@dataclass(frozen=True)
class Compression:
    """
    How the documents of a collection are compressed, and the compression level.
    """

    algorithm: CompressionAlgorithm = CompressionAlgorithm.NONE
    level: int = 0

    def to_msgp(self) -> dict[str, Any]:
        # The level is an int64 in Go.
        return {
            "algorithm": self.algorithm.code,
            **compact(level=Signed(self.level)),
        }

    @classmethod
    def from_msgp(cls, data: Any) -> Self:  # noqa: ANN401 (any msgpack value)
        reader = MsgpReader(data, "compression")
        return cls(
            algorithm=reader.code("algorithm", CompressionAlgorithm),
            level=reader.integer("level"),
        )

    def encode_lani(self, encoder: Encoder) -> None:
        encode_enum(encoder, self.algorithm)
        encoder.encode_int64(self.level)

    @classmethod
    def decode_lani(cls, decoder: Decoder) -> Self:
        return cls(
            algorithm=CompressionAlgorithm.from_code(decoder.decode_uint8()),
            level=decoder.decode_int64(),
        )

    @classmethod
    def from_json(cls, data: Any) -> Self:  # noqa: ANN401 (any JSON value)
        reader = Reader(data, "compression")
        return cls(
            algorithm=reader.enum(
                "algorithm", CompressionAlgorithm, CompressionAlgorithm.NONE
            ),
            level=reader.integer("level"),
        )

    def to_json(self) -> JSONObject:
        return {"algorithm": str(self.algorithm), **compact(level=self.level)}


##########################################################################
## Indexes
##########################################################################


@dataclass(frozen=True)
class Field:
    """
    A field of the documents that an index is computed from: its path (nested fields
    are separated by dots, such as "address.country"), the type its values are
    indexed as, and for the reference of a foreign key, the ID of its collection.
    """

    name: str
    type: FieldType = FieldType.UNKNOWN
    collection: str | None = None

    def to_msgp(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "type": self.type.code,
            "collection": msgp_ulid(self.collection),
        }

    @classmethod
    def from_msgp(cls, data: Any) -> Self:  # noqa: ANN401 (any msgpack value)
        reader = MsgpReader(data, "field")
        return cls(
            name=reader.string("name"),
            type=reader.code("type", FieldType),
            collection=reader.ulid("collection"),
        )

    def encode_lani(self, encoder: Encoder) -> None:
        encoder.encode_string(self.name)
        encode_enum(encoder, self.type)
        encode_ulid(encoder, self.collection)

    @classmethod
    def decode_lani(cls, decoder: Decoder) -> Self:
        return cls(
            name=decoder.decode_string(),
            type=FieldType.from_code(decoder.decode_uint8()),
            collection=decode_ulid(decoder),
        )

    @classmethod
    def from_json(cls, data: Any) -> Self:  # noqa: ANN401 (any JSON value)
        reader = Reader(data, "field")
        return cls(
            name=reader.string("name"),
            type=reader.enum("type", FieldType, FieldType.UNKNOWN),
            collection=reader.ulid("collection"),
        )

    def to_json(self) -> JSONObject:
        return {
            "name": self.name,
            "type": str(self.type),
            **compact(collection=self.collection),
        }


@dataclass(frozen=True)
class Index:
    """
    An index of a collection: its ID, its name, its type, the field it is computed
    from, and for a foreign key, the field in another collection that it refers to.
    """

    name: str
    type: IndexType = IndexType.UNKNOWN
    field: Field | None = None
    ref: Field | None = None
    id: str | None = None

    def to_msgp(self) -> dict[str, Any]:
        return {
            "id": msgp_ulid(self.id),
            "name": self.name,
            "type": self.type.code,
            "field": self.field.to_msgp() if self.field else None,
            "ref": self.ref.to_msgp() if self.ref else None,
        }

    @classmethod
    def from_msgp(cls, data: Any) -> Self:  # noqa: ANN401 (any msgpack value)
        reader = MsgpReader(data, "index")
        return cls(
            name=reader.string("name"),
            type=reader.code("type", IndexType),
            field=reader.object("field", Field.from_msgp),
            ref=reader.object("ref", Field.from_msgp),
            id=reader.ulid("id"),
        )

    def encode_lani(self, encoder: Encoder) -> None:
        encode_ulid(encoder, self.id)
        encoder.encode_string(self.name)
        encode_enum(encoder, self.type)
        encoder.encode_struct(self.field)
        encoder.encode_struct(self.ref)

    @classmethod
    def decode_lani(cls, decoder: Decoder) -> Self:
        return cls(
            id=decode_ulid(decoder),
            name=decoder.decode_string(),
            type=IndexType.from_code(decoder.decode_uint8()),
            field=decoder.decode_struct(Field),
            ref=decoder.decode_struct(Field),
        )

    @classmethod
    def from_json(cls, data: Any) -> Self:  # noqa: ANN401 (any JSON value)
        reader = Reader(data, "index")
        return cls(
            name=reader.string("name"),
            type=reader.enum("type", IndexType, IndexType.UNKNOWN),
            field=reader.object("field", Field.from_json),
            ref=reader.object("ref", Field.from_json),
            id=reader.ulid("id"),
        )

    def to_json(self) -> JSONObject:
        return {
            "name": self.name,
            "type": str(self.type),
            **compact(
                field=self.field.to_json() if self.field else None,
                ref=self.ref.to_json() if self.ref else None,
                id=self.id,
            ),
        }


##########################################################################
## Collections
##########################################################################


@dataclass(frozen=True)
class Collection:
    """
    The metadata of a collection. A new collection needs only a name, which may
    contain letters, digits, underscores, and dashes; the replica assigns its ID and
    version::

        honu.Collection("ducks")

    The name of a collection cannot be changed once it is created.
    """

    name: str = ""
    id: str | None = None
    version: Version | None = None
    owner: str | None = None
    group: str | None = None
    permissions: int = 0
    acl: tuple[AccessControl, ...] = ()
    write_regions: tuple[str, ...] = ()
    publisher: Publisher | None = None
    schema: SchemaVersion | None = None
    encryption: Encryption | None = None
    compression: Compression | None = None
    flags: int = 0
    indexes: tuple[Index, ...] = ()
    created: Timestamp | None = None
    modified: Timestamp | None = None

    def __str__(self) -> str:
        return self.name or self.id or ""

    def to_msgp(self) -> dict[str, Any]:
        return {
            "id": msgp_ulid(self.id),
            "name": self.name,
            "version": self.version.to_msgp() if self.version else None,
            "owner": msgp_ulid(self.owner),
            "group": msgp_ulid(self.group),
            **compact(
                permissions=self.permissions,
                acl=[acl.to_msgp() for acl in self.acl],
                write_regions=[region_code(name) for name in self.write_regions],
                publisher=self.publisher.to_msgp() if self.publisher else None,
                schema=self.schema.to_msgp() if self.schema else None,
                encryption=self.encryption.to_msgp() if self.encryption else None,
                compression=self.compression.to_msgp() if self.compression else None,
                flags=self.flags,
                indexes=[index.to_msgp() for index in self.indexes],
                created=msgp_time(self.created),
                modified=msgp_time(self.modified),
            ),
        }

    @classmethod
    def from_msgp(cls, data: Any) -> Self:  # noqa: ANN401 (any msgpack value)
        reader = MsgpReader(data, "collection")
        return cls(
            name=reader.string("name"),
            id=reader.ulid("id"),
            version=reader.object("version", Version.from_msgp),
            owner=reader.ulid("owner"),
            group=reader.ulid("group"),
            permissions=reader.integer("permissions"),
            acl=reader.objects("acl", AccessControl.from_msgp),
            write_regions=reader.regions("write_regions"),
            publisher=reader.object("publisher", Publisher.from_msgp),
            schema=reader.object("schema", SchemaVersion.from_msgp),
            encryption=reader.object("encryption", Encryption.from_msgp),
            compression=reader.object("compression", Compression.from_msgp),
            flags=reader.integer("flags"),
            indexes=reader.objects("indexes", Index.from_msgp),
            created=reader.time("created"),
            modified=reader.time("modified"),
        )

    def encode_lani(self, encoder: Encoder) -> None:
        """
        Encodes the collection in lani. Its schema comes after its publisher, unlike
        the schema of object metadata.
        """
        encode_ulid(encoder, self.id)
        encoder.encode_string(self.name)
        encoder.encode_struct(self.version)
        encode_ulid(encoder, self.owner)
        encode_ulid(encoder, self.group)
        encoder.encode_uint8(self.permissions)
        encoder.encode_struct_list(self.acl)
        encode_regions(encoder, self.write_regions)
        encoder.encode_struct(self.publisher)
        encoder.encode_struct(self.schema)
        encoder.encode_struct(self.encryption)
        encoder.encode_struct(self.compression)
        encoder.encode_uint8(self.flags)
        encoder.encode_struct_list(self.indexes)
        encoder.encode_time(self.created)
        encoder.encode_time(self.modified)

    @classmethod
    def decode_lani(cls, decoder: Decoder) -> Self:
        return cls(
            id=decode_ulid(decoder),
            name=decoder.decode_string(),
            version=decoder.decode_struct(Version),
            owner=decode_ulid(decoder),
            group=decode_ulid(decoder),
            permissions=decoder.decode_uint8(),
            acl=decode_list(decoder, AccessControl),
            write_regions=decode_regions(decoder),
            publisher=decoder.decode_struct(Publisher),
            schema=decoder.decode_struct(SchemaVersion),
            encryption=decoder.decode_struct(Encryption),
            compression=decoder.decode_struct(Compression),
            flags=decoder.decode_uint8(),
            indexes=decode_list(decoder, Index),
            created=decoder.decode_time(),
            modified=decoder.decode_time(),
        )

    @classmethod
    def from_json(cls, data: Any) -> Self:  # noqa: ANN401 (any JSON value)
        reader = Reader(data, "collection")
        return cls(
            name=reader.string("name"),
            id=reader.ulid("id"),
            version=reader.object("version", Version.from_json),
            owner=reader.ulid("owner"),
            group=reader.ulid("group"),
            permissions=reader.integer("permissions"),
            acl=reader.objects("acl", AccessControl.from_json),
            write_regions=reader.regions("write_regions"),
            publisher=reader.object("publisher", Publisher.from_json),
            schema=reader.object("schema", SchemaVersion.from_json),
            encryption=reader.object("encryption", Encryption.from_json),
            compression=reader.object("compression", Compression.from_json),
            flags=reader.integer("flags"),
            indexes=reader.objects("indexes", Index.from_json),
            created=reader.time("created"),
            modified=reader.time("modified"),
        )

    def to_json(self) -> JSONObject:
        return compact(
            id=self.id,
            name=self.name,
            version=self.version.to_json() if self.version else None,
            owner=self.owner,
            group=self.group,
            permissions=self.permissions,
            acl=[acl.to_json() for acl in self.acl],
            write_regions=encode_region_names(self.write_regions),
            publisher=self.publisher.to_json() if self.publisher else None,
            schema=self.schema.to_json() if self.schema else None,
            encryption=self.encryption.to_json() if self.encryption else None,
            compression=self.compression.to_json() if self.compression else None,
            flags=self.flags,
            indexes=[index.to_json() for index in self.indexes],
            created=encode_time(self.created),
            modified=encode_time(self.modified),
        )


##########################################################################
## Databases
##########################################################################


@dataclass(frozen=True)
class Database:
    """
    The metadata of a database: a named set of collections that a replica stores and
    manages apart from its other databases. A new database needs only a name, which
    follows the rules of collection names; the replica assigns its ID and version::

        honu.Database("reef")

    Names are case-insensitive, and the replica stores a name in its canonical form,
    so a database created as ``Reef`` is named ``reef``. The name ``honu`` is
    reserved for the system database.

    The encryption and compression are the defaults of the database's new collections
    that do not set their own.
    """

    name: str = ""
    id: str | None = None
    version: Version | None = None
    owner: str | None = None
    group: str | None = None
    permissions: int = 0
    acl: tuple[AccessControl, ...] = ()
    write_regions: tuple[str, ...] = ()
    encryption: Encryption | None = None
    compression: Compression | None = None
    flags: int = 0
    created: Timestamp | None = None
    modified: Timestamp | None = None

    def __str__(self) -> str:
        return self.name or self.id or ""

    def to_msgp(self) -> dict[str, Any]:
        return {
            "id": msgp_ulid(self.id),
            "name": self.name,
            "version": self.version.to_msgp() if self.version else None,
            "owner": msgp_ulid(self.owner),
            "group": msgp_ulid(self.group),
            **compact(
                permissions=self.permissions,
                acl=[acl.to_msgp() for acl in self.acl],
                write_regions=[region_code(name) for name in self.write_regions],
                encryption=self.encryption.to_msgp() if self.encryption else None,
                compression=self.compression.to_msgp() if self.compression else None,
                flags=self.flags,
                created=msgp_time(self.created),
                modified=msgp_time(self.modified),
            ),
        }

    @classmethod
    def from_msgp(cls, data: Any) -> Self:  # noqa: ANN401 (any msgpack value)
        reader = MsgpReader(data, "database")
        return cls(
            name=reader.string("name"),
            id=reader.ulid("id"),
            version=reader.object("version", Version.from_msgp),
            owner=reader.ulid("owner"),
            group=reader.ulid("group"),
            permissions=reader.integer("permissions"),
            acl=reader.objects("acl", AccessControl.from_msgp),
            write_regions=reader.regions("write_regions"),
            encryption=reader.object("encryption", Encryption.from_msgp),
            compression=reader.object("compression", Compression.from_msgp),
            flags=reader.integer("flags"),
            created=reader.time("created"),
            modified=reader.time("modified"),
        )

    def encode_lani(self, encoder: Encoder) -> None:
        """
        Encodes the database in lani: the fields of a collection, in the same order,
        without the publisher, the schema, and the indexes.
        """
        encode_ulid(encoder, self.id)
        encoder.encode_string(self.name)
        encoder.encode_struct(self.version)
        encode_ulid(encoder, self.owner)
        encode_ulid(encoder, self.group)
        encoder.encode_uint8(self.permissions)
        encoder.encode_struct_list(self.acl)
        encode_regions(encoder, self.write_regions)
        encoder.encode_struct(self.encryption)
        encoder.encode_struct(self.compression)
        encoder.encode_uint8(self.flags)
        encoder.encode_time(self.created)
        encoder.encode_time(self.modified)

    @classmethod
    def decode_lani(cls, decoder: Decoder) -> Self:
        return cls(
            id=decode_ulid(decoder),
            name=decoder.decode_string(),
            version=decoder.decode_struct(Version),
            owner=decode_ulid(decoder),
            group=decode_ulid(decoder),
            permissions=decoder.decode_uint8(),
            acl=decode_list(decoder, AccessControl),
            write_regions=decode_regions(decoder),
            encryption=decoder.decode_struct(Encryption),
            compression=decoder.decode_struct(Compression),
            flags=decoder.decode_uint8(),
            created=decoder.decode_time(),
            modified=decoder.decode_time(),
        )

    @classmethod
    def from_json(cls, data: Any) -> Self:  # noqa: ANN401 (any JSON value)
        reader = Reader(data, "database")
        return cls(
            name=reader.string("name"),
            id=reader.ulid("id"),
            version=reader.object("version", Version.from_json),
            owner=reader.ulid("owner"),
            group=reader.ulid("group"),
            permissions=reader.integer("permissions"),
            acl=reader.objects("acl", AccessControl.from_json),
            write_regions=reader.regions("write_regions"),
            encryption=reader.object("encryption", Encryption.from_json),
            compression=reader.object("compression", Compression.from_json),
            flags=reader.integer("flags"),
            created=reader.time("created"),
            modified=reader.time("modified"),
        )

    def to_json(self) -> JSONObject:
        return compact(
            id=self.id,
            name=self.name,
            version=self.version.to_json() if self.version else None,
            owner=self.owner,
            group=self.group,
            permissions=self.permissions,
            acl=[acl.to_json() for acl in self.acl],
            write_regions=encode_region_names(self.write_regions),
            encryption=self.encryption.to_json() if self.encryption else None,
            compression=self.compression.to_json() if self.compression else None,
            flags=self.flags,
            created=encode_time(self.created),
            modified=encode_time(self.modified),
        )


##########################################################################
## Objects
##########################################################################


@dataclass(frozen=True)
class Metadata:
    """
    The metadata of a version of an object: the IDs of the object and its collection,
    the version, the schema and MIME type of the document, and who may access it. The
    replica assigns the IDs (unless the object ID is given when the object is
    created), the version, and the times.

    A deleted object's latest version is a tombstone, which keeps only the IDs, the
    owner and group, and the times; ``is_tombstone`` and ``is_destroyed`` report it.
    """

    object_id: str | None = None
    collection_id: str | None = None
    version: Version | None = None
    schema: SchemaVersion | None = None
    mime: str = ""
    owner: str | None = None
    group: str | None = None
    permissions: int = 0
    acl: tuple[AccessControl, ...] = ()
    write_regions: tuple[str, ...] = ()
    publisher: Publisher | None = None
    encryption: Encryption | None = None
    compression: Compression | None = None
    flags: int = 0
    created: Timestamp | None = None
    modified: Timestamp | None = None

    @property
    def is_tombstone(self) -> bool:
        """
        True if the version marks the object as deleted, including when it was
        destroyed.
        """
        return self.version is not None and self.version.tombstone

    @property
    def is_destroyed(self) -> bool:
        """
        True if the version marks the object as destroyed: a tombstone written when
        the object's earlier versions were removed.
        """
        version = self.version
        return version is not None and version.tombstone and version.destroyed

    def encode_lani(self, encoder: Encoder) -> None:
        """
        Encodes the object metadata in lani. Its schema comes before its MIME type,
        unlike the schema of a collection.
        """
        encode_ulid(encoder, self.object_id)
        encode_ulid(encoder, self.collection_id)
        encoder.encode_struct(self.version)
        encoder.encode_struct(self.schema)
        encoder.encode_string(self.mime)
        encode_ulid(encoder, self.owner)
        encode_ulid(encoder, self.group)
        encoder.encode_uint8(self.permissions)
        encoder.encode_struct_list(self.acl)
        encode_regions(encoder, self.write_regions)
        encoder.encode_struct(self.publisher)
        encoder.encode_struct(self.encryption)
        encoder.encode_struct(self.compression)
        encoder.encode_uint8(self.flags)
        encoder.encode_time(self.created)
        encoder.encode_time(self.modified)

    @classmethod
    def decode_lani(cls, decoder: Decoder) -> Self:
        return cls(
            object_id=decode_ulid(decoder),
            collection_id=decode_ulid(decoder),
            version=decoder.decode_struct(Version),
            schema=decoder.decode_struct(SchemaVersion),
            mime=decoder.decode_string(),
            owner=decode_ulid(decoder),
            group=decode_ulid(decoder),
            permissions=decoder.decode_uint8(),
            acl=decode_list(decoder, AccessControl),
            write_regions=decode_regions(decoder),
            publisher=decoder.decode_struct(Publisher),
            encryption=decoder.decode_struct(Encryption),
            compression=decoder.decode_struct(Compression),
            flags=decoder.decode_uint8(),
            created=decoder.decode_time(),
            modified=decoder.decode_time(),
        )

    @classmethod
    def from_json(cls, data: Any) -> Self:  # noqa: ANN401 (any JSON value)
        reader = Reader(data, "metadata")
        return cls(
            object_id=reader.ulid("oid"),
            collection_id=reader.ulid("collection"),
            version=reader.object("version", Version.from_json),
            schema=reader.object("schema", SchemaVersion.from_json),
            mime=reader.string("mime"),
            owner=reader.ulid("owner"),
            group=reader.ulid("group"),
            permissions=reader.integer("permissions"),
            acl=reader.objects("acl", AccessControl.from_json),
            write_regions=reader.regions("write_regions"),
            publisher=reader.object("publisher", Publisher.from_json),
            encryption=reader.object("encryption", Encryption.from_json),
            compression=reader.object("compression", Compression.from_json),
            flags=reader.integer("flags"),
            created=reader.time("created"),
            modified=reader.time("modified"),
        )

    @classmethod
    def from_headers(cls, headers: Mapping[str, str], tombstone: bool = False) -> Self:
        """
        Returns the metadata that a replica sends as the headers of a reply to a
        retrieve, or raises InvalidReply. The headers hold only part of the metadata:

        - The object ID (Honu-Object-ID) and the version's scalar (ETag), which are
          required.
        - The MIME type (Content-Type), the schema (Honu-Schema), the owner and group
          (Honu-Owner and Honu-Group), and when the object was created
          (Honu-Created), if they are set.
        - When the version was written (Last-Modified), to the second.

        The other fields, including the collection ID, are not set. The headers'
        names are case-insensitive if they are an httpx.Headers, as in a reply.

        With tombstone, the headers are those of a 410 reply for a deleted object,
        and describe its tombstone: the version is a tombstone, and the Content-Type
        is that of the error, not a MIME type. The headers do not tell whether the
        object was destroyed, so is_destroyed is False.
        """
        reader = HeaderReader(headers)
        etag = reader.string("ETag", required=True)
        schema = reader.string(HEADER_SCHEMA)
        return cls(
            object_id=reader.ulid(HEADER_OBJECT_ID, required=True),
            version=Version(scalar=Scalar.parse_etag(etag), tombstone=tombstone),
            schema=SchemaVersion.parse_header(schema) if schema else None,
            mime="" if tombstone else reader.string("Content-Type"),
            owner=reader.ulid(HEADER_OWNER),
            group=reader.ulid(HEADER_GROUP),
            created=reader.time(HEADER_CREATED),
            modified=reader.http_date("Last-Modified"),
        )

    def to_json(self) -> JSONObject:
        return compact(
            oid=self.object_id,
            collection=self.collection_id,
            version=self.version.to_json() if self.version else None,
            schema=self.schema.to_json() if self.schema else None,
            mime=self.mime,
            owner=self.owner,
            group=self.group,
            permissions=self.permissions,
            acl=[acl.to_json() for acl in self.acl],
            write_regions=encode_region_names(self.write_regions),
            publisher=self.publisher.to_json() if self.publisher else None,
            encryption=self.encryption.to_json() if self.encryption else None,
            compression=self.compression.to_json() if self.compression else None,
            flags=self.flags,
            created=encode_time(self.created),
            modified=encode_time(self.modified),
        )


##########################################################################
## JSON helpers
##########################################################################


class Reader:
    """
    Reads the fields of a JSON object, raising InvalidReply, which names the type and
    the field, if a field has the wrong type. A missing or null field has its zero
    value unless it is required.
    """

    def __init__(self, data: Any, name: str) -> None:  # noqa: ANN401 (any JSON value)
        if not isinstance(data, Mapping):
            raise invalid(f"{name} must be an object")
        self.data: Mapping[str, Any] = data
        self.name = name

    def value(self, key: str, required: bool = False) -> Any:  # noqa: ANN401
        value = self.data.get(key)
        if value is None and required:
            raise self.error(key, "is required")
        return value

    def error(self, key: str, issue: str) -> InvalidReply:
        return invalid(f"{self.name}.{key} {issue}")

    def string(self, key: str, required: bool = False) -> str:
        value = self.value(key, required)
        if value is None:
            return ""
        if not isinstance(value, str):
            raise self.error(key, "must be a string")
        return value

    def strings(self, key: str) -> tuple[str, ...]:
        values = self.array(key)
        if not all(isinstance(value, str) for value in values):
            raise self.error(key, "must be a list of strings")
        return tuple(values)

    def region(self, key: str) -> str:
        """
        Returns the name of a region, which is "" for region 0.
        """
        return decode_region_name(self.string(key))

    def regions(self, key: str) -> tuple[str, ...]:
        return tuple(decode_region_name(name) for name in self.strings(key))

    def integer(self, key: str) -> int:
        value = self.value(key)
        if value is None:
            return 0
        # bool is a subclass of int, but true is not a number in JSON.
        if not isinstance(value, int) or isinstance(value, bool):
            raise self.error(key, "must be an integer")
        return value

    def boolean(self, key: str) -> bool:
        value = self.value(key)
        if value is None:
            return False
        if not isinstance(value, bool):
            raise self.error(key, "must be a boolean")
        return value

    def ulid(self, key: str) -> str | None:
        value = self.string(key)
        if value in ("", ZERO_ULID):
            return None
        if len(value) != ULID_LENGTH:
            raise self.error(key, "must be a ULID of 26 characters")
        return value

    def time(self, key: str) -> Timestamp | None:
        value = self.string(key)
        if not value or value.startswith(ZERO_TIME_PREFIX):
            return None
        try:
            return Timestamp.parse(value)
        except LaniUnrepresentableTime:
            pass

        # Other ISO 8601 forms, such as a time without a zone, which is UTC, lose
        # the digits after microseconds.
        try:
            parsed = datetime.fromisoformat(value)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
            return Timestamp.from_datetime(parsed)
        except (ValueError, LaniUnrepresentableTime) as err:
            raise self.error(key, "must be an RFC 3339 time") from err

    def blob(self, key: str) -> bytes:
        value = self.string(key)
        try:
            return base64.b64decode(value, validate=True)
        except binascii.Error as err:
            raise self.error(key, "must be base64") from err

    def enum[E: StrEnum](self, key: str, cls: type[E], default: E) -> E:
        return self.optional_enum(key, cls) or default

    def optional_enum[E: StrEnum](self, key: str, cls: type[E]) -> E | None:
        value = self.string(key)
        if not value:
            return None
        try:
            return cls(value.upper())
        except ValueError as err:
            raise self.error(key, f"is not a known value: {value!r}") from err

    def object[T](self, key: str, cls: Callable[[Any], T]) -> T | None:
        value = self.value(key)
        return None if value is None else cls(value)

    def objects[T](self, key: str, cls: Callable[[Any], T]) -> tuple[T, ...]:
        return tuple(cls(value) for value in self.array(key))

    def array(self, key: str) -> list[Any]:
        value = self.value(key)
        if value is None:
            return []
        if not isinstance(value, list):
            raise self.error(key, "must be a list")
        return value


class MsgpReader(Reader):
    """
    Reads the fields of a map decoded from msgpack by honu.msgp.unpack, in which
    times are already Timestamps (None for Go's zero time), and ULIDs, regions,
    enumerations, and byte slices are in their binary forms.
    """

    def time(self, key: str) -> Timestamp | None:
        value = self.value(key)
        if value is not None and not isinstance(value, Timestamp):
            raise self.error(key, "must be a time")
        return value

    def blob(self, key: str) -> bytes:
        value = self.value(key)
        if value is None:
            return b""
        if not isinstance(value, bytes):
            raise self.error(key, "must be binary")
        return value

    def ulid(self, key: str) -> str | None:
        value = self.blob(key)
        if not value:
            return None
        if len(value) != 16:
            raise self.error(key, "must be a ULID of 16 bytes")
        ulid = ulid_from_bytes(value)
        return None if ulid == ZERO_ULID else ulid

    def ip(self, key: str) -> str:
        try:
            return decode_ip(self.blob(key))
        except LaniInvalidIPAddress as err:
            raise self.error(key, "must be an IP address of 4 or 16 bytes") from err

    def region(self, key: str) -> str:
        return region_name(self.integer(key))

    def regions(self, key: str) -> tuple[str, ...]:
        values = self.array(key)
        if not all(type(value) is int for value in values):
            raise self.error(key, "must be a list of region codes")
        return tuple(region_name(value) for value in values)

    def code[E: LaniEnum](self, key: str, cls: type[E]) -> E:
        """
        Returns the member of an enumeration with the code in the field, which is 0
        if the field is missing.
        """
        try:
            return cls.from_code(self.integer(key))
        except LaniUnknownCode as err:
            raise self.error(key, "is not a known value") from err

    def optional_code[E: LaniEnum](self, key: str, cls: type[E]) -> E | None:
        return self.code(key, cls) if self.integer(key) else None

    def objects[T](self, key: str, cls: Callable[[Any], T]) -> tuple[T, ...]:
        # Go writes a nil item as nil, which is left out, as it is in lani.
        return tuple(cls(value) for value in self.array(key) if value is not None)


class HeaderReader:
    """
    Reads the headers of a reply, raising InvalidReply, which names the header, if a
    header is not valid. A missing or empty header is not set unless it is required.
    """

    def __init__(self, headers: Mapping[str, str]) -> None:
        self.headers = headers

    def error(self, key: str, issue: str) -> InvalidReply:
        return invalid(f"the {key} header {issue}")

    def string(self, key: str, required: bool = False) -> str:
        value = self.headers.get(key, "").strip()
        if not value and required:
            raise self.error(key, "is required")
        return value

    def ulid(self, key: str, required: bool = False) -> str | None:
        value = self.string(key, required)
        if value in ("", ZERO_ULID):
            return None
        if len(value) != ULID_LENGTH:
            raise self.error(key, "must be a ULID of 26 characters")
        return value

    def time(self, key: str) -> Timestamp | None:
        # An RFC 3339 time, read as Reader.time reads the times of JSON replies.
        value = self.string(key)
        try:
            return Reader({key: value}, "headers").time(key)
        except InvalidReply as err:
            raise self.error(key, "must be an RFC 3339 time") from err

    def http_date(self, key: str) -> Timestamp | None:
        value = self.string(key)
        if not value:
            return None
        try:
            parsed = parsedate_to_datetime(value)
        except (TypeError, ValueError) as err:
            raise self.error(key, "must be an HTTP date") from err
        return Timestamp.from_datetime(
            parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
        )


def invalid(issue: str) -> InvalidReply:
    """
    Returns the InvalidReply error for an issue with the reply.
    """
    return InvalidReply(f"{InvalidReply.default_message}: {issue}")


def compact(**fields: object) -> JSONObject:
    """
    Returns the fields that are set: not None, empty, zero, or false, as Go leaves out
    its omitempty fields.
    """
    return {
        key: value
        for key, value in fields.items()
        if value not in (None, "", 0, False, [], {})
    }


def decode_region_name(name: str) -> str:
    """
    Returns the name of a region from JSON. Go writes region 0 as "unknown", which
    is "" here, as it is when it is decoded from lani or msgpack.
    """
    return "" if name == UNKNOWN_REGION else name


def encode_region_names(names: Iterable[str]) -> list[str]:
    """
    Returns a list of region names for JSON, with region 0 as "unknown", since Go
    rejects an empty name.
    """
    return [name or UNKNOWN_REGION for name in names]


def encode_time(value: Timestamp | None) -> str | None:
    """
    Returns a time in RFC 3339 format in UTC, with its nanoseconds.
    """
    return None if value is None else str(value)


##########################################################################
## Lani fields
##########################################################################


def encode_ulid(encoder: Encoder, value: str | None) -> None:
    """
    Encodes a ULID that may not be set; an unset ULID is the zero ULID.
    """
    encoder.encode_ulid(value or ZERO_ULID)


def decode_ulid(decoder: Decoder) -> str | None:
    """
    Decodes a ULID that may not be set; the zero ULID is None.
    """
    value = decoder.decode_ulid()
    return None if value == ZERO_ULID else value


def encode_enum(encoder: Encoder, value: LaniEnum | None) -> None:
    """
    Encodes an enumeration as its uint8 code; an unset value is code 0.
    """
    encoder.encode_uint8(value.code if value is not None else 0)


def decode_algorithm(decoder: Decoder) -> EncryptionAlgorithm | None:
    """
    Decodes an optional encryption algorithm, which is None for PLAINTEXT.
    """
    code = decoder.decode_uint8()
    return EncryptionAlgorithm.from_code(code) if code else None


def encode_regions(encoder: Encoder, regions: Iterable[str]) -> None:
    """
    Encodes a list of regions as their count followed by each region's code.
    """
    codes = [region_code(region) for region in regions]
    encoder.encode_uvarint(len(codes))
    for code in codes:
        encoder.encode_uint32(code)


def decode_regions(decoder: Decoder) -> tuple[str, ...]:
    """
    Decodes a list of regions, as encode_regions encodes it.
    """
    offset = decoder.offset
    try:
        count = decoder.decode_uvarint()
        # Each region takes at least one byte, which bounds the loop.
        if count > decoder.remaining:
            raise LaniTruncated()
        return tuple(region_name(decoder.decode_uint32()) for _ in range(count))
    except Exception:
        decoder.offset = offset
        raise


def decode_list[T: Decodable](decoder: Decoder, kind: type[T]) -> tuple[T, ...]:
    """
    Decodes a list of nested structs, leaving out nil items, which the models have
    no way to hold.
    """
    return tuple(item for item in decoder.decode_struct_list(kind) if item is not None)


def encode_ip(value: str) -> bytes:
    """
    Returns the bytes of an IP address: 4 for IPv4, 16 for IPv6, or none if it is
    empty. Raises LaniInvalidIPAddress if it is not an IP address.
    """
    if not value:
        return b""
    try:
        return ipaddress.ip_address(value).packed
    except ValueError:
        raise LaniInvalidIPAddress(f"{value!r} is not an IP address") from None


def decode_ip(data: bytes) -> str:
    """
    Returns an IP address from its 4 or 16 bytes, or "" for none. An IPv4 address
    in IPv6 form is written as IPv4, as Go writes it. Raises LaniInvalidIPAddress
    for any other length.
    """
    if not data:
        return ""
    if len(data) not in (4, 16):
        raise LaniInvalidIPAddress(
            f"a lani IP address is 4 or 16 bytes, not {len(data)}"
        )
    address = ipaddress.ip_address(data)
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        return str(address.ipv4_mapped)
    return str(address)


def encode_blob(value: bytes) -> str:
    """
    Returns bytes in base64, as Go encodes a byte slice in JSON.
    """
    return base64.b64encode(value).decode("ascii")
