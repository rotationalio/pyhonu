"""
Local servers for the tests of the transports: an HTTP/2 replica that replies to
every request with its status, in cleartext or with TLS, and servers that misbehave.
Each server runs in a thread on a free port of 127.0.0.1.
"""

import ssl
import json
import time
import socket
import threading
import contextlib

from types import TracebackType
from typing import Self
from collections.abc import Callable

import h2.config
import h2.events
import h2.connection
import h2.exceptions

from mocks import STATUS

# Handles one connection to a server.
type Handler = Callable[[socket.socket], None]

ACCEPT_INTERVAL = 0.05
REJECT_DELAY = 0.5


class Server:
    """
    A server in a thread that handles each connection with a handler, until it is
    closed. Use it as a context manager.
    """

    def __init__(self, handler: Handler) -> None:
        self.handler = handler
        self.connections = 0
        self.socket = socket.create_server(("127.0.0.1", 0))
        self.socket.settimeout(ACCEPT_INTERVAL)
        self.port: int = self.socket.getsockname()[1]
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self.socket.accept()
            except TimeoutError:
                continue
            self.connections += 1
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn: socket.socket) -> None:
        conn.settimeout(5)
        # A client may close the connection at any time.
        with conn, contextlib.suppress(OSError):
            self.handler(conn)

    def dsn(self, tlsmode: str) -> str:
        return f"honu://127.0.0.1:{self.port}?tlsmode={tlsmode}"

    def close(self) -> None:
        self._stop.set()
        self._thread.join()
        self.socket.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()


def replica(context: ssl.SSLContext | None = None) -> Handler:
    """
    Returns a handler that serves HTTP/2, with TLS if a server SSL context is given
    and in cleartext with prior knowledge otherwise, and replies to every request
    with the replica's status.

    Like a Go replica, the cleartext server sends its settings first, so a client
    that starts a TLS handshake receives bytes that are not TLS. And a TLS server
    that rejects a client certificate keeps the connection open for a moment after
    its alert, so the client finishes its TLS 1.3 handshake, sends its request, and
    reads the alert in reply.
    """

    def handle(conn: socket.socket) -> None:
        if context is not None:
            conn = context.wrap_socket(
                conn, server_side=True, do_handshake_on_connect=False
            )
            try:
                conn.do_handshake()
            except ssl.SSLError:
                time.sleep(REJECT_DELAY)
                raise
        serve_http2(conn)

    return handle


def serve_http2(conn: socket.socket) -> None:
    """
    Serves HTTP/2 on a connection until the client closes it.
    """
    body = json.dumps(STATUS).encode()
    http2 = h2.connection.H2Connection(h2.config.H2Configuration(client_side=False))
    http2.initiate_connection()
    conn.sendall(http2.data_to_send())

    while data := conn.recv(65535):
        try:
            events = http2.receive_data(data)
        except h2.exceptions.ProtocolError:
            conn.sendall(http2.data_to_send())
            return

        for event in events:
            if isinstance(event, h2.events.RequestReceived):
                stream = event.stream_id
                headers = [
                    (":status", "200"),
                    ("content-type", "application/json"),
                    ("content-length", str(len(body))),
                ]
                http2.send_headers(stream, headers)
                http2.send_data(stream, body, end_stream=True)
        conn.sendall(http2.data_to_send())


def hang_up(conn: socket.socket) -> None:
    """
    Closes the connection without a reply.
    """


def stall(conn: socket.socket) -> None:
    """
    Reads from the connection and never replies, until the client closes it.
    """
    while conn.recv(65535):
        pass


def free_port() -> int:
    """
    Returns a port of 127.0.0.1 that no server listens on.
    """
    with socket.create_server(("127.0.0.1", 0)) as sock:
        return sock.getsockname()[1]
