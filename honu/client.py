"""
The blocking and asyncio clients of the v1 API of a Honu replica (see
pkg/client/client.go in rotationalio/honu).

Client and AsyncClient have the same methods and behavior; AsyncClient's methods are
coroutines. Both build their requests and handle the replies with honu.request, so
only sending the requests and waiting differ between them.
"""

import ssl
import time
import asyncio
import logging

from types import TracebackType
from typing import Self
from urllib.parse import quote
from collections.abc import Iterator

import httpx

from .api import StatusReply
from .dsn import DSN, TLSMode, parse_dsn, check_database
from .tls import configure_tls
from .certs import PathLike, CertFiles
from .names import canonical_name
from .request import (
    STATUS_PATH,
    WAIT_FOR_READY_TIMEOUT,
    backoff,
    read_list,
    read_reply,
    check_reply,
    build_request,
    decode_status,
    request_timeout,
)
from .metadata import Database, Collection
from .transport import PreferTransport, AsyncPreferTransport
from .exceptions import (
    APIError,
    NotReady,
    NoDatabase,
    ClientClosed,
    RequestFailed,
    InvalidRequest,
    TLSOptionsConflict,
)

__all__ = ["AsyncClient", "Client"]

logger = logging.getLogger("honu")

DATABASES_PATH = "/v1/db"

TRANSPORT_CONFLICT = (
    "transport cannot be combined with ssl_context, the tls_chain, tls_cert, tls_key, "
    "and tls_ca_cert arguments, or the dsn's certificate options"
)

# The clock and the sleeps of wait_for_ready, which the tests replace.
monotonic = time.monotonic
sleep = time.sleep
async_sleep = asyncio.sleep


class BaseClient:
    """
    The configuration and the request building that Client and AsyncClient share.
    """

    dsn: DSN
    # The canonical name of the DSN's database, or "" if the DSN names none.
    database: str
    timeout: float | None
    ssl_context: ssl.SSLContext | None

    def __init__(
        self,
        dsn: str | DSN,
        *,
        timeout: float | None = None,
        tls_chain: PathLike | None = None,
        tls_cert: PathLike | None = None,
        tls_key: PathLike | None = None,
        tls_ca_cert: PathLike | None = None,
        ssl_context: ssl.SSLContext | None = None,
        custom_transport: bool = False,
    ) -> None:
        if isinstance(dsn, str):
            self.dsn = parse_dsn(dsn)
        else:
            check_database(dsn.database)
            self.dsn = dsn
        self.database = canonical_name(self.dsn.database)
        self.timeout = request_timeout(self.dsn, timeout)

        arguments = CertFiles.from_arguments(
            chain=tls_chain, cert=tls_cert, key=tls_key, ca_cert=tls_ca_cert
        )
        if custom_transport:
            # The transport makes its own connections and would silently ignore the
            # TLS options; the environment is ignored too.
            options = CertFiles.from_dsn(self.dsn)
            if ssl_context is not None or not (arguments.empty() and options.empty()):
                raise TLSOptionsConflict(TRANSPORT_CONFLICT)
            self.ssl_context = None
        else:
            self.ssl_context = configure_tls(self.dsn, arguments, ssl_context)

    @property
    def _verify(self) -> ssl.SSLContext | bool:
        """
        The verify argument of httpx: the SSL context, or False in cleartext (so that
        httpx does not load its own CAs for a connection without TLS).
        """
        return self.ssl_context if self.ssl_context is not None else False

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

    def _list_databases_request(self) -> httpx.Request:
        """
        Returns a request for the metadata of every database.
        """
        return build_request(self.endpoint, "GET", DATABASES_PATH, reply=Database)

    def _create_database_request(self, database: Database | str) -> httpx.Request:
        """
        Returns a request that creates a database, given as its metadata or name.
        """
        if isinstance(database, str):
            database = Database(name=database)
        return build_request(
            self.endpoint,
            "POST",
            DATABASES_PATH,
            data=database.to_json(),
            reply=Database,
        )

    def _retrieve_database_request(self, name: str) -> httpx.Request:
        """
        Returns a request for the metadata of the database with the name.
        """
        path = database_path(name)
        return build_request(self.endpoint, "GET", path, reply=Database)

    def _drop_database_request(self, name: str) -> httpx.Request:
        """
        Returns a request that drops the database with the name.
        """
        return build_request(self.endpoint, "DELETE", database_path(name))

    def _list_collections_request(self) -> httpx.Request:
        """
        Returns a request for the metadata of every collection.
        """
        path = self._collections_path()
        return build_request(self.endpoint, "GET", path, reply=Collection)

    def _create_collection_request(self, collection: Collection | str) -> httpx.Request:
        """
        Returns a request that creates a collection, given as its metadata or name.
        """
        if isinstance(collection, str):
            collection = Collection(name=collection)
        return build_request(
            self.endpoint,
            "POST",
            self._collections_path(),
            data=collection.to_json(),
            reply=Collection,
        )

    def _retrieve_collection_request(self, collection_id: str) -> httpx.Request:
        """
        Returns a request for the metadata of the collection with the ID or name.
        """
        path = self._collection_path(collection_id)
        return build_request(self.endpoint, "GET", path, reply=Collection)

    def _update_collection_request(self, collection: Collection) -> httpx.Request:
        """
        Returns a request that updates a collection, identified by its ID if it is set
        and by its name otherwise. Raises InvalidRequest if it has neither.
        """
        identifier = collection.id or collection.name
        if not identifier:
            raise InvalidRequest(
                f"{InvalidRequest.default_message}: "
                "the collection to update needs an ID or a name"
            )
        return build_request(
            self.endpoint,
            "PUT",
            self._collection_path(identifier),
            data=collection.to_json(),
            reply=Collection,
        )

    def _delete_collection_request(self, collection_id: str) -> httpx.Request:
        """
        Returns a request that drops the collection with the ID or name.
        """
        return build_request(
            self.endpoint,
            "DELETE",
            self._collection_path(collection_id),
            params={"operation": "drop"},
        )

    def _collections_path(self) -> str:
        """
        Returns the path of the collections of the client's database, such as
        /v1/db/reef/clct. Raises NoDatabase if the DSN of the client names no
        database.
        """
        if not self.database:
            raise NoDatabase()
        return f"{database_path(self.database)}/clct"

    def _collection_path(self, collection_id: str) -> str:
        """
        Returns the path of the collection with the ID or name in the client's
        database, escaped, since a name may have characters such as é that must be
        escaped in a path. Raises NoDatabase if the DSN of the client names no
        database, and InvalidRequest if the ID or name is empty.
        """
        path = self._collections_path()
        if not collection_id:
            message = "the collection needs an ID or a name"
            raise InvalidRequest(f"{InvalidRequest.default_message}: {message}")
        return f"{path}/{quote(collection_id, safe='')}"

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
    ``honu://localhost:3264/reef?tlsmode=verify`` (see honu.dsn).

    The path of the DSN names the database whose collections the client uses, in any
    case; the client sends its canonical form, so ``Reef`` is ``reef`` (see
    honu.names). A client whose DSN names no database can manage databases, but its
    collection methods raise NoDatabase without sending a request. Any client can
    list, create, retrieve, and drop any database.

    The client speaks only HTTP/2: with TLS 1.3 for every tlsmode except disable, and
    in cleartext with prior knowledge for tlsmode=disable. prefer and require encrypt
    without verifying the replica's certificate; verify and mutual verify it, and
    mutual presents a client certificate (see honu.tls). prefer falls back to
    cleartext if the replica does not have TLS, which it checks with a TLS handshake
    before the first request (see honu.transport).

    The certificate files can be given as arguments: tls_chain, a Honu certificate
    chain with the client's certificate, its CAs, and its key; or tls_cert and
    tls_key; and tls_ca_cert, the CAs that verify the replica instead of the system's.
    Arguments win over the DSN's options (tlschain, tlscert, tlskey, and tlscacert),
    which win over the environment (see honu.certs)::

        client = honu.Client("honu://db.example.com?tlsmode=mutual", tls_chain="me.pem")

    Or ssl_context replaces the client's SSL context, and is used as it is.

    Each request has the timeout of the DSN, which the timeout argument overrides; 0
    means no timeout, which is the default. The timeout limits each step of a request
    (connecting, sending, and each read of the reply) rather than the whole request,
    so a long stream is not cut off while the server keeps sending it.

    Use the client as a context manager, or call close, to close its connections::

        with honu.Client("honu://localhost?tlsmode=disable") as client:
            print(client.status())

    The transport argument replaces the HTTP transport, for example with an
    ``httpx.MockTransport`` in tests; it cannot be combined with TLS options.
    """

    def __init__(
        self,
        dsn: str | DSN,
        *,
        timeout: float | None = None,
        tls_chain: PathLike | None = None,
        tls_cert: PathLike | None = None,
        tls_key: PathLike | None = None,
        tls_ca_cert: PathLike | None = None,
        ssl_context: ssl.SSLContext | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        super().__init__(
            dsn,
            timeout=timeout,
            tls_chain=tls_chain,
            tls_cert=tls_cert,
            tls_key=tls_key,
            tls_ca_cert=tls_ca_cert,
            ssl_context=ssl_context,
            custom_transport=transport is not None,
        )
        if self.tls_mode is TLSMode.PREFER and self.ssl_context is not None:
            transport = PreferTransport(self.ssl_context)
        self._http = httpx.Client(
            http1=False,
            http2=True,
            verify=self._verify,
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

    def list_databases(self) -> list[Database]:
        """
        Returns the metadata of every database on the replica, except the system
        database. Any client can manage databases, whether or not its DSN names one.
        """
        return read_list(self._send(self._list_databases_request()), Database)

    def create_database(self, database: Database | str) -> Database:
        """
        Creates a database with no collections, given as its metadata or just its
        name, and returns its metadata as the replica stored it, with its canonical
        name, ID, and first version::

            reef = client.create_database("Reef")
            assert reef.name == "reef"

        Raises AlreadyExists if a database has the name in any case, and APIError
        (400) if the name is not valid or is honu, the name of the system database.
        """
        request = self._create_database_request(database)
        return read_reply(self._send(request), Database)

    def retrieve_database(self, name: str) -> Database:
        """
        Returns the metadata of the database with the name, in any case. Raises
        NotFound if there is no such database, or if the name is honu, and
        InvalidRequest without sending a request if the name is empty.
        """
        request = self._retrieve_database_request(name)
        return read_reply(self._send(request), Database)

    def drop_database(self, name: str) -> None:
        """
        Drops the database with the name, in any case, and all of its collections.
        Raises NotFound if there is no such database, or if the name is honu, and
        InvalidRequest without sending a request if the name is empty.
        """
        check_reply(self._send(self._drop_database_request(name)))

    def list_collections(self) -> list[Collection]:
        """
        Returns the metadata of every collection on the replica.
        """
        return read_list(self._send(self._list_collections_request()), Collection)

    def create_collection(self, collection: Collection | str) -> Collection:
        """
        Creates a collection, given as its metadata or just its name, and returns its
        metadata as the replica stored it, with its ID and first version::

            ducks = client.create_collection("ducks")

        Raises AlreadyExists if a collection with the name exists.
        """
        request = self._create_collection_request(collection)
        return read_reply(self._send(request), Collection)

    def retrieve_collection(self, collection_id: str) -> Collection:
        """
        Returns the metadata of the collection with the ID or name. Raises NotFound if
        there is no such collection.
        """
        request = self._retrieve_collection_request(collection_id)
        return read_reply(self._send(request), Collection)

    def update_collection(self, collection: Collection) -> Collection:
        """
        Updates the metadata of a collection, identified by its ID if it is set and by
        its name otherwise, and returns its new version. The replica replaces every
        field (except the indexes), so change a retrieved collection rather than
        sending a new one::

            ducks = client.retrieve_collection("ducks")
            client.update_collection(dataclasses.replace(ducks, permissions=6))

        The name of a collection cannot be changed. Raises NotFound if there is no
        such collection, and InvalidRequest if the collection has no ID or name.
        """
        request = self._update_collection_request(collection)
        return read_reply(self._send(request), Collection)

    def delete_collection(self, collection_id: str) -> None:
        """
        Drops the collection with the ID or name, deleting its objects and indexes.
        Raises NotFound if there is no such collection.
        """
        check_reply(self._send(self._delete_collection_request(collection_id)))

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

    The TLS options and the transport argument are those of Client.
    """

    def __init__(
        self,
        dsn: str | DSN,
        *,
        timeout: float | None = None,
        tls_chain: PathLike | None = None,
        tls_cert: PathLike | None = None,
        tls_key: PathLike | None = None,
        tls_ca_cert: PathLike | None = None,
        ssl_context: ssl.SSLContext | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        super().__init__(
            dsn,
            timeout=timeout,
            tls_chain=tls_chain,
            tls_cert=tls_cert,
            tls_key=tls_key,
            tls_ca_cert=tls_ca_cert,
            ssl_context=ssl_context,
            custom_transport=transport is not None,
        )
        if self.tls_mode is TLSMode.PREFER and self.ssl_context is not None:
            transport = AsyncPreferTransport(self.ssl_context)
        self._http = httpx.AsyncClient(
            http1=False,
            http2=True,
            verify=self._verify,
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

    async def list_databases(self) -> list[Database]:
        """
        Returns the metadata of every database (see Client.list_databases).
        """
        request = self._list_databases_request()
        return read_list(await self._send(request), Database)

    async def create_database(self, database: Database | str) -> Database:
        """
        Creates a database (see Client.create_database).
        """
        request = self._create_database_request(database)
        return read_reply(await self._send(request), Database)

    async def retrieve_database(self, name: str) -> Database:
        """
        Returns the metadata of a database (see Client.retrieve_database).
        """
        request = self._retrieve_database_request(name)
        return read_reply(await self._send(request), Database)

    async def drop_database(self, name: str) -> None:
        """
        Drops a database and its collections (see Client.drop_database).
        """
        check_reply(await self._send(self._drop_database_request(name)))

    async def list_collections(self) -> list[Collection]:
        """
        Returns the metadata of every collection (see Client.list_collections).
        """
        request = self._list_collections_request()
        return read_list(await self._send(request), Collection)

    async def create_collection(self, collection: Collection | str) -> Collection:
        """
        Creates a collection (see Client.create_collection).
        """
        request = self._create_collection_request(collection)
        return read_reply(await self._send(request), Collection)

    async def retrieve_collection(self, collection_id: str) -> Collection:
        """
        Returns the metadata of a collection (see Client.retrieve_collection).
        """
        request = self._retrieve_collection_request(collection_id)
        return read_reply(await self._send(request), Collection)

    async def update_collection(self, collection: Collection) -> Collection:
        """
        Updates the metadata of a collection (see Client.update_collection).
        """
        request = self._update_collection_request(collection)
        return read_reply(await self._send(request), Collection)

    async def delete_collection(self, collection_id: str) -> None:
        """
        Drops a collection (see Client.delete_collection).
        """
        request = self._delete_collection_request(collection_id)
        check_reply(await self._send(request))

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
        except ssl.SSLError as err:
            # httpcore's asyncio backend does not wrap a TLS error after the handshake,
            # such as the alert of a replica that requires a client certificate (TLS
            # 1.3 sends it after the handshake); its blocking backend raises ReadError.
            error = httpx.ReadError(str(err), request=request)
            error.__cause__ = err
            raise RequestFailed.from_error(error) from error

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


def database_path(name: str) -> str:
    """
    Returns the path of the database with the name, escaped, since a name may have
    characters such as é that must be escaped in a path. Every character that is not
    unreserved in a URL is escaped, including / and %.

    Raises InvalidRequest if the name is empty, since /v1/db/ does not name a
    database.
    """
    if not name:
        raise InvalidRequest(
            f"{InvalidRequest.default_message}: the database needs a name"
        )
    return f"{DATABASES_PATH}/{quote(name, safe='')}"
