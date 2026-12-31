"""
Helpers and test cases that the tests of the blocking and the asyncio clients share.
"""

import os
import ssl
import json
import time
import threading

from pathlib import Path
from collections.abc import Callable, Iterable

import httpx
import pytest

from honu.api import AuthenticateReply, AuthenticateRequest
from honu.auth import audience
from honu.lani import Timestamp, marshal, unmarshal
from honu.msgp import pack, unpack
from honu.exceptions import (
    LANI,
    MSGPACK,
    APIError,
    NotFound,
    InvalidReply,
    RequestFailed,
    RequestTimeout,
)

DSN = "honu://localhost?tlsmode=disable"

# Set to 1 to run the integration tests against the replicas of docker compose (see
# "Run the integration tests" in README.md); without it they are skipped.
INTEGRATION_ENV = "HONU_INTEGRATION"


def integration_enabled() -> bool:
    """
    Returns True if HONU_INTEGRATION switches on the integration tests.
    """
    return os.environ.get(INTEGRATION_ENV, "").strip().lower() in {"1", "true", "yes"}


# The test certificates (see tests/testdata/README.md): each folder has its own CA.
TESTDATA = Path(__file__).parent / "testdata"
CERTS = TESTDATA / "certs"
OTHER = TESTDATA / "other-certs"

CA = str(CERTS / "ca.pem")
CERT = str(CERTS / "client.crt")
KEY = str(CERTS / "client.key")
CHAIN = str(CERTS / "client.pem")
SERVER_CHAIN = str(CERTS / "honudb.pem")
OTHER_CA = str(OTHER / "ca.pem")
OTHER_CERT = str(OTHER / "client.crt")
OTHER_KEY = str(OTHER / "client.key")
OTHER_CHAIN = str(OTHER / "client.pem")
OTHER_SERVER_CHAIN = str(OTHER / "honudb.pem")
MISSING = str(TESTDATA / "missing.pem")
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


##########################################################################
## TLS
##########################################################################


def server_context(
    chain: str = SERVER_CHAIN, client_cas: Iterable[str] = (CA, OTHER_CA)
) -> ssl.SSLContext:
    """
    Returns the SSL context of a replica that presents a certificate chain and asks
    for a client certificate from one of client_cas, without requiring one.
    """
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(chain)
    for ca in client_cas:
        context.load_verify_locations(ca)
    context.verify_mode = ssl.CERT_OPTIONAL
    context.set_alpn_protocols(["h2"])
    return context


def handshake(
    client: ssl.SSLContext, server: ssl.SSLContext, hostname: str = "localhost"
) -> ssl.SSLObject:
    """
    Runs a TLS handshake between a client and a server in memory, and returns the
    server's end of the connection. Raises ssl.SSLError if either end fails.
    """
    client_in, client_out = ssl.MemoryBIO(), ssl.MemoryBIO()
    server_in, server_out = ssl.MemoryBIO(), ssl.MemoryBIO()
    client_end = client.wrap_bio(client_in, client_out, server_hostname=hostname)
    server_end = server.wrap_bio(server_in, server_out, server_side=True)

    pending = {client_end, server_end}
    for _ in range(10):
        for end, out, peer in (
            (client_end, client_out, server_in),
            (server_end, server_out, client_in),
        ):
            if end in pending:
                try:
                    end.do_handshake()
                    pending.discard(end)
                except ssl.SSLWantReadError:
                    pass
            peer.write(out.read())
        if not pending:
            return server_end
    raise AssertionError("the TLS handshake did not finish")  # pragma: no cover


def presented(server_end: ssl.SSLObject) -> str | None:
    """
    Returns the client certificate that the client presented in a handshake, as the
    path of the test certificate file, or None if it presented none.
    """
    der = server_end.getpeercert(binary_form=True)
    if der is None:
        return None
    for path in (CERT, OTHER_CERT):
        if ssl.PEM_cert_to_DER_cert(Path(path).read_text()) == der:
            return path
    raise AssertionError("an unknown client certificate")  # pragma: no cover


##########################################################################
## Authentication
##########################################################################


class AuthReplica:
    """
    A handler for httpx.MockTransport that issues tokens as a replica does, and only
    answers requests that send the token of their audience. Its replies to other
    routes are empty lists, or the reply that replies has for the method and path.

    Tokens last for lifetime seconds. revoke() rejects the tokens issued so far, and
    rejecting is True to reject every token. If gate is set, it is called before each
    rejection, so that a test can hold rejected requests until all have arrived.
    """

    def __init__(self, lifetime: float = 3600, delay: float = 0) -> None:
        self.username = "admin"
        self.password = "secret"
        self.lifetime = lifetime
        self.delay = delay
        self.rejecting = False
        self.gate: Callable[[], object] | None = None
        self.replies: dict[tuple[str, str], Callable[[], httpx.Response]] = {}
        self.requests: list[httpx.Request] = []
        # The audience of each token that was issued, and of those still accepted.
        self.issued: list[str] = []
        self.tokens: dict[str, str] = {}
        self._lock = threading.Lock()

    def revoke(self) -> None:
        self.tokens.clear()

    @property
    def paths(self) -> list[str]:
        return [request.url.path for request in self.requests]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path.endswith("/authenticate"):
            time.sleep(self.delay)
            return self.authenticate(request)
        if path == "/v1/status":
            return httpx.Response(200, json=STATUS)

        scheme, _, token = request.headers.get("Authorization", "").partition(" ")
        accepted = scheme == "Bearer" and self.tokens.get(token) == audience(path)
        if self.rejecting or not accepted:
            if self.gate is not None:
                self.gate()
            return error_reply(401, "a valid bearer token is required")

        reply = self.replies.get((request.method, path))
        return reply() if reply else httpx.Response(200, json=[])

    def authenticate(self, request: httpx.Request) -> httpx.Response:
        content = request.content
        if request.headers["Content-Type"] == LANI:
            credentials = unmarshal(content, AuthenticateRequest)
        elif request.headers["Content-Type"] == MSGPACK:
            credentials = AuthenticateRequest.from_msgp(unpack(content))
        else:
            credentials = AuthenticateRequest.from_json(json.loads(content))

        if (credentials.username, credentials.password) != (
            self.username,
            self.password,
        ):
            return error_reply(401, "invalid username or password")

        parts = request.url.path.split("/")
        name = parts[3] if len(parts) == 5 else "honu"
        with self._lock:
            self.issued.append(name)
            token = f"token-{len(self.issued)}"
            self.tokens[token] = name

        expires = Timestamp(time.time_ns() + int(self.lifetime * 1_000_000_000))
        if request.headers["Accept"] == LANI:
            return httpx.Response(
                200,
                content=marshal(AuthenticateReply(token, expires)),
                headers={"Content-Type": LANI},
            )
        if request.headers["Accept"] == MSGPACK:
            return httpx.Response(
                200,
                content=pack(AuthenticateReply(token, expires).to_msgp()),
                headers={"Content-Type": MSGPACK},
            )
        return httpx.Response(200, json={"token": token, "expires": str(expires)})


def error_reply(status_code: int, message: str) -> httpx.Response:
    return httpx.Response(status_code, json={"success": False, "error": message})
