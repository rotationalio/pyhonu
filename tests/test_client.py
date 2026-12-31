"""
Test the blocking client against a mocked transport.
"""

import math
import logging

import httpx
import pytest

from mocks import (
    DSN,
    STATUS,
    MAINTENANCE,
    STATUS_ERRORS,
    READY_TIMEOUTS,
    REQUEST_ERRORS,
    Replies,
    FakeClock,
    ReplyFactory,
)

from honu.api import StatusReply
from honu.dsn import TLSMode, parse_dsn
from honu.lani import marshal
from honu.client import Client
from honu.request import DEFAULT_FORMAT, user_agent
from honu.exceptions import (
    JSON,
    LANI,
    NotReady,
    InvalidDSN,
    ClientClosed,
    InvalidFormat,
    RequestFailed,
    InvalidTimeout,
    ServiceUnavailable,
)


def mock_client(
    handler: Replies,
    dsn: str = DSN,
    timeout: float | None = None,
    format: str = DEFAULT_FORMAT,
) -> Client:
    return Client(
        dsn, timeout=timeout, format=format, transport=httpx.MockTransport(handler)
    )


##########################################################################
## Creating the client
##########################################################################


@pytest.mark.parametrize(
    "dsn,endpoint,mode",
    [
        pytest.param(
            "honu://localhost?tlsmode=disable",
            "http://localhost:3264",
            TLSMode.DISABLE,
            id="disable",
        ),
        pytest.param(
            "honu://localhost", "https://localhost:3264", TLSMode.PREFER, id="prefer"
        ),
        pytest.param(
            "honudb://db.example.com:443?tlsmode=verify",
            "https://db.example.com:443",
            TLSMode.VERIFY,
            id="verify",
        ),
        pytest.param(
            "honu://[::1]:3265?tlsmode=disable",
            "http://[::1]:3265",
            TLSMode.DISABLE,
            id="ipv6",
        ),
    ],
)
def test_client(dsn: str, endpoint: str, mode: TLSMode):
    with Client(dsn) as client:
        assert client.dsn == parse_dsn(dsn)
        assert client.endpoint == endpoint
        assert client.tls_mode is mode


def test_client_from_dsn():
    dsn = parse_dsn("honu://localhost?tlsmode=disable&timeout=10s")
    with Client(dsn) as client:
        assert client.dsn is dsn
        assert client.timeout == 10.0


def test_client_invalid_dsn():
    with pytest.raises(InvalidDSN):
        Client("postgres://localhost")


@pytest.mark.parametrize(
    "dsn,timeout,expected",
    [
        pytest.param(DSN, None, None, id="default"),
        pytest.param(f"{DSN}&timeout=30s", None, 30.0, id="dsn"),
        pytest.param(DSN, 5.0, 5.0, id="argument"),
        pytest.param(f"{DSN}&timeout=30s", 5, 5.0, id="argument-wins"),
        pytest.param(f"{DSN}&timeout=30s", 0, None, id="argument-disables"),
        pytest.param(f"{DSN}&timeout=0s", None, None, id="dsn-zero"),
    ],
)
def test_client_timeout(dsn: str, timeout: float | None, expected: float | None):
    with Client(dsn, timeout=timeout) as client:
        assert client.timeout == expected
        assert client._http.timeout == httpx.Timeout(expected)


@pytest.mark.parametrize(
    "timeout",
    [
        pytest.param(-1, id="negative"),
        pytest.param(-0.001, id="negative-fraction"),
        pytest.param(math.nan, id="nan"),
    ],
)
def test_client_invalid_timeout(timeout: float):
    with pytest.raises(InvalidTimeout):
        Client(DSN, timeout=timeout)


def test_client_context_manager():
    with Client(DSN) as client:
        assert not client.closed
    assert client.closed


def test_client_close():
    client = Client(DSN)
    client.close()
    assert client.closed

    with pytest.raises(ClientClosed):
        client.status()

    # A closed client is not retried by wait_for_ready.
    with pytest.raises(ClientClosed):
        client.wait_for_ready()


def test_client_repr_redacts_password():
    with Client("honu://admin:secret@localhost?tlsmode=disable") as client:
        assert "secret" not in repr(client)
        assert (
            repr(client)
            == "Client('honu://admin:xxxxx@localhost:3264?tlsmode=disable')"
        )


##########################################################################
## Status
##########################################################################


def test_status():
    handler = Replies([httpx.Response(200, json=STATUS)])
    with mock_client(handler) as client:
        assert client.status() == StatusReply(**STATUS)

    (request,) = handler.requests
    assert request.method == "GET"
    assert request.url == "http://localhost:3264/v1/status"
    assert request.headers["Accept"] == LANI
    assert request.headers["User-Agent"] == user_agent()
    assert len(request.headers["X-Request-ID"]) == 26


def test_status_lani():
    reply = StatusReply(**STATUS)
    handler = Replies(
        [httpx.Response(200, headers={"Content-Type": LANI}, content=marshal(reply))]
    )
    with mock_client(handler) as client:
        assert client.status() == reply


def test_format():
    handler = Replies([httpx.Response(200, json=STATUS)])
    with mock_client(handler, format=LANI) as client:
        assert client.format == LANI
        assert client.status() == StatusReply(**STATUS)
    assert handler.requests[0].headers["Accept"] == LANI


def test_format_json():
    handler = Replies([httpx.Response(200, json=STATUS)])
    with mock_client(handler, format="json") as client:
        assert client.format == JSON
        assert client.status() == StatusReply(**STATUS)
    assert handler.requests[0].headers["Accept"] == JSON


def test_invalid_format():
    with pytest.raises(InvalidFormat, match="format must be lani, msgpack, or json"):
        mock_client(Replies([]), format="yaml")


def test_status_maintenance():
    handler = Replies([httpx.Response(503, json=MAINTENANCE)])
    with mock_client(handler) as client:
        assert client.status() == StatusReply(**MAINTENANCE)


@pytest.mark.parametrize("reply,cls,message", STATUS_ERRORS)
def test_status_error(reply: ReplyFactory, cls: type[Exception], message: str | None):
    with mock_client(Replies([reply()])) as client, pytest.raises(cls) as excinfo:
        client.status()
    if message is not None:
        assert str(excinfo.value) == message


@pytest.mark.parametrize("error,cls,message", REQUEST_ERRORS)
def test_status_request_failed(
    error: httpx.TransportError, cls: type[RequestFailed], message: str
):
    """
    httpx errors are raised as RequestFailed, which keeps the httpx error.
    """
    with mock_client(Replies([error])) as client, pytest.raises(cls) as excinfo:
        client.status()

    assert type(excinfo.value) is cls
    assert str(excinfo.value) == message
    assert excinfo.value.error is error
    assert excinfo.value.__cause__ is error


def test_status_timeout_is_sent():
    """
    The client's timeout applies to its requests.
    """
    handler = Replies([httpx.Response(200, json=STATUS)])
    with mock_client(handler, timeout=2.5) as client:
        client.status()

    (request,) = handler.requests
    assert request.extensions["timeout"] == httpx.Timeout(2.5).as_dict()


##########################################################################
## Wait for ready
##########################################################################


def test_wait_for_ready(clock: FakeClock):
    handler = Replies([httpx.Response(200, json=STATUS)])
    with mock_client(handler) as client:
        client.wait_for_ready()
    assert clock.sleeps == []


def test_wait_for_ready_retries(clock: FakeClock, caplog: pytest.LogCaptureFixture):
    handler = Replies(
        [
            httpx.ConnectError("connection refused"),
            httpx.Response(503, json=MAINTENANCE),
            httpx.Response(502, text="bad gateway"),
            httpx.Response(200, json=STATUS),
        ]
    )

    with caplog.at_level(logging.WARNING, logger="honu"), mock_client(handler) as c:
        c.wait_for_ready()

    assert len(handler.requests) == 4
    assert len(clock.sleeps) == 3
    for delay, interval in zip(clock.sleeps, [0.5, 0.75, 1.125], strict=True):
        assert interval * 0.5 <= delay <= interval * 1.5

    messages = [record.getMessage() for record in caplog.records]
    assert len(messages) == 3
    assert "connection refused" in messages[0]
    assert "[503] Service Unavailable" in messages[1]
    assert "[502] Bad Gateway" in messages[2]
    assert all("http://localhost:3264" in message for message in messages)


def test_wait_for_ready_not_ready(clock: FakeClock):
    handler = Replies(httpx.Response(503, json=MAINTENANCE) for _ in range(100))
    with mock_client(handler) as client, pytest.raises(NotReady) as excinfo:
        client.wait_for_ready(timeout=30)

    assert isinstance(excinfo.value.__cause__, ServiceUnavailable)
    assert clock.now <= 1030.0
    assert sum(clock.sleeps) <= 30.0
    assert len(handler.requests) == len(clock.sleeps) + 1


def test_wait_for_ready_connection_error(clock: FakeClock):
    handler = Replies(httpx.ConnectError("refused") for _ in range(100))
    with mock_client(handler) as client, pytest.raises(NotReady) as excinfo:
        client.wait_for_ready(timeout=5)
    cause = excinfo.value.__cause__
    assert isinstance(cause, RequestFailed)
    assert isinstance(cause.error, httpx.ConnectError)


def test_wait_for_ready_zero_timeout(clock: FakeClock):
    handler = Replies(httpx.ConnectError("refused") for _ in range(100))
    with mock_client(handler) as client, pytest.raises(NotReady):
        client.wait_for_ready(timeout=0)
    assert len(handler.requests) == 1
    assert clock.sleeps == []


@pytest.mark.parametrize("timeout,expected", READY_TIMEOUTS)
def test_wait_for_ready_request_timeout(
    clock: FakeClock, timeout: float | None, expected: float
):
    """
    Each status request times out when wait_for_ready runs out of time, or after the
    client's timeout if it is shorter.
    """
    handler = Replies([httpx.Response(200, json=STATUS)])
    with mock_client(handler, timeout=timeout) as client:
        client.wait_for_ready()

    (request,) = handler.requests
    assert request.extensions["timeout"] == httpx.Timeout(expected).as_dict()


def test_wait_for_ready_does_not_catch_other_errors(clock: FakeClock):
    """
    Errors that are not connection or API errors, such as a bug in the transport, are
    raised rather than retried.
    """
    handler = Replies([ValueError("not a connection error")])
    with mock_client(handler) as client, pytest.raises(ValueError):
        client.wait_for_ready()
    assert clock.sleeps == []
