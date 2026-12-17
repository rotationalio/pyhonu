"""
The types that the client sends to and receives from the v1 API of a Honu replica, as
defined in pkg/api/v1 of rotationalio/honu.

Each reply type decodes itself from JSON with ``from_json``, which is how the client's
content negotiation knows that it can be read from a JSON reply (see honu.request).
"""

from typing import Any, Self, Protocol
from dataclasses import dataclass
from collections.abc import Mapping

from .exceptions import InvalidReply

__all__ = ["CountReply", "Decodable", "StatusReply"]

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

        count = data.get("count")
        # bool is a subclass of int, but true is not a number in JSON.
        if not isinstance(count, int) or isinstance(count, bool) or count < 0:
            raise InvalidReply(
                f"{InvalidReply.default_message}: count must be a non-negative integer"
            )
        return cls(count=count)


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
