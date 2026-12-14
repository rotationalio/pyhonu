"""
The HTTP transports of tlsmode=prefer, which use TLS if the replica has it and
cleartext otherwise, as the Go client's preferTransport does (see
pkg/client/transport.go in rotationalio/honu).

Before its first request, the transport probes the replica with a TLS handshake:

- If the handshake succeeds, the requests use TLS (https).
- If the replica replies with bytes that are not TLS, it serves cleartext, and the
  requests use HTTP/2 with prior knowledge (http).
- Any other error, such as a refused connection or a timeout, fails the request with
  httpx.ConnectError (or httpx.ConnectTimeout), and the next request probes again.

The result is kept for the life of the transport, and the probe runs under a lock so
that concurrent requests probe once. The probe opens a connection of its own, which
it closes after the handshake.
"""

import ssl
import socket
import asyncio
import threading

import httpx

__all__ = ["AsyncPreferTransport", "PreferTransport"]

HTTPS = "https"
HTTP = "http"

# The reasons OpenSSL gives when the server's reply is not a TLS record, like Go's
# tls.RecordHeaderError: the server does not speak TLS.
CLEARTEXT_REASONS = frozenset(("WRONG_VERSION_NUMBER", "PACKET_LENGTH_TOO_LONG"))

DEFAULT_HTTPS_PORT = 443


class PreferTransport(httpx.BaseTransport):
    """
    The blocking transport of tlsmode=prefer (see the module's description), which
    sends the requests with an HTTP/2 transport that uses the SSL context.
    """

    def __init__(self, context: ssl.SSLContext) -> None:
        self._context = context
        self._transport = httpx.HTTPTransport(http1=False, http2=True, verify=context)
        self._scheme: str | None = None
        self._lock = threading.Lock()

    @property
    def scheme(self) -> str | None:
        """
        The scheme of the requests (https or http), or None before a probe succeeds.
        """
        return self._scheme

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        with self._lock:
            if self._scheme is None:
                self._scheme = probe(self._context, request)
        set_scheme(request, self._scheme)
        return self._transport.handle_request(request)

    def close(self) -> None:
        self._transport.close()


class AsyncPreferTransport(httpx.AsyncBaseTransport):
    """
    The asyncio transport of tlsmode=prefer (see PreferTransport).
    """

    def __init__(self, context: ssl.SSLContext) -> None:
        self._context = context
        self._transport = httpx.AsyncHTTPTransport(
            http1=False, http2=True, verify=context
        )
        self._scheme: str | None = None
        self._lock = asyncio.Lock()

    @property
    def scheme(self) -> str | None:
        """
        The scheme of the requests (https or http), or None before a probe succeeds.
        """
        return self._scheme

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        async with self._lock:
            if self._scheme is None:
                self._scheme = await async_probe(self._context, request)
        set_scheme(request, self._scheme)
        return await self._transport.handle_async_request(request)

    async def aclose(self) -> None:
        await self._transport.aclose()


def probe(context: ssl.SSLContext, request: httpx.Request) -> str:
    """
    Returns https if the request's server completes a TLS handshake, and http if it
    replies in cleartext. Raises httpx.ConnectTimeout if the request's connect timeout
    passes, and httpx.ConnectError for any other error.
    """
    host, port, timeout = target(request)
    try:
        sock = socket.create_connection((host, port), timeout=timeout)
        with sock, context.wrap_socket(sock, server_hostname=host):
            return HTTPS
    except OSError as err:
        return fallback(err, request)


async def async_probe(context: ssl.SSLContext, request: httpx.Request) -> str:
    """
    Probes the request's server without blocking (see probe).
    """
    host, port, timeout = target(request)
    try:
        async with asyncio.timeout(timeout):
            _, writer = await asyncio.open_connection(
                host, port, ssl=context, server_hostname=host
            )
        # Close at once: a TLS shutdown would wait for the server.
        writer.transport.abort()
        return HTTPS
    except OSError as err:
        return fallback(err, request)


def fallback(error: OSError, request: httpx.Request) -> str:
    """
    Returns http if a probe's error shows that the server replied in cleartext, or
    raises httpx.ConnectTimeout for a timeout and httpx.ConnectError otherwise.
    """
    if isinstance(error, ssl.SSLError) and error.reason in CLEARTEXT_REASONS:
        return HTTP

    message = f"could not probe {request.url.host} for TLS: {error}"
    if isinstance(error, TimeoutError):
        raise httpx.ConnectTimeout(message, request=request) from error
    raise httpx.ConnectError(message, request=request) from error


def target(request: httpx.Request) -> tuple[str, int, float | None]:
    """
    Returns the host, the port, and the connect timeout of a request.
    """
    timeout = request.extensions.get("timeout", {}).get("connect")
    return request.url.host, request.url.port or DEFAULT_HTTPS_PORT, timeout


def set_scheme(request: httpx.Request, scheme: str) -> None:
    """
    Changes the scheme of a request's URL, if it differs.
    """
    if request.url.scheme != scheme:
        request.url = request.url.copy_with(scheme=scheme)
