"""
Build the requests that the client sends and handle the replies it receives, without
doing any I/O, so that the blocking and the asyncio clients share them (as in
pkg/client/client.go and negotiate.go of rotationalio/honu).

Content negotiation follows the Go client: each request body is sent in the client's
format if the value can be encoded in it, and each reply is accepted in the client's
format if its type can be decoded from it, with JSON as the fallback that every value
supports. The format argument chooses lani (the default), msgpack, or JSON (see
DEFAULT_FORMAT). Object metadata has no msgpack encoding, so it is JSON when the
format is msgpack.
"""

import json
import random

from typing import Any, Self, cast
from dataclasses import dataclass
from collections.abc import Mapping, Callable, Iterable, Iterator

import httpx

from .api import Decodable, StatusReply, StreamStatus
from .dsn import DSN, quoted
from .lani import Decodable as LaniDecodable
from .lani import Encodable as LaniEncodable
from .lani import FrameReader, decode, marshal, unmarshal
from .msgp import pack, unpack
from .ulid import new_ulid
from .objects import Object, ObjectState
from .metadata import Scalar, Metadata
from .exceptions import (
    JSON,
    LANI,
    MSGPACK,
    Deleted,
    InvalidETag,
    NotModified,
    InvalidReply,
    InvalidFormat,
    InvalidRequest,
    InvalidTimeout,
    UnexpectedContentType,
    error_from_reply,
    error_from_status,
)

__all__ = [
    "DEFAULT_FORMAT",
    "FORMAT_NAMES",
    "IfNoneMatch",
    "backoff",
    "build_request",
    "check_reply",
    "check_stream",
    "check_stream_status",
    "decode_format",
    "decode_object",
    "decode_object_state",
    "decode_reply",
    "decode_status",
    "encode_format",
    "if_none_match_headers",
    "parse_format",
    "read_list",
    "read_reply",
    "request_timeout",
    "user_agent",
]

# The languages that the client accepts error messages in.
ACCEPT_LANGUAGE = "en-US,en"

# The header that identifies a request in the logs of the client and the server.
REQUEST_ID_HEADER = "X-Request-ID"

# The schedule of retries in wait_for_ready, the defaults of the Go client's backoff
# (go.rtnl.ai/x/backoff): the first wait is half a second, and each wait is 1.5 times
# longer than the last, up to a minute, varied at random by up to half.
BACKOFF_INITIAL_INTERVAL = 0.5
BACKOFF_MULTIPLIER = 1.5
BACKOFF_RANDOMIZATION = 0.5
BACKOFF_MAX_INTERVAL = 60.0

# How long wait_for_ready waits for a replica by default, in seconds, as in Go.
WAIT_FOR_READY_TIMEOUT = 300.0

# The path of the status endpoint.
STATUS_PATH = "/v1/status"

# The format that the client sends and accepts unless the format argument chooses
# another: lani, which every API type supports, with JSON as the fallback.
DEFAULT_FORMAT = LANI

# The formats that the client can send and receive, by name and by media type.
FORMAT_NAMES = {
    "lani": LANI,
    "msgpack": MSGPACK,
    "json": JSON,
    LANI: LANI,
    MSGPACK: MSGPACK,
    JSON: JSON,
}

# The entity tags that a conditional retrieve accepts: one version or wildcard, or
# several of them. A string is an unquoted PID.VID version, or "*".
type IfNoneMatch = Scalar | str | Iterable[Scalar | str]


def user_agent() -> str:
    """
    Returns the User-Agent of the client, with the version of pyhonu, such as
    "HonuDB Python Client/0.1.0".
    """
    # Imported here because the package imports this module before it is complete.
    from . import __version__

    return f"HonuDB Python Client/{__version__}"


def request_timeout(dsn: DSN, timeout: float | None) -> float | None:
    """
    Returns the timeout of each request in seconds, or None for no timeout: the
    timeout argument of the client if it is given, where 0 means no timeout, and
    otherwise the timeout of the DSN, which has none by default. A negative timeout
    raises InvalidTimeout.
    """
    if timeout is None:
        return dsn.timeout
    if not timeout >= 0:  # also rejects NaN
        raise InvalidTimeout()
    return timeout or None


def parse_format(value: str) -> str:
    """
    Returns the media type of a format: "lani", "msgpack", or "json", or the media
    type itself, ignoring case and surrounding spaces. Raises InvalidFormat for any
    other value.
    """
    key = value.strip().lower()
    try:
        return FORMAT_NAMES[key]
    except KeyError:
        raise InvalidFormat(
            f"{InvalidFormat.default_message}: {quoted(value)}"
        ) from None


def if_none_match_headers(value: IfNoneMatch | None) -> dict[str, str]:
    """
    Returns the If-None-Match header of a conditional retrieve, or no header if the
    value is None or an empty iterable. A Scalar is quoted as a strong entity tag; a
    string must be an unquoted PID.VID version, which is quoted the same way, or the
    wildcard "*". Several tags are sent as a comma-separated list. An invalid string
    raises InvalidETag before a request is sent.
    """
    if value is None:
        return {}

    tags = [value] if isinstance(value, (Scalar, str)) else list(value)
    etags: list[str] = []
    for tag in tags:
        if isinstance(tag, Scalar):
            etags.append(tag.etag())
        elif tag == "*":
            etags.append(tag)
        else:
            try:
                etags.append(Scalar.parse(tag).etag())
            except InvalidReply:
                message = f"{InvalidETag.default_message}: {quoted(tag)}"
                raise InvalidETag(message) from None

    return {"If-None-Match": ", ".join(etags)} if etags else {}


def encode_format(data: object, format: str = DEFAULT_FORMAT) -> str:
    """
    Returns the media type to send a value in: the client's format if the value can be
    encoded in it, and JSON otherwise, which every value supports.
    """
    if format == LANI and hasattr(data, "encode_lani"):
        return LANI
    if format == MSGPACK and hasattr(data, "to_msgp"):
        return MSGPACK
    return JSON


def decode_format(reply: type | None, format: str = DEFAULT_FORMAT) -> str:
    """
    Returns the media type to accept a reply in: the client's format if the reply type
    can be decoded from it, and JSON otherwise. A request without a reply (None)
    accepts the client's format, so that an error reply is sent in it.
    """
    if reply is None:
        return format
    if format == LANI and hasattr(reply, "decode_lani"):
        return LANI
    if format == MSGPACK and hasattr(reply, "from_msgp"):
        return MSGPACK
    return JSON


def build_request(
    endpoint: httpx.URL | str,
    method: str,
    path: str,
    *,
    data: object = None,
    document: bytes | None = None,
    mime: str = "",
    params: Mapping[str, str] | None = None,
    headers: Mapping[str, str] | None = None,
    reply: type[Decodable] | None = None,
    request_id: str | None = None,
    format: str = DEFAULT_FORMAT,
) -> httpx.Request:
    """
    Returns a request to the path at the endpoint, with the headers of the Go client:
    the User-Agent, the format the reply is accepted in, the accepted language, the
    Content-Type of the body, and the request ID, which is a new ULID unless one is
    given. The extra headers are added to these.

    The body is either the data (if it is not None) encoded in the client's format,
    or a document sent as it is, whose Content-Type is its MIME type. A document
    without a MIME type is sent without a Content-Type, which the replica rejects.
    """
    if data is not None and document is not None:
        raise InvalidRequest(
            f"{InvalidRequest.default_message}: a request has data or a document"
        )

    request_headers = {
        "User-Agent": user_agent(),
        "Accept": decode_format(reply, format),
        "Accept-Language": ACCEPT_LANGUAGE,
        REQUEST_ID_HEADER: request_id or new_ulid(),
        **(headers or {}),
    }

    content = None
    if data is not None:
        content_type = encode_format(data, format)
        content = encode(content_type, data)
        request_headers["Content-Type"] = content_type
    elif document is not None:
        content = document
        if mime:
            request_headers["Content-Type"] = mime

    url = httpx.URL(endpoint).join(path)
    return httpx.Request(
        method, url, params=params, headers=request_headers, content=content
    )


def encode(media_type: str, data: object) -> bytes:
    """
    Encodes a value as the body of a request in the media type: a lani frame,
    msgpack, or JSON, using the value's to_json if it has one.
    """
    if media_type == LANI:
        return marshal(cast(LaniEncodable, data))
    if media_type == MSGPACK:
        return pack(cast(Any, data).to_msgp())
    if hasattr(data, "to_json"):
        data = cast(Any, data).to_json()
    return json.dumps(data, separators=(",", ":")).encode("utf-8")


def check_reply(response: httpx.Response) -> None:
    """
    Raises NotModified for a 304 reply to a conditional retrieve, without decoding
    its empty body. Any other reply whose status code is not 2xx raises its APIError,
    with the message and details of the server's error reply (see error_from_reply),
    and for 410 the tombstone that its headers describe. The body must have been read.
    """
    if response.status_code == 304:
        raise NotModified()
    if not response.is_success:
        error = error_from_reply(
            response.status_code,
            response.content,
            response.headers.get("Content-Type"),
        )
        if isinstance(error, Deleted):
            error.tombstone = read_tombstone(response.headers)
        raise error


def check_stream(response: httpx.Response) -> None:
    """
    Raises the APIError of a reply to a stream request whose status code is not 2xx
    (see check_reply), and UnexpectedContentType if the reply is not lani, the only
    format the client reads streams in. The body of a reply that is not 2xx must have
    been read.
    """
    check_reply(response)
    content_type = response.headers.get("Content-Type", "")
    if media_type(content_type) != LANI:
        raise UnexpectedContentType(
            f"{UnexpectedContentType.default_message}: {quoted(content_type)}"
        )


def check_stream_status(status: StreamStatus) -> None:
    """
    Raises the APIError of a stream that the replica ended early: its status frame
    has the status code and the message of the error that ended it (see
    error_from_status). A 2xx status means that every object was sent.
    """
    if not 200 <= status.code < 300:
        raise error_from_status(status.code, status.message)


def read_tombstone(headers: httpx.Headers) -> Metadata | None:
    """
    Returns the tombstone that the headers of a 410 reply describe, or None if they
    do not describe one (they have no ETag) or are not valid, so that the Deleted
    error is raised either way.
    """
    if "ETag" not in headers:
        return None
    try:
        return Metadata.from_headers(headers, tombstone=True)
    except InvalidReply:
        return None


def decode_reply[D: Decodable](response: httpx.Response, reply: type[D]) -> D:
    """
    Decodes the body of a reply into the reply type, in the format of its
    Content-Type. As in the Go client, a reply without a Content-Type is decoded as
    JSON. Raises UnexpectedContentType if the reply is in a format that the type
    cannot be decoded from, and InvalidReply if the body cannot be decoded.
    """
    content_type = response.headers.get("Content-Type", "")
    format = media_type(content_type)
    if format == LANI:
        if not hasattr(reply, "decode_lani"):
            raise UnexpectedContentType(
                f"{UnexpectedContentType.default_message}: {quoted(content_type)}"
            )
        try:
            return cast(
                D, unmarshal(response.content, cast(type[LaniDecodable], reply))
            )
        except ValueError as err:
            # Every lani decoding error is a LaniError, which is a ValueError.
            raise InvalidReply(f"{InvalidReply.default_message}: {err}") from err

    if format == MSGPACK and hasattr(reply, "from_msgp"):
        return cast(D, cast(Any, reply).from_msgp(unpack(response.content)))

    if format != JSON:
        raise UnexpectedContentType(
            f"{UnexpectedContentType.default_message}: {quoted(content_type)}"
        )

    try:
        data: Any = json.loads(response.content)
    except ValueError as err:
        # Malformed JSON and text that is not UTF-8 both raise ValueError.
        raise InvalidReply(f"{InvalidReply.default_message}: {err}") from err
    return reply.from_json(data)


def read_reply[D: Decodable](response: httpx.Response, reply: type[D]) -> D:
    """
    Returns the reply decoded into the reply type, after raising the APIError of a
    reply whose status code is not 2xx (see check_reply and decode_reply).
    """
    check_reply(response)
    return decode_reply(response, reply)


def read_list[D: Decodable](response: httpx.Response, item: type[D]) -> list[D]:
    """
    Returns a list reply, such as the list of collections, decoded into a list of the
    item type, after raising the APIError of a reply whose status code is not 2xx. As
    in the Go client, a list is an array in JSON and msgpack, and a sequence of frames
    in lani, one per item. Raises UnexpectedContentType if the reply is in another
    format, and InvalidReply if the body cannot be decoded.
    """
    check_reply(response)
    content_type = response.headers.get("Content-Type", "")
    format = media_type(content_type)
    if format == LANI:
        if not hasattr(item, "decode_lani"):
            raise UnexpectedContentType(
                f"{UnexpectedContentType.default_message}: {quoted(content_type)}"
            )
        return decode_lani_list(response.content, item)
    if format == MSGPACK and hasattr(item, "from_msgp"):
        return decode_msgp_list(response.content, item)
    if format != JSON:
        raise UnexpectedContentType(
            f"{UnexpectedContentType.default_message}: {quoted(content_type)}"
        )
    return decode_reply(response, ListReply).decode(item)


def decode_lani_list[D: Decodable](content: bytes, item: type[D]) -> list[D]:
    """
    Returns the items of a lani list reply: a frame for each item, read until the end
    of the body. An empty body is an empty list. Raises InvalidReply if the body ends
    inside a frame or an item cannot be decoded.
    """
    reader = FrameReader()
    reader.feed(content)
    kind = cast(type[LaniDecodable], item)
    try:
        items = [decode(frame, kind) for frame in reader]
        reader.close()
    except ValueError as err:
        # Every lani decoding error is a LaniError, which is a ValueError.
        raise InvalidReply(f"{InvalidReply.default_message}: {err}") from err
    return cast(list[D], items)


def decode_msgp_list[D: Decodable](content: bytes, item: type[D]) -> list[D]:
    """
    Returns the items of a msgpack list reply, an array of the items. Raises
    InvalidReply if the body is not an array or an item cannot be decoded.
    """
    values = unpack(content)
    if not isinstance(values, list):
        raise InvalidReply(f"{InvalidReply.default_message}: expected a list")
    return [cast(D, cast(Any, item).from_msgp(value)) for value in values]


@dataclass(frozen=True)
class ListReply:
    """
    The JSON array of a list reply, before its items are decoded.
    """

    items: list[Any]

    @classmethod
    def from_json(cls, data: Any) -> Self:  # noqa: ANN401 (any JSON value)
        if not isinstance(data, list):
            raise InvalidReply(f"{InvalidReply.default_message}: expected a list")
        return cls(items=data)

    def decode[D: Decodable](self, item: type[D]) -> list[D]:
        return [item.from_json(value) for value in self.items]


def decode_status(response: httpx.Response) -> StatusReply:
    """
    Decodes the reply to a status request. As in the Go client, a replica in
    maintenance mode replies with its status and 503 Service Unavailable, so both 200
    and 503 are decoded as a status reply; any other status code raises its APIError.
    """
    if response.status_code not in (200, 503):
        check_reply(response)
    return decode_reply(response, StatusReply)


def decode_object(response: httpx.Response) -> Object:
    """
    Returns the object in the reply to a retrieve: the body is the document, and the
    headers hold part of its metadata (see Metadata.from_headers). Raises the
    APIError of a reply whose status code is not 2xx, and InvalidReply if the
    headers are not valid.
    """
    check_reply(response)
    return Object(
        metadata=Metadata.from_headers(response.headers), data=response.content
    )


def decode_object_state(response: httpx.Response) -> ObjectState:
    """
    Returns the state of an object from the reply to a HEAD request, as in the Go
    client: 200 is a live object, 410 is a deleted (or destroyed) object, and 404 is
    an object that was never stored, or a collection that does not exist. Any other
    status code raises its APIError, with the standard text for the code, since a
    reply to HEAD has no body.
    """
    match response.status_code:
        case 200:
            return ObjectState.LIVE
        case 410:
            return ObjectState.DELETED
        case 404:
            return ObjectState.NOT_FOUND
        case status_code:
            raise error_from_reply(status_code, b"", None)


def media_type(content_type: str) -> str:
    """
    Returns the media type of a Content-Type in lower case, without parameters such as
    the charset, or JSON if the Content-Type is blank.
    """
    media = content_type.split(";", 1)[0].strip().lower()
    return media or JSON


def backoff(rand: Callable[[], float] = random.random) -> Iterator[float]:
    """
    Yields the number of seconds to wait before each retry, without end, following the
    backoff schedule of the Go client (see BACKOFF_INITIAL_INTERVAL). The waits are
    chosen at random with rand, which returns a number between 0 and 1.
    """
    interval = BACKOFF_INITIAL_INTERVAL
    while True:
        delta = BACKOFF_RANDOMIZATION * interval
        yield interval - delta + rand() * 2 * delta
        interval = min(interval * BACKOFF_MULTIPLIER, BACKOFF_MAX_INTERVAL)
