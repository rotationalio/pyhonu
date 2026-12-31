"""
Test the exceptions raised by the honu client.
"""

import json

import httpx
import pytest
import msgpack

import honu

from honu.api import Reply
from honu.lani import marshal
from honu.exceptions import (
    JSON,
    LANI,
    MSGPACK,
    Deleted,
    APIError,
    NotFound,
    NotReady,
    EmptyName,
    HonuError,
    InvalidDSN,
    ErrorDetail,
    InvalidETag,
    InvalidName,
    NotModified,
    TLSDisabled,
    ClientClosed,
    InvalidReply,
    AlreadyExists,
    InvalidFormat,
    NameCharacter,
    RequestFailed,
    UnknownDriver,
    InvalidRequest,
    InvalidTimeout,
    InvalidTLSMode,
    NameDigitStart,
    RequestTimeout,
    VersionMismatch,
    NoCACertificates,
    NotAuthenticated,
    PermissionDenied,
    CertificateKeyPair,
    ConfigurationError,
    InvalidCertificate,
    ServiceUnavailable,
    TLSOptionsConflict,
    CertificateConflict,
    MutualTLSCertificate,
    IncompleteCredentials,
    UnexpectedContentType,
    status_text,
    reply_format,
    error_from_reply,
)

CONFIGURATION_ERRORS = [
    pytest.param(
        InvalidDSN,
        "the dsn must be formatted as "
        "honu://[username[:password]@]host[:port][/db][?tlsmode=mode]",
        id="invalid-dsn",
    ),
    pytest.param(
        UnknownDriver,
        "the dsn specifies a driver that the client does not support",
        id="unknown-driver",
    ),
    pytest.param(
        InvalidTLSMode,
        "tlsmode must be one of disable, prefer, require, verify, or mutual",
        id="invalid-tlsmode",
    ),
    pytest.param(
        InvalidTimeout,
        "timeout must be a duration that is not negative, such as 30s",
        id="invalid-timeout",
    ),
    pytest.param(
        InvalidFormat,
        "format must be lani, msgpack, or json",
        id="invalid-format",
    ),
    pytest.param(
        TLSDisabled,
        "TLS options cannot be used with tlsmode=disable",
        id="tls-disabled",
    ),
    pytest.param(
        MutualTLSCertificate,
        "tlsmode=mutual requires a client certificate",
        id="mutual-tls-certificate",
    ),
    pytest.param(
        CertificateKeyPair,
        "tlscert and tlskey must be set together",
        id="certificate-key-pair",
    ),
    pytest.param(
        CertificateConflict,
        "tlschain cannot be combined with tlscert and tlskey",
        id="certificate-conflict",
    ),
    pytest.param(
        NoCACertificates,
        "the CA bundle has no PEM certificates",
        id="no-ca-certificates",
    ),
    pytest.param(
        InvalidCertificate,
        "could not load the certificate files",
        id="invalid-certificate",
    ),
    pytest.param(
        TLSOptionsConflict,
        "the TLS options cannot be used together",
        id="tls-options-conflict",
    ),
    pytest.param(
        IncompleteCredentials,
        "a username and a password must be given together",
        id="incomplete-credentials",
    ),
]

API_ERRORS = [
    pytest.param(NotAuthenticated, 401, "Unauthorized", id="not-authenticated"),
    pytest.param(PermissionDenied, 403, "Forbidden", id="permission-denied"),
    pytest.param(NotFound, 404, "Not Found", id="not-found"),
    pytest.param(Deleted, 410, "Gone", id="deleted"),
    pytest.param(AlreadyExists, 409, "Conflict", id="already-exists"),
    pytest.param(VersionMismatch, 412, "Precondition Failed", id="version-mismatch"),
    pytest.param(
        ServiceUnavailable, 503, "Service Unavailable", id="service-unavailable"
    ),
]


def test_honu_error():
    err = HonuError()
    assert isinstance(err, Exception)
    assert str(err) == err.message == "the honu client encountered an error"
    assert str(HonuError("something broke")) == "something broke"


@pytest.mark.parametrize("cls,message", CONFIGURATION_ERRORS)
def test_configuration_errors(cls: type[ConfigurationError], message: str):
    """
    Configuration errors have the Go client's messages and can be caught as
    ConfigurationError, ValueError, or HonuError.
    """
    err = cls()
    assert isinstance(err, ConfigurationError)
    assert isinstance(err, ValueError)
    assert isinstance(err, HonuError)
    assert str(err) == err.message == message

    # A different message replaces the default message
    assert str(cls("custom message")) == "custom message"

    with pytest.raises(ValueError, match="custom message"):
        raise cls("custom message")


@pytest.mark.parametrize(
    "cls,message",
    [
        pytest.param(
            InvalidName,
            "identifier names must be alphanumeric or contain underscores and dashes",
            id="invalid-name",
        ),
        pytest.param(EmptyName, "identifier names cannot be empty", id="empty-name"),
        pytest.param(
            NameCharacter,
            "identifier names cannot contain spaces or punctuation",
            id="name-character",
        ),
        pytest.param(
            NameDigitStart,
            "identifier names cannot start with a digit",
            id="name-digit-start",
        ),
    ],
)
def test_name_errors(cls: type[InvalidName], message: str):
    """
    Name errors have the Go messages and can be caught as InvalidName, ValueError,
    or HonuError, but are not configuration errors: a name is also checked outside
    the DSN.
    """
    err = cls()
    assert isinstance(err, InvalidName)
    assert isinstance(err, ValueError)
    assert isinstance(err, HonuError)
    assert not isinstance(err, ConfigurationError)
    assert str(err) == err.message == message


@pytest.mark.parametrize(
    "cls,message",
    [
        pytest.param(
            InvalidReply, "could not decode the reply from the server", id="invalid"
        ),
        pytest.param(
            UnexpectedContentType,
            "the server replied with a content type that cannot be decoded into the "
            "reply",
            id="unexpected-content-type",
        ),
    ],
)
def test_reply_errors(cls: type[InvalidReply], message: str):
    """
    Reply errors can be caught as InvalidReply, ValueError, or HonuError, and the
    unexpected content type error has the Go client's message.
    """
    err = cls()
    assert isinstance(err, InvalidReply)
    assert isinstance(err, ValueError)
    assert isinstance(err, HonuError)
    assert str(err) == message


def test_request_failed():
    err = RequestFailed()
    assert isinstance(err, HonuError)
    assert str(err) == "could not execute request"
    assert err.error is None

    error = httpx.ConnectError("connection refused")
    err = RequestFailed(error=error)
    assert err.error is error
    assert str(err) == "could not execute request: connection refused"

    err = RequestFailed("custom message", error=error)
    assert str(err) == "custom message"
    assert err.error is error


@pytest.mark.parametrize(
    "error,cls",
    [
        pytest.param(httpx.ConnectError("refused"), RequestFailed, id="connect"),
        pytest.param(httpx.ReadError("reset"), RequestFailed, id="read"),
        pytest.param(httpx.RemoteProtocolError("eof"), RequestFailed, id="protocol"),
        pytest.param(httpx.ProxyError("proxy"), RequestFailed, id="proxy"),
        pytest.param(
            httpx.ConnectTimeout("slow"), RequestTimeout, id="connect-timeout"
        ),
        pytest.param(httpx.ReadTimeout("slow"), RequestTimeout, id="read-timeout"),
        pytest.param(httpx.WriteTimeout("slow"), RequestTimeout, id="write-timeout"),
        pytest.param(httpx.PoolTimeout("slow"), RequestTimeout, id="pool-timeout"),
    ],
)
def test_request_failed_from_error(
    error: httpx.TransportError, cls: type[RequestFailed]
):
    err = RequestFailed.from_error(error)
    assert type(err) is cls
    assert err.error is error


def test_request_timeout():
    err = RequestTimeout(error=httpx.ReadTimeout("timed out"))
    assert isinstance(err, RequestFailed)
    assert isinstance(err, TimeoutError)
    assert str(err) == "the request timed out: timed out"


def test_client_closed():
    err = ClientClosed()
    assert isinstance(err, HonuError)
    assert isinstance(err, RuntimeError)
    assert str(err) == "the client is closed"


def test_invalid_request():
    err = InvalidRequest()
    assert isinstance(err, HonuError)
    assert isinstance(err, ValueError)
    assert str(err) == "the request is invalid"


def test_invalid_etag():
    err = InvalidETag()
    assert isinstance(err, InvalidRequest)
    assert isinstance(err, ValueError)
    assert str(err) == (
        "an entity tag must be * or a version in the form PID.VID, such as 8.12"
    )


def test_not_modified():
    err = NotModified()
    assert isinstance(err, HonuError)
    assert not isinstance(err, APIError)
    assert str(err) == (
        "the resource has not changed since the entity tag in IfNoneMatch"
    )


def test_not_ready():
    err = NotReady()
    assert isinstance(err, HonuError)
    assert isinstance(err, TimeoutError)
    assert str(err) == "the honu replica was not ready before the timeout"


def test_unknown_driver_is_invalid_dsn():
    with pytest.raises(InvalidDSN):
        raise UnknownDriver()


@pytest.mark.parametrize("cls,status_code,text", API_ERRORS)
def test_api_errors(cls: type[APIError], status_code: int, text: str):
    """
    Each API error has its status code, and without a message from the server it
    uses the standard text for the code, formatted as in the Go client.
    """
    err = cls()
    assert isinstance(err, APIError)
    assert isinstance(err, HonuError)
    assert err.status_code == status_code
    assert err.message == text
    assert err.details == ()
    assert str(err) == f"[{status_code}] {text}"

    err = cls("object not found in collection")
    assert err.message == "object not found in collection"
    assert str(err) == f"[{status_code}] object not found in collection"


@pytest.mark.parametrize(
    "err,lookup",
    [
        pytest.param(NotFound(), True, id="not-found"),
        pytest.param(Deleted(), True, id="deleted"),
        pytest.param(AlreadyExists(), False, id="already-exists"),
        pytest.param(VersionMismatch(), False, id="version-mismatch"),
        pytest.param(ServiceUnavailable(), False, id="service-unavailable"),
        pytest.param(NotAuthenticated(), False, id="not-authenticated"),
        pytest.param(PermissionDenied(), False, id="permission-denied"),
    ],
)
def test_lookup_errors(err: APIError, lookup: bool):
    """
    Only the not found errors can be caught as LookupError.
    """
    assert isinstance(err, LookupError) is lookup


def test_lookup_error_message_is_not_quoted():
    """
    LookupError, unlike KeyError, does not quote the message.
    """
    assert str(NotFound("missing")) == "[404] missing"


def test_deleted_is_not_found():
    """
    except NotFound catches a deleted resource, and Deleted can be caught first to
    tell it apart.
    """
    with pytest.raises(NotFound) as excinfo:
        raise Deleted()
    assert isinstance(excinfo.value, Deleted)
    assert not isinstance(NotFound(), Deleted)


def test_api_error_status_code():
    """
    An APIError needs a status code, which a subclass can provide or a caller can
    pass, and the message defaults to the standard text for the code.
    """
    with pytest.raises(TypeError, match="APIError requires a status_code"):
        APIError()

    err = APIError(status_code=500)
    assert err.status_code == 500
    assert str(err) == "[500] Internal Server Error"

    err = APIError("bad things happened", status_code=400)
    assert str(err) == "[400] bad things happened"

    # A status code passed to a subclass replaces its status code
    assert NotFound(status_code=499).status_code == 499


def test_api_error_empty_message():
    """
    An empty message is replaced by the standard text, as the Go client does when the
    reply has no error.
    """
    assert str(NotFound("")) == "[404] Not Found"


def test_api_error_details():
    details = (
        ErrorDetail(field="name", error="missing name: this field is required"),
        ErrorDetail(field="id", error="read-only field id: cannot be written"),
    )
    err = APIError("2 validation errors occurred", status_code=400, details=details)
    assert err.details == details
    assert err.details[0].field == "name"

    # Details given as a list are stored as a tuple
    err = APIError(status_code=400, details=list(details))
    assert err.details == details


@pytest.mark.parametrize(
    "status_code,text",
    [
        pytest.param(200, "OK", id="ok"),
        pytest.param(404, "Not Found", id="not-found"),
        pytest.param(500, "Internal Server Error", id="internal-server-error"),
        pytest.param(599, "Unknown Status", id="unknown"),
    ],
)
def test_status_text(status_code: int, text: str):
    assert status_text(status_code) == text


def test_exported_from_package():
    """
    Every exception is available from the top-level honu package.
    """
    for name in honu.exceptions.__all__:
        assert getattr(honu, name) is getattr(honu.exceptions, name)
        assert name in honu.__all__


def reply(
    error: object = None, errors: object = None, content_type: str = JSON
) -> bytes:
    """
    Returns an error reply as the server writes it, in JSON, msgpack, or lani. Lani
    has no way to write a malformed detail, so the lani reply leaves them out.
    """
    if content_type == LANI:
        return marshal(lani_reply(error, errors))

    body: dict[str, object] = {"success": False}
    if error is not None:
        body["error"] = error
    if errors is not None:
        body["errors"] = errors

    if content_type == MSGPACK:
        packed = msgpack.packb(body)
        assert isinstance(packed, bytes)
        return packed
    return json.dumps(body).encode("utf-8")


def lani_reply(error: object, errors: object) -> Reply:
    details: list[ErrorDetail] = []
    if isinstance(errors, list):
        for detail in errors:
            if isinstance(detail, dict):
                field, message = detail.get("field"), detail.get("error")
                if isinstance(field, str) and isinstance(message, str):
                    details.append(ErrorDetail(field=field, error=message))
    message = error if isinstance(error, str) else ""
    return Reply(success=False, error=message, errors=tuple(details))


# Each reply test runs with a reply in JSON, msgpack, and lani.
FORMATS = [
    pytest.param(JSON, id="json"),
    pytest.param(MSGPACK, id="msgpack"),
    pytest.param(LANI, id="lani"),
]


@pytest.mark.parametrize("content_type", FORMATS)
@pytest.mark.parametrize(
    "status_code,cls",
    [
        pytest.param(404, NotFound, id="404-not-found"),
        pytest.param(410, Deleted, id="410-deleted"),
        pytest.param(409, AlreadyExists, id="409-already-exists"),
        pytest.param(412, VersionMismatch, id="412-version-mismatch"),
        pytest.param(503, ServiceUnavailable, id="503-service-unavailable"),
        pytest.param(400, APIError, id="400-api-error"),
        pytest.param(401, NotAuthenticated, id="401-not-authenticated"),
        pytest.param(403, PermissionDenied, id="403-permission-denied"),
        pytest.param(500, APIError, id="500-api-error"),
        pytest.param(599, APIError, id="599-api-error"),
    ],
)
def test_error_from_reply_status_code(
    status_code: int, cls: type[APIError], content_type: str
):
    """
    Each status code gets its own exception class, or APIError if it has none.
    """
    content = reply("something went wrong", content_type=content_type)
    err = error_from_reply(status_code, content, content_type)
    assert type(err) is cls
    assert err.status_code == status_code
    assert str(err) == f"[{status_code}] something went wrong"


@pytest.mark.parametrize(
    "content,content_type,message",
    [
        pytest.param(
            reply("collection not found"),
            "application/json",
            "collection not found",
            id="json",
        ),
        pytest.param(
            reply("collection not found"),
            "Application/JSON; charset=utf-8",
            "collection not found",
            id="json-with-parameters",
        ),
        pytest.param(
            reply("collection not found"),
            None,
            "collection not found",
            id="json-without-content-type",
        ),
        pytest.param(
            reply("collection not found"),
            "  ",
            "collection not found",
            id="json-blank-content-type",
        ),
        pytest.param(
            reply("collection not found", content_type=MSGPACK),
            "application/msgpack",
            "collection not found",
            id="msgpack",
        ),
        pytest.param(
            reply("collection not found", content_type=MSGPACK),
            "APPLICATION/MSGPACK; charset=binary",
            "collection not found",
            id="msgpack-with-parameters",
        ),
        pytest.param(b"", JSON, "Not Found", id="empty-json"),
        pytest.param(b"", MSGPACK, "Not Found", id="empty-msgpack"),
        pytest.param(reply(), JSON, "Not Found", id="no-error"),
        pytest.param(reply(""), JSON, "Not Found", id="empty-error"),
        pytest.param(reply(42), JSON, "Not Found", id="error-not-a-string"),
        pytest.param(b"{not json", JSON, "Not Found", id="malformed-json"),
        pytest.param(b"\xff\xfe", JSON, "Not Found", id="json-not-utf8"),
        pytest.param(b'["not", "an", "object"]', JSON, "Not Found", id="json-list"),
        pytest.param(b"null", JSON, "Not Found", id="json-null"),
        pytest.param(b"\xc1", MSGPACK, "Not Found", id="malformed-msgpack"),
        pytest.param(b"\x81\xa5error", MSGPACK, "Not Found", id="truncated-msgpack"),
        pytest.param(
            reply("collection not found", content_type=MSGPACK) + b"\x00",
            MSGPACK,
            "Not Found",
            id="msgpack-extra-data",
        ),
        pytest.param(
            b"\x81\xa5error\xa2\xff\xfe", MSGPACK, "Not Found", id="msgpack-not-utf8"
        ),
        pytest.param(b"\x81\x01\x02", MSGPACK, "Not Found", id="msgpack-int-key"),
        pytest.param(b"\x92\x01\x02", MSGPACK, "Not Found", id="msgpack-list"),
        pytest.param(
            reply("collection not found"), MSGPACK, "Not Found", id="json-as-msgpack"
        ),
        pytest.param(
            reply("collection not found", content_type=MSGPACK),
            JSON,
            "Not Found",
            id="msgpack-as-json",
        ),
        pytest.param(
            reply("collection not found"),
            "application/problem+json",
            "Not Found",
            id="json-suffix",
        ),
        pytest.param(b"404 page not found", "text/plain", "Not Found", id="text"),
        pytest.param(
            reply("collection not found", content_type=LANI),
            "application/honu+lani",
            "collection not found",
            id="lani",
        ),
        pytest.param(
            reply("collection not found", content_type=LANI),
            "Application/Honu+Lani; charset=binary",
            "collection not found",
            id="lani-with-parameters",
        ),
        pytest.param(b"", LANI, "Not Found", id="empty-lani"),
        pytest.param(b"\x01\x00", LANI, "Not Found", id="lani-no-error"),
        pytest.param(b"\x05\x00\x03abc", LANI, "Not Found", id="truncated-lani"),
        pytest.param(
            reply("collection not found", content_type=LANI) + b"\x00",
            LANI,
            "Not Found",
            id="lani-extra-data",
        ),
        pytest.param(
            reply("collection not found"), LANI, "Not Found", id="json-as-lani"
        ),
    ],
)
def test_error_from_reply_body(content: bytes, content_type: str | None, message: str):
    """
    The message comes from an error reply in JSON, msgpack, or lani, and is the standard
    text for the status code if the reply has no message, cannot be decoded, or is in
    another format.
    """
    err = error_from_reply(404, content, content_type)
    assert isinstance(err, NotFound)
    assert err.message == message
    assert err.details == ()


@pytest.mark.parametrize("content_type", FORMATS)
def test_error_from_reply_details(content_type: str):
    """
    The details of a validation error reply are kept, and malformed details are
    skipped.
    """
    errors = [
        {"field": "name", "error": "missing name: this field is required"},
        {"field": "id", "error": "read-only field id: cannot be written"},
        "not a map",
        {"field": "missing error"},
        {"field": 1, "error": "field is not a string"},
        None,
    ]
    content = reply("2 validation errors occurred", errors, content_type)
    err = error_from_reply(400, content, content_type)
    assert type(err) is APIError
    assert str(err) == "[400] 2 validation errors occurred"
    assert err.details == (
        ErrorDetail(field="name", error="missing name: this field is required"),
        ErrorDetail(field="id", error="read-only field id: cannot be written"),
    )


@pytest.mark.parametrize("content_type", FORMATS)
@pytest.mark.parametrize(
    "errors",
    [
        pytest.param(None, id="missing"),
        pytest.param([], id="empty"),
        pytest.param({"field": "name"}, id="not-a-list"),
    ],
)
def test_error_from_reply_no_details(errors: object, content_type: str):
    content = reply("bad request", errors, content_type)
    err = error_from_reply(400, content, content_type)
    assert err.message == "bad request"
    assert err.details == ()


@pytest.mark.parametrize("content_type", FORMATS)
def test_error_from_reply_details_without_message(content_type: str):
    """
    As in the Go client, a reply without an error message is replaced by the
    standard text, and its details are ignored.
    """
    errors = [{"field": "name", "error": "missing name: this field is required"}]
    content = reply(errors=errors, content_type=content_type)
    err = error_from_reply(400, content, content_type)
    assert str(err) == "[400] Bad Request"
    assert err.details == ()


@pytest.mark.parametrize(
    "content_type,expected",
    [
        pytest.param("application/json", JSON, id="json"),
        pytest.param("application/json; charset=utf-8", JSON, id="charset"),
        pytest.param(" APPLICATION/JSON ", JSON, id="case-and-space"),
        pytest.param("application/msgpack", MSGPACK, id="msgpack"),
        pytest.param("Application/MsgPack; x=y", MSGPACK, id="msgpack-params"),
        pytest.param(None, JSON, id="none-is-json"),
        pytest.param("", JSON, id="blank-is-json"),
        pytest.param(" ", JSON, id="spaces-are-json"),
        pytest.param("application/problem+json", None, id="json-suffix"),
        pytest.param("application/x-msgpack", None, id="x-msgpack"),
        pytest.param("application/honu+lani", LANI, id="lani"),
        pytest.param("Application/Honu+Lani; x=y", LANI, id="lani-params"),
        pytest.param("text/plain", None, id="text"),
    ],
)
def test_reply_format(content_type: str | None, expected: str | None):
    assert reply_format(content_type) == expected


def test_deleted_tombstone_default():
    assert Deleted().tombstone is None
