"""
Test the asyncio client against a mocked transport. The client shares its
configuration with the blocking client (see test_client.py), so these tests cover
what differs: sending requests and waiting.
"""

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
from honu.client import AsyncClient
from honu.request import DEFAULT_FORMAT, user_agent
from honu.exceptions import (
    JSON,
    LANI,
    NotReady,
    ClientClosed,
    InvalidFormat,
    RequestFailed,
    InvalidTimeout,
    ServiceUnavailable,
)

pytestmark = pytest.mark.anyio


def mock_client(
    handler: Replies,
    timeout: float | None = None,
    format: str = DEFAULT_FORMAT,
) -> AsyncClient:
    return AsyncClient(
        DSN, timeout=timeout, format=format, transport=httpx.MockTransport(handler)
    )


##########################################################################
## Creating the client
##########################################################################


async def test_client():
    async with AsyncClient("honu://localhost:3265?timeout=10s") as client:
        assert client.dsn == parse_dsn("honu://localhost:3265?timeout=10s")
        assert client.endpoint == "https://localhost:3265"
        assert client.tls_mode is TLSMode.PREFER
        assert client.timeout == 10.0
        assert client._http.timeout == httpx.Timeout(10.0)


async def test_client_timeout_argument():
    async with AsyncClient(f"{DSN}&timeout=10s", timeout=0) as client:
        assert client.timeout is None
        assert client._http.timeout == httpx.Timeout(None)


async def test_client_invalid_timeout():
    with pytest.raises(InvalidTimeout):
        AsyncClient(DSN, timeout=-1)


async def test_client_context_manager():
    async with AsyncClient(DSN) as client:
        assert not client.closed
    assert client.closed


async def test_client_close(clock: FakeClock):
    client = AsyncClient(DSN)
    await client.close()
    assert client.closed

    with pytest.raises(ClientClosed):
        await client.status()

    # A closed client is not retried by wait_for_ready.
    with pytest.raises(ClientClosed):
        await client.wait_for_ready()
    assert clock.sleeps == []


async def test_client_repr_redacts_password():
    async with AsyncClient("honu://admin:secret@localhost") as client:
        assert repr(client) == "AsyncClient('honu://admin:xxxxx@localhost:3264')"


##########################################################################
## Status
##########################################################################


async def test_status():
    handler = Replies([httpx.Response(200, json=STATUS)])
    async with mock_client(handler, timeout=2.5) as client:
        assert await client.status() == StatusReply(**STATUS)

    (request,) = handler.requests
    assert request.method == "GET"
    assert request.url == "http://localhost:3264/v1/status"
    assert request.headers["Accept"] == LANI
    assert request.headers["User-Agent"] == user_agent()
    assert request.extensions["timeout"] == httpx.Timeout(2.5).as_dict()


async def test_status_lani():
    reply = StatusReply(**STATUS)
    handler = Replies(
        [httpx.Response(200, headers={"Content-Type": LANI}, content=marshal(reply))]
    )
    async with mock_client(handler) as client:
        assert await client.status() == reply


async def test_format():
    handler = Replies([httpx.Response(200, json=STATUS)])
    async with mock_client(handler, format=LANI) as client:
        assert client.format == LANI
        assert await client.status() == StatusReply(**STATUS)
    assert handler.requests[0].headers["Accept"] == LANI


async def test_format_json():
    handler = Replies([httpx.Response(200, json=STATUS)])
    async with mock_client(handler, format="json") as client:
        assert client.format == JSON
        assert await client.status() == StatusReply(**STATUS)
    assert handler.requests[0].headers["Accept"] == JSON


async def test_invalid_format():
    with pytest.raises(InvalidFormat, match="format must be lani, msgpack, or json"):
        mock_client(Replies([]), format="yaml")


async def test_status_maintenance():
    handler = Replies([httpx.Response(503, json=MAINTENANCE)])
    async with mock_client(handler) as client:
        assert await client.status() == StatusReply(**MAINTENANCE)


@pytest.mark.parametrize("reply,cls,message", STATUS_ERRORS)
async def test_status_error(
    reply: ReplyFactory, cls: type[Exception], message: str | None
):
    async with mock_client(Replies([reply()])) as client:
        with pytest.raises(cls) as excinfo:
            await client.status()
    if message is not None:
        assert str(excinfo.value) == message


@pytest.mark.parametrize("error,cls,message", REQUEST_ERRORS)
async def test_status_request_failed(
    error: httpx.TransportError, cls: type[RequestFailed], message: str
):
    async with mock_client(Replies([error])) as client:
        with pytest.raises(cls) as excinfo:
            await client.status()

    assert type(excinfo.value) is cls
    assert str(excinfo.value) == message
    assert excinfo.value.error is error
    assert excinfo.value.__cause__ is error


##########################################################################
## Wait for ready
##########################################################################


async def test_wait_for_ready(clock: FakeClock):
    handler = Replies([httpx.Response(200, json=STATUS)])
    async with mock_client(handler) as client:
        await client.wait_for_ready()
    assert clock.sleeps == []


async def test_wait_for_ready_retries(
    clock: FakeClock, caplog: pytest.LogCaptureFixture
):
    handler = Replies(
        [
            httpx.ConnectError("connection refused"),
            httpx.Response(503, json=MAINTENANCE),
            httpx.Response(200, json=STATUS),
        ]
    )

    with caplog.at_level(logging.WARNING, logger="honu"):
        async with mock_client(handler) as client:
            await client.wait_for_ready()

    assert len(handler.requests) == 3
    assert len(clock.sleeps) == 2
    for delay, interval in zip(clock.sleeps, [0.5, 0.75], strict=True):
        assert interval * 0.5 <= delay <= interval * 1.5

    messages = [record.getMessage() for record in caplog.records]
    assert len(messages) == 2
    assert "connection refused" in messages[0]
    assert "[503] Service Unavailable" in messages[1]


async def test_wait_for_ready_not_ready(clock: FakeClock):
    handler = Replies(httpx.Response(503, json=MAINTENANCE) for _ in range(100))
    async with mock_client(handler) as client:
        with pytest.raises(NotReady) as excinfo:
            await client.wait_for_ready(timeout=30)

    assert isinstance(excinfo.value.__cause__, ServiceUnavailable)
    assert clock.now <= 1030.0
    assert len(handler.requests) == len(clock.sleeps) + 1


async def test_wait_for_ready_connection_error(clock: FakeClock):
    handler = Replies(httpx.ConnectError("refused") for _ in range(100))
    async with mock_client(handler) as client:
        with pytest.raises(NotReady) as excinfo:
            await client.wait_for_ready(timeout=5)

    cause = excinfo.value.__cause__
    assert isinstance(cause, RequestFailed)
    assert isinstance(cause.error, httpx.ConnectError)


@pytest.mark.parametrize("timeout,expected", READY_TIMEOUTS)
async def test_wait_for_ready_request_timeout(
    clock: FakeClock, timeout: float | None, expected: float
):
    handler = Replies([httpx.Response(200, json=STATUS)])
    async with mock_client(handler, timeout=timeout) as client:
        await client.wait_for_ready()

    (request,) = handler.requests
    assert request.extensions["timeout"] == httpx.Timeout(expected).as_dict()
