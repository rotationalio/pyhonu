"""
Helpers and test cases that the tests of the blocking and the asyncio clients share.
"""

from collections.abc import Callable, Iterable

import httpx
import pytest

from honu.exceptions import (
    APIError,
    NotFound,
    InvalidReply,
    RequestFailed,
    RequestTimeout,
)

DSN = "honu://localhost?tlsmode=disable"
STATUS = {"status": "ok", "uptime": "8.4s", "version": "0.6.0"}
MAINTENANCE = {"status": "maintenance", "uptime": "1s", "version": "0.6.0"}


class FakeClock:
    """
    Replaces the clock and the sleeps of wait_for_ready, so that sleeping advances
    the clock without waiting.
    """

    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds

    async def async_sleep(self, seconds: float) -> None:
        self.sleep(seconds)


class Replies:
    """
    A handler for httpx.MockTransport that replies with each response in turn, or
    raises each exception, and records the requests it receives.
    """

    def __init__(self, responses: Iterable[httpx.Response | Exception]) -> None:
        self.queue = iter(responses)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        reply = next(self.queue)
        if isinstance(reply, Exception):
            raise reply
        return reply


# Replies to a status request that raise an error, as a function that creates the
# reply (so that each test has its own), the exception, and its message (if checked).
STATUS_ERRORS = [
    pytest.param(
        lambda: httpx.Response(404, json={"success": False, "error": "no status"}),
        NotFound,
        "[404] no status",
        id="not-found",
    ),
    pytest.param(
        lambda: httpx.Response(500, text="internal error"),
        APIError,
        "[500] Internal Server Error",
        id="server-error",
    ),
    pytest.param(
        lambda: httpx.Response(200, text="ok"), InvalidReply, None, id="not-json"
    ),
    pytest.param(
        lambda: httpx.Response(503, text="maintenance"),
        InvalidReply,
        None,
        id="maintenance-not-json",
    ),
]

# httpx errors, the exception that the client raises for them, and its message.
REQUEST_ERRORS = [
    pytest.param(
        httpx.ConnectError("connection refused"),
        RequestFailed,
        "could not execute request: connection refused",
        id="connect",
    ),
    pytest.param(
        httpx.RemoteProtocolError("server disconnected"),
        RequestFailed,
        "could not execute request: server disconnected",
        id="protocol",
    ),
    pytest.param(
        httpx.ReadTimeout("timed out"),
        RequestTimeout,
        "the request timed out: timed out",
        id="read-timeout",
    ),
    pytest.param(
        httpx.ConnectTimeout(""),
        RequestTimeout,
        "the request timed out: ConnectTimeout",
        id="connect-timeout-no-message",
    ),
]

# The client's timeout, and the timeout of each status request in wait_for_ready
# with its default timeout of 300 seconds.
READY_TIMEOUTS = [
    pytest.param(None, 300.0, id="no-client-timeout"),
    pytest.param(2.0, 2.0, id="client-timeout-shorter"),
    pytest.param(600.0, 300.0, id="client-timeout-longer"),
]

ReplyFactory = Callable[[], httpx.Response]
