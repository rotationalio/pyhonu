"""
Test the clients end to end against local HTTP/2 servers in every TLS mode, and the
transports of tlsmode=prefer, which fall back to cleartext.
"""

import ssl
import socket
import asyncio
import threading

from typing import TypedDict
from collections.abc import Iterator

import httpx
import pytest

from mocks import CA, CHAIN, OTHER_CHAIN, server_context
from servers import Server, stall, hang_up, replica, free_port, serve_http2

import honu.transport

from honu.client import Client, AsyncClient
from honu.transport import (
    HTTP,
    HTTPS,
    PreferTransport,
    AsyncPreferTransport,
    fallback,
)
from honu.exceptions import RequestFailed, RequestTimeout

TIMEOUT = 5


class CertificateArguments(TypedDict, total=False):
    tls_chain: str
    tls_ca_cert: str


@pytest.fixture
def cleartext() -> Iterator[Server]:
    with Server(replica()) as server:
        yield server


@pytest.fixture
def tls() -> Iterator[Server]:
    with Server(replica(server_context())) as server:
        yield server


@pytest.fixture
def mutual() -> Iterator[Server]:
    context = server_context(client_cas=[CA])
    context.verify_mode = ssl.CERT_REQUIRED
    with Server(replica(context)) as server:
        yield server


def flaky() -> Server:
    """
    Returns a server that hangs up on its first connection and then serves HTTP/2
    in cleartext.
    """
    first = threading.Event()

    def handle(conn: socket.socket) -> None:
        if not first.is_set():
            first.set()
            return
        serve_http2(conn)

    return Server(handle)


##########################################################################
## Every TLS mode, end to end
##########################################################################

MODES = [
    pytest.param("cleartext", "disable", {}, id="disable"),
    pytest.param("cleartext", "prefer", {}, id="prefer-cleartext"),
    pytest.param("tls", "prefer", {}, id="prefer-tls"),
    pytest.param("tls", "require", {}, id="require"),
    pytest.param("tls", "verify", {"tls_ca_cert": CA}, id="verify"),
    pytest.param("tls", "mutual", {"tls_chain": CHAIN}, id="mutual-optional"),
    pytest.param("mutual", "mutual", {"tls_chain": CHAIN}, id="mutual"),
]

FAILURES = [
    pytest.param("cleartext", "require", {}, id="require-cleartext"),
    pytest.param("tls", "disable", {}, id="disable-tls"),
    pytest.param("tls", "verify", {}, id="verify-untrusted"),
    pytest.param("mutual", "require", {}, id="mutual-without-certificate"),
    pytest.param("mutual", "mutual", {"tls_chain": OTHER_CHAIN}, id="mutual-untrusted"),
]


@pytest.mark.parametrize("server,tlsmode,arguments", MODES)
def test_client_status(
    request: pytest.FixtureRequest,
    server: str,
    tlsmode: str,
    arguments: CertificateArguments,
):
    replica: Server = request.getfixturevalue(server)
    with Client(replica.dsn(tlsmode), timeout=TIMEOUT, **arguments) as client:
        assert client.status().status == "ok"


@pytest.mark.anyio
@pytest.mark.parametrize("server,tlsmode,arguments", MODES)
async def test_async_client_status(
    request: pytest.FixtureRequest,
    server: str,
    tlsmode: str,
    arguments: CertificateArguments,
):
    replica: Server = request.getfixturevalue(server)
    async with AsyncClient(replica.dsn(tlsmode), timeout=TIMEOUT, **arguments) as c:
        assert (await c.status()).status == "ok"


@pytest.mark.parametrize("server,tlsmode,arguments", FAILURES)
def test_client_status_fails(
    request: pytest.FixtureRequest,
    server: str,
    tlsmode: str,
    arguments: CertificateArguments,
):
    replica: Server = request.getfixturevalue(server)
    client = Client(replica.dsn(tlsmode), timeout=TIMEOUT, **arguments)
    with client, pytest.raises(RequestFailed):
        client.status()


@pytest.mark.anyio
@pytest.mark.parametrize("server,tlsmode,arguments", FAILURES)
async def test_async_client_status_fails(
    request: pytest.FixtureRequest,
    server: str,
    tlsmode: str,
    arguments: CertificateArguments,
):
    replica: Server = request.getfixturevalue(server)
    async with AsyncClient(replica.dsn(tlsmode), timeout=TIMEOUT, **arguments) as c:
        with pytest.raises(RequestFailed):
            await c.status()


def test_client_certificate_required(mutual: Server):
    """
    A replica that requires a client certificate rejects the client after the TLS 1.3
    handshake, so the client reads the alert in reply to its request.
    """
    client = Client(mutual.dsn("require"), timeout=TIMEOUT)
    with client, pytest.raises(RequestFailed, match="CERTIFICATE_REQUIRED") as info:
        client.status()
    assert isinstance(info.value.error, httpx.ReadError)


@pytest.mark.anyio
async def test_async_client_certificate_required(mutual: Server):
    """
    httpcore's asyncio backend raises the TLS alert as ssl.SSLError, which the client
    wraps in RequestFailed with an httpx.ReadError, as its blocking backend does.
    """
    async with AsyncClient(mutual.dsn("require"), timeout=TIMEOUT) as client:
        with pytest.raises(RequestFailed, match="CERTIFICATE_REQUIRED") as info:
            await client.status()
    assert isinstance(info.value.error, httpx.ReadError)
    assert info.value.__cause__ is info.value.error
    assert isinstance(info.value.error.__cause__, ssl.SSLError)


##########################################################################
## tlsmode=prefer
##########################################################################


@pytest.mark.parametrize(
    "server,scheme",
    [
        pytest.param("cleartext", HTTP, id="cleartext"),
        pytest.param("tls", HTTPS, id="tls"),
    ],
)
def test_prefer_probes_once(request: pytest.FixtureRequest, server: str, scheme: str):
    """
    The transport probes the replica before the first request only, then keeps one
    connection for the requests.
    """
    replica: Server = request.getfixturevalue(server)
    with Client(replica.dsn("prefer"), timeout=TIMEOUT) as client:
        transport = client._http._transport  # pyright: ignore[reportPrivateUsage]
        assert isinstance(transport, PreferTransport)
        assert transport.scheme is None

        for _ in range(3):
            client.status()
        assert transport.scheme == scheme
        assert replica.connections == 2


@pytest.mark.anyio
@pytest.mark.parametrize(
    "server,scheme",
    [
        pytest.param("cleartext", HTTP, id="cleartext"),
        pytest.param("tls", HTTPS, id="tls"),
    ],
)
async def test_async_prefer_probes_once(
    request: pytest.FixtureRequest, server: str, scheme: str
):
    """
    Concurrent requests wait for one probe.
    """
    replica: Server = request.getfixturevalue(server)
    async with AsyncClient(replica.dsn("prefer"), timeout=TIMEOUT) as client:
        transport = client._http._transport  # pyright: ignore[reportPrivateUsage]
        assert isinstance(transport, AsyncPreferTransport)
        assert transport.scheme is None

        replies = await asyncio.gather(*(client.status() for _ in range(5)))
        assert {reply.status for reply in replies} == {"ok"}
        assert transport.scheme == scheme
        assert replica.connections == 2


def test_prefer_concurrent_requests_probe_once(
    monkeypatch: pytest.MonkeyPatch, cleartext: Server
):
    probes: list[str] = []
    original = honu.transport.probe

    def probe(context: ssl.SSLContext, request: httpx.Request) -> str:
        probes.append(str(request.url))
        return original(context, request)

    monkeypatch.setattr(honu.transport, "probe", probe)
    with Client(cleartext.dsn("prefer"), timeout=TIMEOUT) as client:
        threads = [threading.Thread(target=client.status) for _ in range(5)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
    assert len(probes) == 1


def test_prefer_probes_again_after_an_error():
    with flaky() as server, Client(server.dsn("prefer"), timeout=TIMEOUT) as client:
        with pytest.raises(RequestFailed, match="could not probe 127.0.0.1 for TLS"):
            client.status()
        assert client.status().status == "ok"
        assert server.connections == 3


@pytest.mark.anyio
async def test_async_prefer_probes_again_after_an_error():
    with flaky() as server:
        async with AsyncClient(server.dsn("prefer"), timeout=TIMEOUT) as client:
            with pytest.raises(RequestFailed, match="could not probe"):
                await client.status()
            assert (await client.status()).status == "ok"
            assert server.connections == 3


def test_prefer_probe_timeout():
    with Server(stall) as server:
        client = Client(server.dsn("prefer"), timeout=0.2)
        with client, pytest.raises(RequestTimeout, match="could not probe"):
            client.status()


@pytest.mark.anyio
async def test_async_prefer_probe_timeout():
    with Server(stall) as server:
        async with AsyncClient(server.dsn("prefer"), timeout=0.2) as client:
            with pytest.raises(RequestTimeout, match="could not probe"):
                await client.status()


def test_prefer_probe_refused():
    client = Client(f"honu://127.0.0.1:{free_port()}?tlsmode=prefer")
    with client, pytest.raises(RequestFailed, match="could not probe.*refused"):
        client.status()


def test_prefer_probe_hang_up():
    with Server(hang_up) as server:
        client = Client(server.dsn("prefer"))
        with client, pytest.raises(RequestFailed, match="could not probe"):
            client.status()


def test_prefer_custom_transport():
    """
    A custom transport replaces the prefer transport, and gets https requests.
    """
    urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        urls.append(str(request.url))
        return httpx.Response(200, json={"status": "ok", "uptime": "1s"})

    transport = httpx.MockTransport(handler)
    with Client("honu://localhost?tlsmode=prefer", transport=transport) as client:
        client.status()
    assert urls == ["https://localhost:3264/v1/status"]


def ssl_error(reason: str) -> ssl.SSLError:
    error = ssl.SSLError(1, reason)
    error.reason = reason
    return error


@pytest.mark.parametrize(
    "error,scheme",
    [
        pytest.param(ssl_error("WRONG_VERSION_NUMBER"), HTTP, id="wrong-version"),
        pytest.param(ssl_error("PACKET_LENGTH_TOO_LONG"), HTTP, id="length"),
    ],
)
def test_fallback(error: OSError, scheme: str):
    request = httpx.Request("GET", "https://localhost:3264/v1/status")
    assert fallback(error, request) == scheme


@pytest.mark.parametrize(
    "error,cls",
    [
        pytest.param(
            ssl_error("CERTIFICATE_VERIFY_FAILED"), httpx.ConnectError, id="tls"
        ),
        pytest.param(
            ConnectionRefusedError(61, "refused"), httpx.ConnectError, id="os"
        ),
        pytest.param(TimeoutError("timed out"), httpx.ConnectTimeout, id="timeout"),
    ],
)
def test_fallback_raises(error: OSError, cls: type[httpx.TransportError]):
    request = httpx.Request("GET", "https://localhost:3264/v1/status")
    with pytest.raises(cls, match="could not probe localhost for TLS") as info:
        fallback(error, request)
    assert info.value.request is request
    assert info.value.__cause__ is error
