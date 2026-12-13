"""
Test the exceptions raised by the honu client.
"""

import pytest

import honu
from honu.exceptions import (
    AlreadyExists,
    APIError,
    ConfigurationError,
    Deleted,
    ErrorDetail,
    HonuError,
    InvalidDSN,
    InvalidTimeout,
    InvalidTLSMode,
    MutualTLSCertificate,
    NotFound,
    ServiceUnavailable,
    TLSDisabled,
    UnknownDriver,
    VersionMismatch,
    status_text,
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
        TLSDisabled,
        "TLS options cannot be used with tlsmode=disable",
        id="tls-disabled",
    ),
    pytest.param(
        MutualTLSCertificate,
        "tlsmode=mutual requires a client certificate",
        id="mutual-tls-certificate",
    ),
]

API_ERRORS = [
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
