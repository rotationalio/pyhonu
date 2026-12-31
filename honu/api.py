"""
The types that the client sends to and receives from the v1 API of a Honu replica, as
defined in pkg/api/v1 of rotationalio/honu.

Each reply type decodes itself from JSON with ``from_json``, encodes and decodes
itself in lani with ``encode_lani`` and ``decode_lani``, and in msgpack with
``to_msgp`` and ``from_msgp`` (see honu.msgp). The client's content negotiation (see
honu.request) uses those methods to choose the format of each request and reply: lani
by default, and JSON for a type that does not support the client's format.
"""

from typing import Any, Self, Protocol
from dataclasses import field, dataclass
from collections.abc import Mapping

from .lani import Decoder, Encoder, Timestamp
from .msgp import Signed, encode_timestamp
from .exceptions import ErrorDetail, InvalidReply

__all__ = [
    "AuthenticateReply",
    "AuthenticateRequest",
    "CountReply",
    "Decodable",
    "Reply",
    "RestoreRequest",
    "StatusReply",
    "StreamStatus",
]

# The headers of object requests and replies (pkg/api/v1 of rotationalio/honu).
HEADER_OBJECT_ID = "Honu-Object-ID"
HEADER_SCHEMA = "Honu-Schema"
HEADER_OWNER = "Honu-Owner"
HEADER_GROUP = "Honu-Group"
HEADER_CREATED = "Honu-Created"
HEADER_DESTROY = "Honu-Destroy"


class Decodable(Protocol):
    """
    A reply type that can be decoded from the JSON body of a reply.
    """

    @classmethod
    def from_json(cls, data: Any) -> Self:  # noqa: ANN401 (any JSON value)
        """
        Returns the reply decoded from a JSON value, or raises InvalidReply if the
        value is not a valid reply of this type.
        """
        ...


@dataclass(frozen=True)
class StatusReply:
    """
    The status of a replica, from ``GET /v1/status``. The status is "ok" when the
    replica is serving requests and "maintenance" when it is in maintenance mode.
    """

    status: str
    uptime: str = ""
    version: str = ""

    @classmethod
    def from_json(cls, data: Any) -> Self:  # noqa: ANN401 (any JSON value)
        if not isinstance(data, Mapping):
            raise InvalidReply(f"{InvalidReply.default_message}: expected an object")

        return cls(
            status=json_string(data, "status", required=True),
            uptime=json_string(data, "uptime"),
            version=json_string(data, "version"),
        )

    def to_msgp(self) -> dict[str, Any]:
        data: dict[str, Any] = {"status": self.status}
        if self.uptime:
            data["uptime"] = self.uptime
        if self.version:
            data["version"] = self.version
        return data

    @classmethod
    def from_msgp(cls, data: Any) -> Self:  # noqa: ANN401 (any msgpack value)
        return cls.from_json(data)

    def encode_lani(self, encoder: Encoder) -> None:
        encoder.encode_string(self.status)
        encoder.encode_string(self.uptime)
        encoder.encode_string(self.version)

    @classmethod
    def decode_lani(cls, decoder: Decoder) -> Self:
        return cls(
            status=decoder.decode_string(),
            uptime=decoder.decode_string(),
            version=decoder.decode_string(),
        )


@dataclass(frozen=True)
class AuthenticateRequest:
    """
    The body of ``POST /v1/authenticate`` and ``POST /v1/db/{db}/authenticate``: the
    username of a user and the password that the user authenticates with. The
    password is left out of the repr.
    """

    username: str
    password: str = field(repr=False)

    @classmethod
    def from_json(cls, data: Any) -> Self:  # noqa: ANN401 (any JSON value)
        # Imported here because honu.metadata imports this module.
        from .metadata import Reader

        reader = Reader(data, "authentication request")
        return cls(
            username=reader.string("username", required=True),
            password=reader.string("password", required=True),
        )

    def to_json(self) -> dict[str, Any]:
        return {"username": self.username, "password": self.password}

    def to_msgp(self) -> dict[str, Any]:
        return self.to_json()

    @classmethod
    def from_msgp(cls, data: Any) -> Self:  # noqa: ANN401 (any msgpack value)
        return cls.from_json(data)

    def encode_lani(self, encoder: Encoder) -> None:
        encoder.encode_string(self.username)
        encoder.encode_string(self.password)

    @classmethod
    def decode_lani(cls, decoder: Decoder) -> Self:
        return cls(
            username=decoder.decode_string(),
            password=decoder.decode_string(),
        )


@dataclass(frozen=True)
class AuthenticateReply:
    """
    The token that a replica issues to a user that authenticated, and the time that
    the replica stops accepting it (None for Go's zero time). The token is left out
    of the repr.
    """

    token: str = field(repr=False)
    expires: Timestamp | None = None

    @classmethod
    def from_json(cls, data: Any) -> Self:  # noqa: ANN401 (any JSON value)
        # Imported here because honu.metadata imports this module.
        from .metadata import Reader

        reader = Reader(data, "authentication reply")
        return cls(
            token=reader.string("token", required=True),
            expires=reader.time("expires"),
        )

    def to_msgp(self) -> dict[str, Any]:
        return {"token": self.token, "expires": encode_timestamp(self.expires)}

    @classmethod
    def from_msgp(cls, data: Any) -> Self:  # noqa: ANN401 (any msgpack value)
        # Imported here because honu.metadata imports this module.
        from .metadata import MsgpReader

        reader = MsgpReader(data, "authentication reply")
        return cls(
            token=reader.string("token", required=True),
            expires=reader.time("expires"),
        )

    def encode_lani(self, encoder: Encoder) -> None:
        encoder.encode_string(self.token)
        encoder.encode_time(self.expires)

    @classmethod
    def decode_lani(cls, decoder: Decoder) -> Self:
        return cls(
            token=decoder.decode_string(),
            expires=decoder.decode_time(),
        )


@dataclass(frozen=True)
class CountReply:
    """
    The number of live objects in a collection, from
    ``GET /v1/db/{db}/clct/{clct}/count``; deleted objects are not counted.
    """

    count: int

    @classmethod
    def from_json(cls, data: Any) -> Self:  # noqa: ANN401 (any JSON value)
        if not isinstance(data, Mapping):
            raise InvalidReply(f"{InvalidReply.default_message}: expected an object")

        return cls(count=json_integer(data, "count", required=True))

    def to_msgp(self) -> dict[str, Any]:
        return {"count": self.count}

    @classmethod
    def from_msgp(cls, data: Any) -> Self:  # noqa: ANN401 (any msgpack value)
        return cls.from_json(data)

    def encode_lani(self, encoder: Encoder) -> None:
        encoder.encode_uint64(self.count)

    @classmethod
    def decode_lani(cls, decoder: Decoder) -> Self:
        return cls(count=decoder.decode_uint64())


@dataclass(frozen=True)
class Reply:
    """
    The body of a reply that has no other content, such as an error: whether the
    request succeeded, the error message, and the details of the fields of the
    request that were not valid.
    """

    success: bool = False
    error: str = ""
    errors: tuple[ErrorDetail, ...] = ()

    @classmethod
    def from_json(cls, data: Any) -> Self:  # noqa: ANN401 (any JSON value)
        if not isinstance(data, Mapping):
            raise InvalidReply(f"{InvalidReply.default_message}: expected an object")

        success = data.get("success", False)
        if not isinstance(success, bool):
            raise InvalidReply(
                f"{InvalidReply.default_message}: success must be a boolean"
            )

        errors = data.get("errors")
        if errors is None:
            errors = []
        if not isinstance(errors, list):
            raise InvalidReply(f"{InvalidReply.default_message}: errors must be a list")

        details: list[ErrorDetail] = []
        for detail in errors:
            if not isinstance(detail, Mapping):
                raise InvalidReply(
                    f"{InvalidReply.default_message}: each error must be an object"
                )
            details.append(
                ErrorDetail(
                    field=json_string(detail, "field"),
                    error=json_string(detail, "error"),
                )
            )

        return cls(
            success=success,
            error=json_string(data, "error"),
            errors=tuple(details),
        )

    def to_msgp(self) -> dict[str, Any]:
        data: dict[str, Any] = {"success": self.success}
        if self.error:
            data["error"] = self.error
        if self.errors:
            data["errors"] = [detail.to_msgp() for detail in self.errors]
        return data

    @classmethod
    def from_msgp(cls, data: Any) -> Self:  # noqa: ANN401 (any msgpack value)
        # Go writes a nil detail as nil, which is skipped, as it is in lani.
        if isinstance(data, Mapping) and isinstance(data.get("errors"), list):
            errors = [detail for detail in data["errors"] if detail is not None]
            data = {**data, "errors": errors}
        return cls.from_json(data)

    def encode_lani(self, encoder: Encoder) -> None:
        encoder.encode_bool(self.success)
        encoder.encode_string(self.error)
        encoder.encode_struct_list(self.errors)

    @classmethod
    def decode_lani(cls, decoder: Decoder) -> Self:
        success = decoder.decode_bool()
        error = decoder.decode_string()
        details = decoder.decode_struct_list(ErrorDetail)
        return cls(
            success=success,
            error=error,
            errors=tuple(detail for detail in details if detail is not None),
        )


@dataclass(frozen=True)
class RestoreRequest:
    """
    The body of a request to restore an earlier version of an object: the version's
    scalar as "pid.vid", such as "8.12".
    """

    version: str

    @classmethod
    def from_json(cls, data: Any) -> Self:  # noqa: ANN401 (any JSON value)
        if not isinstance(data, Mapping):
            raise InvalidReply(f"{InvalidReply.default_message}: expected an object")
        return cls(version=json_string(data, "version", required=True))

    def to_json(self) -> dict[str, Any]:
        return {"version": self.version}

    def to_msgp(self) -> dict[str, Any]:
        return self.to_json()

    @classmethod
    def from_msgp(cls, data: Any) -> Self:  # noqa: ANN401 (any msgpack value)
        return cls.from_json(data)

    def encode_lani(self, encoder: Encoder) -> None:
        encoder.encode_string(self.version)

    @classmethod
    def decode_lani(cls, decoder: Decoder) -> Self:
        return cls(version=decoder.decode_string())


@dataclass(frozen=True)
class StreamStatus:
    """
    The last frame of a stream of objects or versions: the HTTP status code, which
    is 200 if every object was sent or the status of the error that ended the stream
    early, an error message, and the number of objects that were sent.
    """

    code: int
    message: str = ""
    count: int = 0

    @property
    def complete(self) -> bool:
        """
        True if the stream sent every object, rather than ending early on an error.
        """
        return self.code == 200

    @classmethod
    def from_json(cls, data: Any) -> Self:  # noqa: ANN401 (any JSON value)
        if not isinstance(data, Mapping):
            raise InvalidReply(f"{InvalidReply.default_message}: expected an object")
        return cls(
            code=json_integer(data, "code", required=True),
            message=json_string(data, "message"),
            count=json_integer(data, "count"),
        )

    def to_msgp(self) -> dict[str, Any]:
        # The code is an int in Go, and the count a uint64.
        data: dict[str, Any] = {"code": Signed(self.code)}
        if self.message:
            data["message"] = self.message
        data["count"] = self.count
        return data

    @classmethod
    def from_msgp(cls, data: Any) -> Self:  # noqa: ANN401 (any msgpack value)
        return cls.from_json(data)

    def encode_lani(self, encoder: Encoder) -> None:
        encoder.encode_uint32(self.code)
        encoder.encode_string(self.message)
        encoder.encode_uint64(self.count)

    @classmethod
    def decode_lani(cls, decoder: Decoder) -> Self:
        return cls(
            code=decoder.decode_uint32(),
            message=decoder.decode_string(),
            count=decoder.decode_uint64(),
        )


def json_string(data: Mapping[str, Any], key: str, required: bool = False) -> str:
    """
    Returns the string value of a field of a JSON object, or an empty string if the
    field is missing (or null) and not required.
    """
    value = data.get(key)
    if value is None and not required:
        return ""
    if not isinstance(value, str):
        raise InvalidReply(f"{InvalidReply.default_message}: {key} must be a string")
    return value


def json_integer(data: Mapping[str, Any], key: str, required: bool = False) -> int:
    """
    Returns the non-negative integer value of a field of a JSON object, or 0 if the
    field is missing (or null) and not required.
    """
    value = data.get(key)
    if value is None and not required:
        return 0
    # bool is a subclass of int, but true is not a number in JSON.
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise InvalidReply(
            f"{InvalidReply.default_message}: {key} must be a non-negative integer"
        )
    return value
