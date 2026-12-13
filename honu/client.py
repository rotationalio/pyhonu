"""
The blocking and asyncio clients of the v1 API of a Honu replica (see
pkg/client/client.go in rotationalio/honu).

Client and AsyncClient have the same methods and behavior; AsyncClient's methods are
coroutines. Both build their requests and handle the replies with honu.request, so
only sending the requests and waiting differ between them.
"""

import time
import asyncio
import logging

from types import TracebackType
from typing import Self
from collections.abc import Iterator

import httpx

from .api import StatusReply
from .dsn import DSN, TLSMode, parse_dsn
from .request import (
    STATUS_PATH,
    WAIT_FOR_READY_TIMEOUT,
    backoff,
    check_reply,
    build_request,
    decode_status,
    request_timeout,
)
from .exceptions import APIError, NotReady, ClientClosed, RequestFailed

__all__ = ["AsyncClient", "Client"]

logger = logging.getLogger("honu")

# The clock and the sleeps of wait_for_ready, which the tests replace.
monotonic = time.monotonic
sleep = time.sleep
async_sleep = asyncio.sleep


class BaseClient:
    """
    The configuration and the request building that Client and AsyncClient share.
    """

    dsn: DSN
    timeout: float | None

    def __init__(self, dsn: str | DSN, *, timeout: float | None = None) -> None:
        self.dsn = parse_dsn(dsn) if isinstance(dsn, str) else dsn
        self.timeout = request_timeout(self.dsn, timeout)

    @property
    def endpoint(self) -> str:
        """
        The URL of the replica's API, such as https://localhost:3264.
        """
        return self.dsn.endpoint

    @property
    def tls_mode(self) -> TLSMode:
        """
        The TLS mode of the client's DSN.
        """
        return self.dsn.tls_mode

    def _status_request(self) -> httpx.Request:
        """
        Returns a request for the status of the replica.
        """
        return build_request(self.endpoint, "GET", STATUS_PATH, reply=StatusReply)

    def _ready_request(self, remaining: float) -> httpx.Request:
        """
        Returns a status request for wait_for_ready, which times out when
        wait_for_ready runs out of time, or after the client's timeout if it is
        shorter.
        """
        timeout = max(remaining, 0)
        if self.timeout is not None:
            timeout = min(timeout, self.timeout)

        request = build_request(self.endpoint, "GET", STATUS_PATH)
        request.extensions["timeout"] = httpx.Timeout(timeout).as_dict()
        return request

    def _retry_delay(
        self, error: Exception, delays: Iterator[float], deadline: float
    ) -> float:
        """
        Returns the number of seconds that wait_for_ready waits before it tries again,
        logging a warning with the error, or raises NotReady (caused by the error) if
        the next try would be after the deadline.
        """
        delay = next(delays)
        if monotonic() + delay >= deadline:
            raise NotReady() from error

        logger.warning(
            "waiting to connect to HonuDB replica at %s in %.1fs: %s",
            self.endpoint,
            delay,
            error,
        )
        return delay

    def __repr__(self) -> str:
        # The DSN is redacted so that the password is never logged.
        return f"{type(self).__name__}({str(self.dsn)!r})"


class Client(BaseClient):
    """
    A client of a Honu replica, created from a DSN such as
    ``honu://localhost:3264?tlsmode=verify`` (see honu.dsn).

    The client speaks only HTTP/2: with TLS for every tlsmode except disable, and in
    cleartext with prior knowledge for tlsmode=disable. Until TLS can be configured,
    every tlsmode except disable verifies the server's certificate against the
    system's certificate authorities.

    Each request has the timeout of the DSN, which the timeout argument overrides; 0
    means no timeout, which is the default. The timeout limits each step of a request
    (connecting, sending, and each read of the reply) rather than the whole request,
    so a long stream is not cut off while the server keeps sending it.

    Use the client as a context manager, or call close, to close its connections::

        with honu.Client("honu://localhost?tlsmode=disable") as client:
            print(client.status())

    The transport argument replaces the HTTP transport, for example with an
    ``httpx.MockTransport`` in tests.
    """

    def __init__(
        self,
        dsn: str | DSN,
        *,
        timeout: float | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        super().__init__(dsn, timeout=timeout)
        self._http = httpx.Client(
            http1=False,
            http2=True,
            timeout=self.timeout,
            transport=transport,
        )

    def status(self) -> StatusReply:
        """
        Returns the status of the replica. A replica in maintenance mode replies with
        its status rather than an error, so the status is "maintenance".

        Raises RequestFailed if the replica cannot be reached, the APIError for a
        reply that is not 200 or 503, and InvalidReply if the reply cannot be decoded.
        """
        return decode_status(self._send(self._status_request()))

    def wait_for_ready(self, timeout: float = WAIT_FOR_READY_TIMEOUT) -> None:
        """
        Waits until the replica replies to a status request with 200 OK, retrying with
        backoff for up to timeout seconds (5 minutes by default). A replica that
        cannot be reached (RequestFailed), or that replies with an error such as 503
        in maintenance mode (APIError), is not ready yet. Raises NotReady if the
        replica is not ready in time.
        """
        deadline = monotonic() + timeout
        delays = backoff()
        while True:
            try:
                remaining = deadline - monotonic()
                check_reply(self._send(self._ready_request(remaining)))
                return
            except (RequestFailed, APIError) as err:
                sleep(self._retry_delay(err, delays, deadline))

    def _send(self, request: httpx.Request) -> httpx.Response:
        """
        Sends a request and reads its reply, raising RequestFailed (or RequestTimeout)
        if httpx cannot, and ClientClosed if the client is closed.
        """
        if self.closed:
            raise ClientClosed()

        try:
            return self._http.send(request)
        except httpx.TransportError as err:
            raise RequestFailed.from_error(err) from err

    def close(self) -> None:
        """
        Closes the client's connections. The client cannot be used after it is closed.
        """
        self._http.close()

    @property
    def closed(self) -> bool:
        """
        True if the client has been closed.
        """
        return self._http.is_closed

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()


class AsyncClient(BaseClient):
    """
    An asyncio client of a Honu replica, with the same methods and behavior as Client
    (see Client), whose methods are coroutines.

    Use the client as an async context manager, or await close, to close its
    connections::

        async with honu.AsyncClient("honu://localhost?tlsmode=disable") as client:
            print(await client.status())

    The transport argument replaces the HTTP transport, for example with an
    ``httpx.MockTransport`` in tests.
    """

    def __init__(
        self,
        dsn: str | DSN,
        *,
        timeout: float | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        super().__init__(dsn, timeout=timeout)
        self._http = httpx.AsyncClient(
            http1=False,
            http2=True,
            timeout=self.timeout,
            transport=transport,
        )

    async def status(self) -> StatusReply:
        """
        Returns the status of the replica (see Client.status).
        """
        return decode_status(await self._send(self._status_request()))

    async def wait_for_ready(self, timeout: float = WAIT_FOR_READY_TIMEOUT) -> None:
        """
        Waits until the replica is ready, for up to timeout seconds (see
        Client.wait_for_ready). Raises NotReady if the replica is not ready in time.
        """
        deadline = monotonic() + timeout
        delays = backoff()
        while True:
            try:
                remaining = deadline - monotonic()
                check_reply(await self._send(self._ready_request(remaining)))
                return
            except (RequestFailed, APIError) as err:
                await async_sleep(self._retry_delay(err, delays, deadline))

    async def _send(self, request: httpx.Request) -> httpx.Response:
        """
        Sends a request and reads its reply (see Client._send).
        """
        if self.closed:
            raise ClientClosed()

        try:
            return await self._http.send(request)
        except httpx.TransportError as err:
            raise RequestFailed.from_error(err) from err

    async def close(self) -> None:
        """
        Closes the client's connections. The client cannot be used after it is closed.
        """
        await self._http.aclose()

    @property
    def closed(self) -> bool:
        """
        True if the client has been closed.
        """
        return self._http.is_closed

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.close()
