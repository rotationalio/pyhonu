"""
The blocking client of the v1 API of a Honu replica (see pkg/client/client.go in
rotationalio/honu).
"""

import time
import logging

from types import TracebackType
from typing import Self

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

__all__ = ["Client"]

logger = logging.getLogger("honu")

# The clock and sleep of wait_for_ready, which the tests replace.
monotonic = time.monotonic
sleep = time.sleep


class Client:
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

    dsn: DSN
    timeout: float | None

    def __init__(
        self,
        dsn: str | DSN,
        *,
        timeout: float | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.dsn = parse_dsn(dsn) if isinstance(dsn, str) else dsn
        self.timeout = request_timeout(self.dsn, timeout)
        self._http = httpx.Client(
            http1=False,
            http2=True,
            timeout=self.timeout,
            transport=transport,
        )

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

    def status(self) -> StatusReply:
        """
        Returns the status of the replica. A replica in maintenance mode replies with
        its status rather than an error, so the status is "maintenance".

        Raises RequestFailed if the replica cannot be reached, the APIError for a
        reply that is not 200 or 503, and InvalidReply if the reply cannot be decoded.
        """
        request = build_request(self.endpoint, "GET", STATUS_PATH, reply=StatusReply)
        return decode_status(self._send(request))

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
            remaining = deadline - monotonic()
            try:
                self._check_ready(remaining)
                return
            except (RequestFailed, APIError) as err:
                error = err

            delay = next(delays)
            if remaining <= 0 or monotonic() + delay >= deadline:
                raise NotReady() from error

            logger.warning(
                "waiting to connect to HonuDB replica at %s in %.1fs: %s",
                self.endpoint,
                delay,
                error,
            )
            sleep(delay)

    def _check_ready(self, remaining: float) -> None:
        """
        Sends a status request that times out when wait_for_ready runs out of time (or
        after the client's timeout, if it is shorter), and raises the error of a reply
        that is not 2xx.
        """
        timeout = max(remaining, 0)
        if self.timeout is not None:
            timeout = min(timeout, self.timeout)

        request = build_request(self.endpoint, "GET", STATUS_PATH)
        request.extensions["timeout"] = httpx.Timeout(timeout).as_dict()
        check_reply(self._send(request))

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

    def __repr__(self) -> str:
        # The DSN is redacted so that the password is never logged.
        return f"{type(self).__name__}({str(self.dsn)!r})"
