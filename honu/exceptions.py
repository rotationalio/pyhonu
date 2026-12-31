"""
Exceptions raised by the honu client.

Every exception subclasses HonuError, so ``except honu.HonuError`` catches anything the
client raises. Configuration errors (a bad DSN or TLS settings) and invalid names also
subclass ValueError, and the not found errors also subclass LookupError.

A reply from the server that is not 2xx raises an APIError, or the subclass for its
status code, so callers can tell not found (404), deleted (410), already exists (409),
version mismatch (412), and service unavailable (503) apart. The messages and the
``[code] message`` format match the Go client in rotationalio/honu (pkg/client).
"""

import json

from http import HTTPStatus
from typing import TYPE_CHECKING, Self
from dataclasses import dataclass
from collections.abc import Iterable

import httpx
import msgpack

if TYPE_CHECKING:
    # Imported for type checking only: the lani package imports this module, so
    # this module must not import lani when it is loaded.
    from .lani import Decoder, Encoder
    from .metadata import Metadata

__all__ = [
    "AlreadyExists",
    "APIError",
    "CertificateConflict",
    "CertificateKeyPair",
    "ClientClosed",
    "ConfigurationError",
    "Deleted",
    "EmptyName",
    "ErrorDetail",
    "HonuError",
    "InvalidCertificate",
    "InvalidDSN",
    "InvalidETag",
    "InvalidFormat",
    "InvalidMsgpack",
    "InvalidName",
    "InvalidReply",
    "InvalidRequest",
    "InvalidTimeout",
    "InvalidTLSMode",
    "IncompleteCredentials",
    "NotAuthenticated",
    "PermissionDenied",
    "MsgpackTrailingData",
    "MutualTLSCertificate",
    "NameCharacter",
    "NameDigitStart",
    "NoCACertificates",
    "NoDatabase",
    "NotFound",
    "NotModified",
    "NotMsgpack",
    "NotReady",
    "RequestFailed",
    "RequestTimeout",
    "ServiceUnavailable",
    "TLSDisabled",
    "TLSOptionsConflict",
    "UnencodableDocument",
    "UnexpectedContentType",
    "UnknownDriver",
    "VersionMismatch",
]


##########################################################################
## Base Exception
##########################################################################


class HonuError(Exception):
    """
    The base class of every exception raised by the honu client. Each subclass has a
    default message, which a different message passed to the exception replaces.
    """

    default_message: str = "the honu client encountered an error"

    def __init__(self, message: str | None = None) -> None:
        self.message = message if message is not None else self.default_message
        super().__init__(self.message)


##########################################################################
## Configuration Errors
##########################################################################


class ConfigurationError(HonuError, ValueError):
    """
    The client cannot be created because its DSN or keyword arguments are invalid.
    """

    default_message = "the client configuration is invalid"


class InvalidDSN(ConfigurationError):
    """
    The DSN cannot be parsed.
    """

    default_message = (
        "the dsn must be formatted as "
        "honu://[username[:password]@]host[:port][/db][?tlsmode=mode]"
    )


class UnknownDriver(InvalidDSN):
    """
    The DSN names a driver (as in honu+driver://) that the client does not support.
    """

    default_message = "the dsn specifies a driver that the client does not support"


class IncompleteCredentials(ConfigurationError):
    """
    A username was given without a password, or a password without a username.
    """

    default_message = "a username and a password must be given together"


class InvalidTLSMode(ConfigurationError):
    """
    The tlsmode is not one of disable, prefer, require, verify, or mutual.
    """

    default_message = (
        "tlsmode must be one of disable, prefer, require, verify, or mutual"
    )


class InvalidTimeout(ConfigurationError):
    """
    The timeout is not a duration, or it is negative.
    """

    default_message = "timeout must be a duration that is not negative, such as 30s"


class InvalidFormat(ConfigurationError):
    """
    The format of a client is not one that it can send and receive.
    """

    default_message = "format must be lani, msgpack, or json"


class TLSDisabled(ConfigurationError):
    """
    TLS settings were given with tlsmode=disable.
    """

    default_message = "TLS options cannot be used with tlsmode=disable"


class MutualTLSCertificate(ConfigurationError):
    """
    tlsmode=mutual was given without a client certificate.
    """

    default_message = "tlsmode=mutual requires a client certificate"


class CertificateKeyPair(ConfigurationError):
    """
    A client certificate was given without its key, or a key without its certificate.
    """

    default_message = "tlscert and tlskey must be set together"


class CertificateConflict(ConfigurationError):
    """
    A certificate chain and a separate client certificate and key were both given in
    the same place (the arguments, the DSN, or the environment).
    """

    default_message = "tlschain cannot be combined with tlscert and tlskey"


class NoCACertificates(ConfigurationError):
    """
    The CA bundle has no certificates in PEM format.
    """

    default_message = "the CA bundle has no PEM certificates"


class InvalidCertificate(ConfigurationError):
    """
    A certificate file is missing, cannot be read, or is not in the expected format.
    The message names the file.
    """

    default_message = "could not load the certificate files"


class TLSOptionsConflict(ConfigurationError):
    """
    TLS options were given that cannot be used together: an ssl_context with the
    certificate arguments or the DSN's certificate options, or a transport with any
    TLS option. The message names the options.
    """

    default_message = "the TLS options cannot be used together"


##########################################################################
## Name Errors
##########################################################################


class InvalidName(HonuError, ValueError):
    """
    A database, collection, or index name is not valid (see honu.names). The
    subclasses name the rule that the name breaks, with the Go messages of
    pkg/metadata/names.go.
    """

    default_message = (
        "identifier names must be alphanumeric or contain underscores and dashes"
    )


class EmptyName(InvalidName):
    """
    The name is empty.
    """

    default_message = "identifier names cannot be empty"


class NameCharacter(InvalidName):
    """
    The name has a character other than a letter, a digit, an underscore, or a dash.
    The message names the character and its position.
    """

    default_message = "identifier names cannot contain spaces or punctuation"


class NameDigitStart(InvalidName):
    """
    The name starts with a digit or a dash.
    """

    default_message = "identifier names cannot start with a digit"


##########################################################################
## Connection Errors
##########################################################################


class RequestFailed(HonuError):
    """
    The client could not send a request or read its reply, for example because the
    replica cannot be reached, the connection was closed, or the HTTP/2 protocol
    failed. The httpx exception that caused it is the error attribute (and the
    __cause__), so callers can inspect its detailed type, such as httpx.ConnectError.
    """

    default_message = "could not execute request"

    def __init__(
        self, message: str | None = None, *, error: httpx.TransportError | None = None
    ) -> None:
        self.error = error
        if message is None and error is not None:
            message = f"{self.default_message}: {str(error) or type(error).__name__}"
        super().__init__(message)

    @classmethod
    def from_error(cls, error: httpx.TransportError) -> "RequestFailed":
        """
        Returns the exception for an httpx error: RequestTimeout for a timeout, and
        RequestFailed for any other error.
        """
        if isinstance(error, httpx.TimeoutException):
            return RequestTimeout(error=error)
        return RequestFailed(error=error)


class RequestTimeout(RequestFailed, TimeoutError):
    """
    A request timed out while connecting, sending the request, or waiting for the
    reply. The error attribute is the httpx timeout, such as httpx.ReadTimeout.
    """

    default_message = "the request timed out"


class ClientClosed(HonuError, RuntimeError):
    """
    The client was used after it was closed.
    """

    default_message = "the client is closed"


class NoDatabase(HonuError, RuntimeError):
    """
    A collection was accessed with a client whose DSN names no database. The client
    can still manage databases.
    """

    default_message = (
        "the dsn must name a database to access its collections, objects, and indexes"
    )


class InvalidRequest(HonuError, ValueError):
    """
    The client cannot build a request from the arguments, for example an update of a
    collection that has neither an ID nor a name.
    """

    default_message = "the request is invalid"


class InvalidETag(InvalidRequest):
    """
    An entity tag for If-None-Match is not the wildcard or an unquoted version
    scalar in the form PID.VID.
    """

    default_message = (
        "an entity tag must be * or a version in the form PID.VID, such as 8.12"
    )


class NotReady(HonuError, TimeoutError):
    """
    The replica did not become ready before wait_for_ready gave up. The exception
    that the last attempt raised, such as RequestFailed or ServiceUnavailable, is its
    __cause__.
    """

    default_message = "the honu replica was not ready before the timeout"


##########################################################################
## Reply Errors
##########################################################################


class NotModified(HonuError):
    """
    The resource has not changed since the entity tag sent in If-None-Match (304).
    This is not an APIError: the reply is a successful conditional retrieve with no
    body to decode, so the caller keeps the copy it already has.
    """

    default_message = "the resource has not changed since the entity tag in IfNoneMatch"


class InvalidReply(HonuError, ValueError):
    """
    A successful reply from the server could not be decoded into the expected type,
    for example because its body is not valid JSON or is missing a field.
    """

    default_message = "could not decode the reply from the server"


class UnexpectedContentType(InvalidReply):
    """
    A successful reply from the server is in a format that the client cannot decode
    into the expected type.
    """

    default_message = (
        "the server replied with a content type that cannot be decoded into the reply"
    )


##########################################################################
## Document Errors
##########################################################################


class UnencodableDocument(HonuError, ValueError):
    """
    A value cannot be encoded as a msgpack document, such as one of an unsupported
    type or a datetime without a time zone.
    """

    default_message = "could not encode the document as msgpack"


class NotMsgpack(HonuError, ValueError):
    """
    The MIME type of an object is not msgpack, so its document is not decoded.
    """

    default_message = "the document of the object is not application/msgpack"


class InvalidMsgpack(HonuError, ValueError):
    """
    The msgpack document of an object cannot be decoded.
    """

    default_message = "could not decode the msgpack document"


class MsgpackTrailingData(InvalidMsgpack):
    """
    The msgpack document of an object has data after its value.
    """

    default_message = "the msgpack document has data after its value"


##########################################################################
## API Errors
##########################################################################


@dataclass(frozen=True)
class ErrorDetail:
    """
    One entry of the error details in a reply, such as a field that failed
    validation.
    """

    field: str
    error: str

    def to_msgp(self) -> dict[str, str]:
        return {"field": self.field, "error": self.error}

    def encode_lani(self, encoder: "Encoder") -> None:
        encoder.encode_string(self.field)
        encoder.encode_string(self.error)

    @classmethod
    def decode_lani(cls, decoder: "Decoder") -> Self:
        return cls(field=decoder.decode_string(), error=decoder.decode_string())


class APIError(HonuError):
    """
    The server replied with a status code that is not 2xx.

    The subclasses set the status code for the errors that callers commonly need to
    handle; any other status code raises an APIError with that code. If the reply
    has no error message, the message is the standard text for the status code.
    """

    status_code: int | None = None

    def __init__(
        self,
        message: str | None = None,
        *,
        status_code: int | None = None,
        details: Iterable[ErrorDetail] = (),
    ) -> None:
        if status_code is None:
            status_code = type(self).status_code
        if status_code is None:
            raise TypeError(f"{type(self).__name__} requires a status_code")

        self.status_code = status_code
        self.details = tuple(details)
        super().__init__(message or status_text(status_code))

    def __str__(self) -> str:
        return f"[{self.status_code}] {self.message}"


class NotAuthenticated(APIError):
    """
    The replica did not accept the request's credentials: the username or password is
    wrong, or the request has no valid token.
    """

    status_code = 401


class PermissionDenied(APIError):
    """
    The credentials are valid, but do not permit the request.
    """

    status_code = 403


class NotFound(APIError, LookupError):
    """
    The resource does not exist (404).
    """

    status_code = 404


class Deleted(NotFound):
    """
    The resource existed but has been deleted (410). ``except NotFound`` also catches
    this error; catch Deleted first to tell a deleted resource from one that was
    never stored.

    When an object is retrieved, the replica's reply describes its tombstone, the
    version that deleted it, which is the ``tombstone`` of the error::

        try:
            client.retrieve_object("ducks", object_id)
        except honu.Deleted as err:
            if err.tombstone is not None:
                print("deleted at", err.tombstone.modified)

    The tombstone is None when the reply does not describe one, as for an update.
    """

    status_code = 410

    # The metadata of the tombstone, from the headers of the reply (see
    # Metadata.from_headers), set by honu.request.check_reply.
    tombstone: "Metadata | None" = None


class AlreadyExists(APIError):
    """
    The resource cannot be created because it already exists (409).
    """

    status_code = 409


class VersionMismatch(APIError):
    """
    The resource was not changed because its version is not the expected version
    (412).
    """

    status_code = 412


class ServiceUnavailable(APIError):
    """
    The server cannot handle the request right now, for example because it is in
    maintenance mode (503).
    """

    status_code = 503


def status_text(status_code: int) -> str:
    """
    Returns the standard text for an HTTP status code, such as "Not Found" for 404,
    or "Unknown Status" for a code that has none.
    """
    try:
        return HTTPStatus(status_code).phrase
    except ValueError:
        return "Unknown Status"


##########################################################################
## Error Replies
##########################################################################

# The API errors that have their own class, by status code.
STATUS_ERRORS: dict[int, type[APIError]] = {
    cls.status_code: cls
    for cls in (
        NotAuthenticated,
        PermissionDenied,
        NotFound,
        Deleted,
        AlreadyExists,
        VersionMismatch,
        ServiceUnavailable,
    )
    if cls.status_code is not None
}

# The formats of error replies that the client can decode, by media type.
JSON = "application/json"
MSGPACK = "application/msgpack"
LANI = "application/honu+lani"
REPLY_FORMATS = frozenset((JSON, MSGPACK, LANI))


def error_from_reply(
    status_code: int, content: bytes, content_type: str | None
) -> APIError:
    """
    Returns the exception for a reply from the server that is not 2xx: the APIError
    subclass for its status code, or an APIError for any other code.

    The message and details come from the server's error reply, which has the fields
    ``success``, ``error``, and ``errors`` (a list of ``field`` and ``error`` pairs)
    in JSON, msgpack, or lani. As in the Go client, a reply without a Content-Type is
    read as JSON, and if the reply is empty, is in another format, cannot be decoded,
    or has no error message, the message is the standard text for the status code and
    the reply's details are ignored.
    """
    message, details = None, ()
    media_type = reply_format(content_type)
    if content and media_type is not None:
        message, details = parse_reply(content, media_type)
    return error_from_status(status_code, message, details)


def error_from_status(
    status_code: int, message: str | None, details: Iterable[ErrorDetail] = ()
) -> APIError:
    """
    Returns the APIError subclass for the status code, or an APIError for any other
    code, with the message and details. A missing or empty message is the standard
    text for the status code, and then the details are left out.
    """
    cls = STATUS_ERRORS.get(status_code, APIError)
    if not message:
        return cls(status_code=status_code)
    return cls(message, status_code=status_code, details=details)


def reply_format(content_type: str | None) -> str | None:
    """
    Returns the media type of a reply's Content-Type if the client can decode error
    replies in it (JSON, msgpack, or lani), or None if it cannot. As in the Go client, a
    missing or blank Content-Type is JSON, and parameters such as charset and the
    case of the media type are ignored.
    """
    if content_type is None or not content_type.strip():
        return JSON

    media_type = content_type.split(";", 1)[0].strip().lower()
    return media_type if media_type in REPLY_FORMATS else None


def parse_reply(
    content: bytes, media_type: str
) -> tuple[str | None, tuple[ErrorDetail, ...]]:
    """
    Returns the error message and the error details of an error reply in JSON,
    msgpack, or lani, or no message if the reply cannot be decoded or has no error
    message. Details that are not maps with a string field and error are skipped.
    """
    if media_type == LANI:
        return parse_lani_reply(content)

    try:
        if media_type == MSGPACK:
            reply = msgpack.unpackb(content, raw=False)
        else:
            reply = json.loads(content)
    except ValueError:
        # Malformed JSON or msgpack, and text that is not UTF-8, all raise ValueError.
        return None, ()

    if not isinstance(reply, dict):
        return None, ()

    message = reply.get("error")
    if not isinstance(message, str) or not message:
        return None, ()

    details: list[ErrorDetail] = []
    errors = reply.get("errors")
    if isinstance(errors, list):
        for detail in errors:
            if not isinstance(detail, dict):
                continue
            field, error = detail.get("field"), detail.get("error")
            if isinstance(field, str) and isinstance(error, str):
                details.append(ErrorDetail(field=field, error=error))

    return message, tuple(details)


def parse_lani_reply(content: bytes) -> tuple[str | None, tuple[ErrorDetail, ...]]:
    """
    Returns the error message and the error details of an error reply in lani, a
    frame of a Reply, or no message if the reply cannot be decoded or has no error
    message.
    """
    # Imported here: the lani package imports this module when it is loaded.
    from .api import Reply
    from .lani import unmarshal

    try:
        reply = unmarshal(content, Reply)
    except ValueError:
        # Every lani decoding error is a LaniError, which is a ValueError.
        return None, ()

    if not reply.error:
        return None, ()
    return reply.error, reply.errors
