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
import threading

from types import TracebackType
from typing import Any, Self, cast
from urllib.parse import quote
from collections.abc import (
    Callable,
    Iterator,
    Awaitable,
    Generator,
    AsyncGenerator,
)

import httpx

from .api import (
    HEADER_GROUP,
    HEADER_OWNER,
    HEADER_SCHEMA,
    HEADER_DESTROY,
    HEADER_OBJECT_ID,
    CountReply,
    StatusReply,
    StreamStatus,
    RestoreRequest,
    AuthenticateReply,
    AuthenticateRequest,
)
from .dsn import DSN, TLSMode, parse_dsn, check_database
from .tls import configure_tls
from .auth import (
    SYSTEM_DATABASE,
    Token,
    Credentials,
    audience,
    resolve_credentials,
)
from .mime import AUTO, detect_mime
from .ulid import is_ulid
from .certs import PathLike, CertFiles
from .names import canonical_name
from .indexes import IndexValue, format_value
from .objects import Object, ObjectState
from .request import (
    LANI,
    STATUS_PATH,
    DEFAULT_FORMAT,
    WAIT_FOR_READY_TIMEOUT,
    IfNoneMatch,
    backoff,
    read_list,
    read_reply,
    check_reply,
    check_stream,
    parse_format,
    build_request,
    decode_object,
    decode_status,
    request_timeout,
    check_stream_status,
    decode_object_state,
    if_none_match_headers,
)
from .streams import ObjectStreamReader
from .metadata import Index, Scalar, Database, Metadata, Collection, SchemaVersion
from .transport import PreferTransport, AsyncPreferTransport
from .exceptions import (
    APIError,
    NotFound,
    NotReady,
    HonuError,
    NoDatabase,
    ClientClosed,
    RequestFailed,
    InvalidRequest,
    TLSOptionsConflict,
)

__all__ = ["AsyncClient", "AsyncObjectStream", "Client", "ObjectStream"]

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
    # The media type of request and reply bodies: lani, msgpack, or JSON.
    format: str
    # The username and password of the client, or None if it has none.
    credentials: Credentials | None
    ssl_context: ssl.SSLContext | None

    def __init__(
        self,
        dsn: str | DSN,
        *,
        timeout: float | None = None,
        format: str = DEFAULT_FORMAT,
        tls_chain: PathLike | None = None,
        tls_cert: PathLike | None = None,
        tls_key: PathLike | None = None,
        tls_ca_cert: PathLike | None = None,
        ssl_context: ssl.SSLContext | None = None,
        custom_transport: bool = False,
        username: str | None = None,
        password: str | None = None,
    ) -> None:
        if isinstance(dsn, str):
            self.dsn = parse_dsn(dsn)
        else:
            check_database(dsn.database)
            self.dsn = dsn
        self.database = canonical_name(self.dsn.database)
        self.timeout = request_timeout(self.dsn, timeout)
        self.format = parse_format(format)
        self.credentials = resolve_credentials(self.dsn, username, password)
        # The token of each audience that the client has authenticated for.
        self._tokens: dict[str, Token] = {}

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

    def _request(
        self,
        method: str,
        path: str,
        **kwargs: Any,  # noqa: ANN401 (pass-through)
    ) -> httpx.Request:
        """
        Returns a request to the path at the client's endpoint, in the client's
        format (see build_request).
        """
        return build_request(self.endpoint, method, path, format=self.format, **kwargs)

    def _audience(self, request: httpx.Request) -> str | None:
        """
        Returns the audience of the token that the request is sent with, or None if
        it is sent without one: the client has no credentials, or the request's path
        needs no token.
        """
        if self.credentials is None:
            return None
        return audience(request.url.path)

    def _authenticate_request(self, audience: str) -> httpx.Request:
        """
        Returns a request for a token of the audience with the client's credentials.
        """
        credentials = cast(Credentials, self.credentials)
        path = "/v1/authenticate"
        if audience != SYSTEM_DATABASE:
            path = f"{database_path(audience)}/authenticate"

        return self._request(
            "POST",
            path,
            data=AuthenticateRequest(credentials.username, credentials.password),
            reply=AuthenticateReply,
        )

    def _read_token(self, audience: str, response: httpx.Response) -> Token:
        """
        Returns the token of the reply to an authenticate request, and keeps it for
        the audience. Raises the APIError of a reply that is not 2xx, such as
        NotAuthenticated for a wrong password.
        """
        reply = read_reply(response, AuthenticateReply)
        token = Token(reply.token, reply.expires)
        self._tokens[audience] = token
        return token

    def _status_request(self) -> httpx.Request:
        """
        Returns a request for the status of the replica.
        """
        return self._request("GET", STATUS_PATH, reply=StatusReply)

    def _ready_request(self, remaining: float) -> httpx.Request:
        """
        Returns a status request for wait_for_ready, which times out when
        wait_for_ready runs out of time, or after the client's timeout if it is
        shorter.
        """
        timeout = max(remaining, 0)
        if self.timeout is not None:
            timeout = min(timeout, self.timeout)

        request = self._request("GET", STATUS_PATH)
        request.extensions["timeout"] = httpx.Timeout(timeout).as_dict()
        return request

    def _list_databases_request(self) -> httpx.Request:
        """
        Returns a request for the metadata of every database.
        """
        return self._request("GET", DATABASES_PATH, reply=Database)

    def _create_database_request(self, database: Database | str) -> httpx.Request:
        """
        Returns a request that creates a database, given as its metadata or name.
        """
        if isinstance(database, str):
            database = Database(name=database)
        return self._request(
            "POST",
            DATABASES_PATH,
            data=database,
            reply=Database,
        )

    def _retrieve_database_request(
        self, name: str, *, if_none_match: IfNoneMatch | None = None
    ) -> httpx.Request:
        """
        Returns a request for the metadata of the database with the name, conditional
        on the entity tags if they are given.
        """
        path = database_path(name)
        return self._request(
            "GET",
            path,
            headers=if_none_match_headers(if_none_match),
            reply=Database,
        )

    def _drop_database_request(self, name: str) -> httpx.Request:
        """
        Returns a request that drops the database with the name.
        """
        return self._request("DELETE", database_path(name))

    def _list_collections_request(self) -> httpx.Request:
        """
        Returns a request for the metadata of every collection.
        """
        path = self._collections_path()
        return self._request("GET", path, reply=Collection)

    def _create_collection_request(self, collection: Collection | str) -> httpx.Request:
        """
        Returns a request that creates a collection, given as its metadata or name.
        """
        if isinstance(collection, str):
            collection = Collection(name=collection)
        return self._request(
            "POST",
            self._collections_path(),
            data=collection,
            reply=Collection,
        )

    def _retrieve_collection_request(
        self, collection_id: str, *, if_none_match: IfNoneMatch | None = None
    ) -> httpx.Request:
        """
        Returns a request for the metadata of the collection with the ID or name,
        conditional on the entity tags if they are given.
        """
        path = self._collection_path(collection_id)
        return self._request(
            "GET",
            path,
            headers=if_none_match_headers(if_none_match),
            reply=Collection,
        )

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
        return self._request(
            "PUT",
            self._collection_path(identifier),
            data=collection,
            reply=Collection,
        )

    def _delete_collection_request(self, collection_id: str) -> httpx.Request:
        """
        Returns a request that drops the collection with the ID or name.
        """
        return self._request(
            "DELETE",
            self._collection_path(collection_id),
            params={"operation": "drop"},
        )

    def _list_indexes_request(self, collection_id: str) -> httpx.Request:
        """
        Returns a request for the indexes of the collection.
        """
        path = self._indexes_path(collection_id)
        return self._request("GET", path, reply=Index)

    def _create_index_request(self, collection_id: str, index: Index) -> httpx.Request:
        """
        Returns a request that adds an index to the collection.
        """
        path = self._indexes_path(collection_id)
        return self._request("POST", path, data=index, reply=Index)

    def _retrieve_index_request(
        self, collection_id: str, index_id: str
    ) -> httpx.Request:
        """
        Returns a request for the index with the ID or name.
        """
        path = self._index_path(collection_id, index_id)
        return self._request("GET", path, reply=Index)

    def _update_index_request(self, collection_id: str, index: Index) -> httpx.Request:
        """
        Returns a request that updates an index, identified by its ID if it is set
        and by its name otherwise. Raises InvalidRequest if it has neither.
        """
        path = self._index_path(collection_id, index.id or index.name)
        return self._request("PUT", path, data=index, reply=Index)

    def _delete_index_request(self, collection_id: str, index_id: str) -> httpx.Request:
        """
        Returns a request that drops the index with the ID or name.
        """
        return self._request("DELETE", self._index_path(collection_id, index_id))

    def _reindex_request(
        self, collection_id: str, index_id: str | None
    ) -> httpx.Request:
        """
        Returns a request that rebuilds the index with the ID or name, or every index
        of the collection if it is None.
        """
        if index_id is None:
            path = self._indexes_path(collection_id)
        else:
            path = self._index_path(collection_id, index_id)
        return self._request("POST", f"{path}/reindex")

    def _query_index_request(
        self,
        collection_id: str,
        index_id: str,
        value: IndexValue | None,
        prefix: IndexValue | None,
        start: IndexValue | None,
        end: IndexValue | None,
        data: bool,
    ) -> httpx.Request:
        """
        Returns a request for the stream of the objects that match the values in the
        index, without their documents if data is false. A value that is None is not
        sent.
        """
        matches = {"value": value, "prefix": prefix, "start": start, "end": end}
        params = {
            name: format_value(match)
            for name, match in matches.items()
            if match is not None
        }
        if not data:
            params["data"] = "false"
        path = f"{self._index_path(collection_id, index_id)}/obj"
        return build_stream_request(self.endpoint, path, params)

    def _create_object_request(
        self,
        collection_id: str,
        data: bytes,
        mime: str,
        object_id: str | None,
        schema: SchemaVersion | None,
        owner: str | None,
        group: str | None,
    ) -> httpx.Request:
        """
        Returns a request that stores a new object in the collection, with the ID
        if one is given.
        """
        headers = object_headers(schema, owner, group)
        if object_id is not None:
            headers[HEADER_OBJECT_ID] = check_object_id(object_id)
        return self._request(
            "POST",
            self._objects_path(collection_id),
            document=data,
            mime=detect_mime(data) if mime == AUTO else mime,
            headers=headers,
            reply=Metadata,
        )

    def _update_object_request(
        self,
        collection_id: str,
        object_id: str,
        data: bytes,
        mime: str,
        expected: Scalar | None,
        schema: SchemaVersion | None,
        owner: str | None,
        group: str | None,
    ) -> httpx.Request:
        """
        Returns a request that stores a new version of the object, only if its
        latest version is the expected version when one is given.
        """
        headers = object_headers(schema, owner, group)
        if expected is not None:
            headers["If-Match"] = expected.etag()
        return self._request(
            "PUT",
            self._object_path(collection_id, object_id),
            document=data,
            mime=detect_mime(data) if mime == AUTO else mime,
            headers=headers,
            reply=Metadata,
        )

    def _object_exists_request(
        self, collection_id: str, object_id: str
    ) -> httpx.Request:
        """
        Returns a HEAD request for the state of the object.
        """
        path = self._object_path(collection_id, object_id)
        return self._request("HEAD", path)

    def _retrieve_object_request(
        self,
        collection_id: str,
        object_id: str,
        *,
        if_none_match: IfNoneMatch | None = None,
    ) -> httpx.Request:
        """
        Returns a request for the latest version of the object and its document,
        which the replica sends in the document's own type, conditional on the
        entity tags if they are given.
        """
        path = self._object_path(collection_id, object_id)
        headers = {"Accept": "*/*", **if_none_match_headers(if_none_match)}
        return self._request("GET", path, headers=headers)

    def _retrieve_metadata_request(
        self,
        collection_id: str,
        object_id: str,
        *,
        if_none_match: IfNoneMatch | None = None,
    ) -> httpx.Request:
        """
        Returns a request for the metadata of the latest version of the object,
        conditional on the entity tags if they are given.
        """
        path = f"{self._object_path(collection_id, object_id)}/meta"
        return self._request(
            "GET",
            path,
            headers=if_none_match_headers(if_none_match),
            reply=Metadata,
        )

    def _retrieve_version_request(
        self,
        collection_id: str,
        object_id: str,
        version: Scalar,
        *,
        if_none_match: IfNoneMatch | None = None,
    ) -> httpx.Request:
        """
        Returns a request for the version of the object, which the replica sends
        in the document's own type, as in a retrieve of the latest version,
        conditional on the entity tags if they are given.
        """
        path = self._version_path(collection_id, object_id, version)
        headers = {"Accept": "*/*", **if_none_match_headers(if_none_match)}
        return self._request("GET", path, headers=headers)

    def _retrieve_version_metadata_request(
        self,
        collection_id: str,
        object_id: str,
        version: Scalar,
        *,
        if_none_match: IfNoneMatch | None = None,
    ) -> httpx.Request:
        """
        Returns a request for the metadata of the version of the object,
        conditional on the entity tags if they are given.
        """
        path = f"{self._version_path(collection_id, object_id, version)}/meta"
        return self._request(
            "GET",
            path,
            headers=if_none_match_headers(if_none_match),
            reply=Metadata,
        )

    def _restore_version_request(
        self, collection_id: str, object_id: str, version: Scalar
    ) -> httpx.Request:
        """
        Returns a request that restores the version of the object, creating a new
        version with the document and metadata of the restored version.
        """
        path = self._versions_path(collection_id, object_id)
        return self._request(
            "POST",
            path,
            data=RestoreRequest(version=str(version)),
            reply=Metadata,
        )

    def _delete_object_request(
        self, collection_id: str, object_id: str, destroy: bool
    ) -> httpx.Request:
        """
        Returns a request that deletes the object, or destroys it.
        """
        path = self._object_path(collection_id, object_id)
        headers = {HEADER_DESTROY: "true"} if destroy else None
        return self._request("DELETE", path, headers=headers)

    def _count_objects_request(self, collection_id: str) -> httpx.Request:
        """
        Returns a request for the number of live objects in the collection.
        """
        path = f"{self._collection_path(collection_id)}/count"
        return self._request("GET", path, reply=CountReply)

    def _list_objects_request(
        self,
        collection_id: str,
        start: str | None,
        tombstones: bool,
        destroyed: bool,
    ) -> httpx.Request:
        """
        Returns a request for the stream of the objects in the collection, from the
        start object ID if one is given, with deleted objects if tombstones is true,
        and with deleted and destroyed objects if destroyed is true.
        """
        params: dict[str, str] = {}
        if start is not None:
            params["start"] = check_object_id(start)
        if tombstones:
            params["tombstones"] = "true"
        if destroyed:
            params["destroyed"] = "true"
        path = self._objects_path(collection_id)
        return build_stream_request(self.endpoint, path, params)

    def _list_versions_request(
        self, collection_id: str, object_id: str
    ) -> httpx.Request:
        """
        Returns a request for the stream of the versions of the object.
        """
        path = f"{self._object_path(collection_id, object_id)}/ver"
        return build_stream_request(self.endpoint, path)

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

    def _indexes_path(self, collection_id: str) -> str:
        """
        Returns the path of the indexes of the collection with the ID or name, such
        as /v1/db/reef/clct/ducks/idx (see _collection_path).
        """
        return f"{self._collection_path(collection_id)}/idx"

    def _index_path(self, collection_id: str, index_id: str) -> str:
        """
        Returns the path of the index with the ID or name in the collection with the
        ID or name, escaped. Raises NoDatabase and InvalidRequest as _collection_path
        does, and InvalidRequest if the index ID or name is empty.
        """
        path = self._indexes_path(collection_id)
        if not index_id:
            message = "the index needs an ID or a name"
            raise InvalidRequest(f"{InvalidRequest.default_message}: {message}")
        return f"{path}/{quote(index_id, safe='')}"

    def _objects_path(self, collection_id: str) -> str:
        """
        Returns the path of the objects of the collection with the ID or name, such
        as /v1/db/reef/clct/ducks/obj (see _collection_path).
        """
        return f"{self._collection_path(collection_id)}/obj"

    def _object_path(self, collection_id: str, object_id: str) -> str:
        """
        Returns the path of the object with the ID in the collection with the ID or
        name, such as /v1/db/reef/clct/ducks/obj/01KCDH9B8XQ0A1N7V5JZQ2R3T0. Raises
        NoDatabase and InvalidRequest as _collection_path does, and InvalidRequest if
        the object ID is empty or is not a ULID.
        """
        path = self._objects_path(collection_id)
        # A ULID has only letters and digits, so it needs no escaping.
        return f"{path}/{check_object_id(object_id)}"

    def _versions_path(self, collection_id: str, object_id: str) -> str:
        """
        Returns the path of the versions of the object with the ID in the
        collection with the ID or name, such as
        /v1/db/reef/clct/ducks/obj/01KCDH9B8XQ0A1N7V5JZQ2R3T0/ver. Raises
        NoDatabase and InvalidRequest as _object_path does.
        """
        return f"{self._object_path(collection_id, object_id)}/ver"

    def _version_path(self, collection_id: str, object_id: str, version: Scalar) -> str:
        """
        Returns the path of the version of the object, such as
        /v1/db/reef/clct/ducks/obj/01KCDH9B8XQ0A1N7V5JZQ2R3T0/ver/1.2. Raises
        NoDatabase and InvalidRequest as _object_path does.
        """
        return f"{self._versions_path(collection_id, object_id)}/{version}"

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

    The username and password of the DSN, as in ``honu://user:password@host/reef``,
    are the client's credentials. The username and password arguments each override
    the DSN's, and need no percent-encoding. A client with a username but no
    password, or a password but no username, raises IncompleteCredentials.

    A client with credentials exchanges them for a token the first time it needs one,
    and sends the token with its requests. The databases have one token, and each
    database has its own for its collections and objects. A token that expires within
    a minute is replaced before the next request; a request that the replica rejects
    with 401 is sent once more with a new token. A wrong username or password raises
    NotAuthenticated. Credentials are sent in cleartext unless the connection uses
    TLS, and the default tlsmode, prefer, does not require it: use verify or mutual
    with credentials.

    The format argument is "lani" (the default), "msgpack", or "json", or the media
    type of one of them, and chooses the format of request and reply bodies. A value
    that cannot be encoded or decoded in the format, such as object metadata in
    msgpack, is sent or accepted as JSON instead.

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
        format: str = DEFAULT_FORMAT,
        tls_chain: PathLike | None = None,
        tls_cert: PathLike | None = None,
        tls_key: PathLike | None = None,
        tls_ca_cert: PathLike | None = None,
        ssl_context: ssl.SSLContext | None = None,
        transport: httpx.BaseTransport | None = None,
        username: str | None = None,
        password: str | None = None,
    ) -> None:
        super().__init__(
            dsn,
            timeout=timeout,
            format=format,
            tls_chain=tls_chain,
            tls_cert=tls_cert,
            tls_key=tls_key,
            tls_ca_cert=tls_ca_cert,
            ssl_context=ssl_context,
            custom_transport=transport is not None,
            username=username,
            password=password,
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
        # Held while the token of an audience is read or replaced.
        self._locks: dict[str, threading.Lock] = {}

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

    def retrieve_database(
        self, name: str, *, if_none_match: IfNoneMatch | None = None
    ) -> Database:
        """
        Returns the metadata of the database with the name, in any case. If entity
        tags are given, sends them in If-None-Match and raises NotModified when the
        database still has one of those versions. Raises NotFound if there is no such
        database, or if the name is honu, InvalidETag for an invalid entity tag, and
        InvalidRequest without sending a request if the name is empty.
        """
        request = self._retrieve_database_request(name, if_none_match=if_none_match)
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

    def retrieve_collection(
        self, collection_id: str, *, if_none_match: IfNoneMatch | None = None
    ) -> Collection:
        """
        Returns the metadata of the collection with the ID or name. If entity tags are
        given, sends them in If-None-Match and raises NotModified when the collection
        still has one of those versions. Raises NotFound if there is no such
        collection, and InvalidETag for an invalid entity tag.
        """
        request = self._retrieve_collection_request(
            collection_id, if_none_match=if_none_match
        )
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

    def list_indexes(self, collection_id: str) -> list[Index]:
        """
        Returns the indexes of the collection with the ID or name. Raises NotFound if
        there is no such collection.
        """
        request = self._list_indexes_request(collection_id)
        return read_list(self._send(request), Index)

    def create_index(self, collection_id: str, index: Index) -> Index:
        """
        Adds an index to the collection with the ID or name, and returns it with the
        ID that the replica derived from the collection and the index name::

            tags = honu.Index(
                "tag", honu.IndexType.UNIQUE, honu.Field("tag", honu.FieldType.STRING)
            )
            tags = client.create_index("ducks", tags)

        The index must not have an ID. The replica fills it from the objects that the
        collection already holds. If an object cannot be indexed, such as a second
        object with the same value in a UNIQUE index, the index is not created.

        Raises AlreadyExists for such a duplicate value, an APIError (400) for an
        index name that is taken or an index with an ID, and NotFound if there is no
        such collection.
        """
        request = self._create_index_request(collection_id, index)
        return read_reply(self._send(request), Index)

    def retrieve_index(self, collection_id: str, index_id: str) -> Index:
        """
        Returns the index with the ID or name. Raises NotFound if there is no such
        collection or index.
        """
        request = self._retrieve_index_request(collection_id, index_id)
        return read_reply(self._send(request), Index)

    def update_index(self, collection_id: str, index: Index) -> Index:
        """
        Checks an update to an index, identified by its ID if it is set and by its
        name otherwise, and returns the index as the replica stores it.

        The ID, name, type, field, and ref of an index cannot be changed, so the
        replica rejects an index that differs from the stored one with an APIError
        (400) whose details list each attribute that differs. Attributes that are not
        set are not compared. Raises NotFound if there is no such collection or
        index, and InvalidRequest if the index has no ID or name.
        """
        request = self._update_index_request(collection_id, index)
        return read_reply(self._send(request), Index)

    def delete_index(self, collection_id: str, index_id: str) -> None:
        """
        Drops the index with the ID or name, deleting its entries. Raises NotFound if
        there is no such collection or index.
        """
        check_reply(self._send(self._delete_index_request(collection_id, index_id)))

    def reindex(self, collection_id: str, index_id: str | None = None) -> None:
        """
        Rebuilds the index with the ID or name from the stored documents, or every
        index of the collection if no index is given. It is for repairing lost or
        corrupted index entries. Writes to every collection of the database wait
        until the rebuild finishes.

        Raises NotFound if there is no such collection or index.
        """
        check_reply(self._send(self._reindex_request(collection_id, index_id)))

    def query_index(
        self,
        collection_id: str,
        index_id: str,
        *,
        value: IndexValue | None = None,
        prefix: IndexValue | None = None,
        start: IndexValue | None = None,
        end: IndexValue | None = None,
        data: bool = True,
    ) -> "ObjectStream":
        """
        Returns an iterator over the objects that match the query in the index with
        the ID or name of the collection, in index order: by value, then by object ID
        for objects that share a value::

            for obj in client.query_index("turtles", "length", start=10, end=20):
                print(obj.metadata.object_id, obj.data)

        Give one kind of match: value for an exact match, prefix for values that
        begin with it (STRING and BLOB indexes only), or a range of values that are
        at least start and less than end, where either may be left out. Without a
        match, every object in the index is returned. A value is a str, bytes, int,
        float, bool, datetime with a time zone, Timestamp, or UUID, and must suit
        the type of the indexed field. If data is false, the objects have their
        metadata but not their documents.

        The iteration is as for list_objects, so stopping early closes the reply. It
        raises NotFound if there is no such collection or index, and APIError (400)
        for a value that does not suit the index or more than one kind of match.
        Raises NoDatabase and InvalidRequest without sending a request, as
        retrieve_index does, InvalidRequest for a value of another type, and
        LaniUnrepresentableTime for a datetime without a time zone.
        """
        request = self._query_index_request(
            collection_id, index_id, value, prefix, start, end, data
        )
        return ObjectStream(self._open_stream, request)

    def lookup_unique(
        self, collection_id: str, index_id: str, value: IndexValue
    ) -> Object:
        """
        Returns the object that has the value in the UNIQUE index with the ID or name
        of the collection. On an index that is not UNIQUE, it returns the first of
        the objects that have the value, in object ID order.

        Raises NotFound if no live object has the value, and otherwise as query_index
        does. A value of None raises InvalidRequest.
        """
        # query_index leaves out a match that is None, which would match every object.
        if value is None:
            message = "a lookup needs a value"
            raise InvalidRequest(f"{InvalidRequest.default_message}: {message}")

        with self.query_index(collection_id, index_id, value=value) as objects:
            for obj in objects:
                return obj
        raise NotFound("no object has the value in the index")

    def create_object(
        self,
        collection_id: str,
        data: bytes,
        mime: str = AUTO,
        *,
        object_id: str | None = None,
        schema: SchemaVersion | None = None,
        owner: str | None = None,
        group: str | None = None,
    ) -> Metadata:
        """
        Stores a new object in the collection with the ID or name: the document, its
        MIME type, and optionally its schema and the owner and group IDs. Returns the
        metadata as the replica stored it, with the object's ID and first version::

            meta = client.create_object("ducks", b'{"name": "Mallard"}')
            assert meta.mime == "application/json"

        The MIME type is detected from the document by default (mime="auto"; see
        honu.mime.detect_mime). Pass it to store a document as another type, such as
        "text/csv", which is detected as plain text.

        The replica assigns the object ID unless one is given. Raises AlreadyExists if
        a live object has the ID; creating an object with the ID of a deleted object
        creates it again. Raises APIError (415) if the MIME type is "", NotFound if
        there is no such collection, and InvalidRequest without sending a request if
        the object ID is not a ULID.
        """
        request = self._create_object_request(
            collection_id, data, mime, object_id, schema, owner, group
        )
        return read_reply(self._send(request), Metadata)

    def update_object(
        self,
        collection_id: str,
        object_id: str,
        data: bytes,
        mime: str = AUTO,
        *,
        expected: Scalar | None = None,
        schema: SchemaVersion | None = None,
        owner: str | None = None,
        group: str | None = None,
    ) -> Metadata:
        """
        Stores the document as the new version of a live object, and returns the
        metadata of the new version. The MIME type is detected from the document
        by default, as in create_object. The schema, owner, and group replace those
        of the latest version if they are given, and are kept otherwise.

        If an expected version is given, the object is updated only if its latest
        version is the expected one, so that a concurrent update is not lost::

            first = client.create_object("ducks", data)
            update = client.update_object(
                "ducks", first.object_id, data, expected=first.version.scalar
            )

        Raises VersionMismatch if the latest version is not the expected one,
        NotFound if the object was never stored, Deleted if it was deleted, and
        InvalidRequest without sending a request if the object ID is not a ULID.
        """
        request = self._update_object_request(
            collection_id, object_id, data, mime, expected, schema, owner, group
        )
        return read_reply(self._send(request), Metadata)

    def object_exists(self, collection_id: str, object_id: str) -> ObjectState:
        """
        Returns whether the object is live, deleted, or was never stored, without
        reading its document::

            if client.object_exists("ducks", object_id) is honu.ObjectState.LIVE:
                ...

        A destroyed object is DELETED. Since the replica replies without a body, an
        object in a collection that does not exist is NOT_FOUND. Raises the APIError
        of any other reply, and InvalidRequest without sending a request if the
        object ID is not a ULID.
        """
        request = self._object_exists_request(collection_id, object_id)
        return decode_object_state(self._send(request))

    def retrieve_object(
        self,
        collection_id: str,
        object_id: str,
        *,
        if_none_match: IfNoneMatch | None = None,
    ) -> Object:
        """
        Returns the latest version of the object: its document as bytes, and its
        metadata, which the replica sends as headers (see Metadata.from_headers)::

            obj = client.retrieve_object("ducks", object_id)
            if obj.metadata.mime == "application/json":
                duck = json.loads(obj.data)

        The metadata has the object ID, version scalar, MIME type, schema, owner,
        group, and times; use retrieve_metadata for all of it. If entity tags are
        given, sends them in If-None-Match and raises NotModified when the latest
        version matches one of them. Raises NotFound if the object was never stored,
        Deleted if it was deleted or destroyed, InvalidETag for an invalid entity
        tag, and InvalidRequest without sending a request if the object ID is not a
        ULID.
        """
        request = self._retrieve_object_request(
            collection_id, object_id, if_none_match=if_none_match
        )
        return decode_object(self._send(request))

    def retrieve_version(
        self,
        collection_id: str,
        object_id: str,
        version: Scalar,
        *,
        if_none_match: IfNoneMatch | None = None,
    ) -> Object:
        """
        Returns the version of the object: its document as bytes, and its
        metadata, which the replica sends as headers (see retrieve_object). If
        entity tags are given, sends them in If-None-Match and raises NotModified
        when the version matches one of them. Raises NotFound if the object or
        version was never stored, Deleted if it was deleted or destroyed,
        InvalidETag for an invalid entity tag, and InvalidRequest without sending
        a request if the object ID is not a ULID.
        """
        request = self._retrieve_version_request(
            collection_id, object_id, version, if_none_match=if_none_match
        )
        return decode_object(self._send(request))

    def retrieve_version_metadata(
        self,
        collection_id: str,
        object_id: str,
        version: Scalar,
        *,
        if_none_match: IfNoneMatch | None = None,
    ) -> Metadata:
        """
        Returns the metadata of the version of the object, without its document.
        Raises the errors of retrieve_version.
        """
        request = self._retrieve_version_metadata_request(
            collection_id, object_id, version, if_none_match=if_none_match
        )
        return read_reply(self._send(request), Metadata)

    def restore_version(
        self, collection_id: str, object_id: str, version: Scalar
    ) -> Metadata:
        """
        Restores the version of the object: creates a new version with the document
        and metadata of the restored version. Returns the metadata of the new
        version. Raises NotFound if the object or version was never stored, Deleted
        if it was deleted or destroyed, and InvalidRequest without sending a
        request if the object ID is not a ULID.
        """
        request = self._restore_version_request(collection_id, object_id, version)
        return read_reply(self._send(request), Metadata)

    def retrieve_metadata(
        self,
        collection_id: str,
        object_id: str,
        *,
        if_none_match: IfNoneMatch | None = None,
    ) -> Metadata:
        """
        Returns the metadata of the latest version of the object, without its
        document. Raises the errors of retrieve_object.
        """
        request = self._retrieve_metadata_request(
            collection_id, object_id, if_none_match=if_none_match
        )
        return read_reply(self._send(request), Metadata)

    def delete_object(self, collection_id: str, object_id: str) -> None:
        """
        Deletes the object by writing a tombstone as its latest version; its earlier
        versions are kept. Creating an object with its ID creates it again. Raises
        NotFound if the object was never stored or is already deleted, and
        InvalidRequest without sending a request if the object ID is not a ULID.
        """
        request = self._delete_object_request(collection_id, object_id, False)
        check_reply(self._send(request))

    def destroy_object(self, collection_id: str, object_id: str) -> None:
        """
        Removes every version of the object, leaving a destroy marker that
        replicates, so that other replicas destroy the object too. A deleted object
        can be destroyed. Raises NotFound if the object was never stored or is
        already destroyed, and InvalidRequest without sending a request if the
        object ID is not a ULID.
        """
        request = self._delete_object_request(collection_id, object_id, True)
        check_reply(self._send(request))

    def count_objects(self, collection_id: str) -> int:
        """
        Returns the number of live objects in the collection with the ID or name;
        deleted objects are not counted. Raises NotFound if there is no such
        collection.
        """
        request = self._count_objects_request(collection_id)
        return read_reply(self._send(request), CountReply).count

    def list_objects(
        self,
        collection_id: str,
        *,
        start: str | None = None,
        tombstones: bool = False,
        destroyed: bool = False,
    ) -> "ObjectStream":
        """
        Returns an iterator over the latest version of each object in the collection,
        in order of object ID, which the replica streams without pagination::

            for obj in client.list_objects("ducks"):
                print(obj.metadata.object_id, obj.data)

        Only live objects are listed, unless tombstones is true, which adds deleted
        objects as their tombstones, or destroyed is true, which adds deleted and
        destroyed objects. start begins the list at that object ID.

        The request is sent when the iteration starts, and each object is returned as
        it arrives. The iteration raises NotFound if there is no such collection, the
        APIError of a replica that ends the stream early, and LaniTruncated if the
        stream ends before its status frame, so a partial list is never mistaken for
        a complete one. Stopping early, or closing the stream, closes the reply (see
        ObjectStream). Raises NoDatabase and InvalidRequest without sending a request,
        as the other object methods do, and InvalidRequest if start is not a ULID.
        """
        request = self._list_objects_request(
            collection_id, start, tombstones, destroyed
        )
        return ObjectStream(self._open_stream, request)

    def list_versions(self, collection_id: str, object_id: str) -> "ObjectStream":
        """
        Returns an iterator over every stored version of the object, from the newest
        to the oldest, including tombstones; a destroyed object has only its destroy
        marker. The iteration is the same as for list_objects, and raises NotFound if
        the object was never stored.
        """
        request = self._list_versions_request(collection_id, object_id)
        return ObjectStream(self._open_stream, request)

    def _send(self, request: httpx.Request, stream: bool = False) -> httpx.Response:
        """
        Sends a request with the token of its audience, if it needs one, and returns
        the reply. A token that is not fresh is replaced first. If the replica replies
        401, the token is replaced and the request is sent once more; if it cannot be
        replaced, the 401 reply is returned.

        Raises the errors of _transmit, and those of _read_token if the client cannot
        authenticate before the request is sent.
        """
        if self.closed:
            raise ClientClosed()

        audience = self._audience(request)
        if audience is None:
            return self._transmit(request, stream)

        token = self._current_token(audience)
        response = self._transmit(with_token(request, token), stream)
        if response.status_code != 401:
            return response

        # Read the reply, so that it can be returned if there is no retry.
        if stream:
            try:
                response.read()
            except httpx.TransportError as err:
                response.close()
                raise RequestFailed.from_error(err) from err

        try:
            token = self._refresh_token(audience, token)
        except HonuError as err:
            log_refresh_failure(audience, err)
            return response

        response.close()
        return self._transmit(with_token(request, token), stream)

    def _current_token(self, audience: str) -> Token:
        """
        Returns the token of the audience, authenticating if the client does not have
        a fresh one. Requests that need the same token wait for one authentication.
        """
        with self._locks.setdefault(audience, threading.Lock()):
            token = self._tokens.get(audience)
            if token is not None and token.fresh():
                return token
            return self._authenticate(audience)

    def _refresh_token(self, audience: str, used: Token) -> Token:
        """
        Returns a token to replace one that the replica rejected. If another request
        has replaced it already, that token is returned, so that requests rejected
        together cause one authentication.
        """
        with self._locks.setdefault(audience, threading.Lock()):
            token = self._tokens.get(audience)
            if token is not None and token.value != used.value:
                return token
            return self._authenticate(audience)

    def _authenticate(self, audience: str) -> Token:
        """
        Requests a new token for the audience. The caller holds its lock.
        """
        response = self._transmit(self._authenticate_request(audience))
        return self._read_token(audience, response)

    def _transmit(self, request: httpx.Request, stream: bool = False) -> httpx.Response:
        """
        Sends a request and reads its reply, raising RequestFailed (or RequestTimeout)
        if httpx cannot. If stream is true, the body of the reply is not read, and the
        caller must close the reply.
        """
        try:
            return self._http.send(request, stream=stream)
        except httpx.TransportError as err:
            raise RequestFailed.from_error(err) from err

    def _open_stream(self, request: httpx.Request) -> httpx.Response:
        """
        Sends a stream request and returns its reply once the replica has started the
        stream, without reading the stream. Raises the errors of check_stream, after
        closing the reply.
        """
        response = self._send(request, stream=True)
        try:
            if not response.is_success:
                response.read()
            check_stream(response)
        except httpx.TransportError as err:
            response.close()
            raise RequestFailed.from_error(err) from err
        except BaseException:
            response.close()
            raise
        return response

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
        format: str = DEFAULT_FORMAT,
        tls_chain: PathLike | None = None,
        tls_cert: PathLike | None = None,
        tls_key: PathLike | None = None,
        tls_ca_cert: PathLike | None = None,
        ssl_context: ssl.SSLContext | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        username: str | None = None,
        password: str | None = None,
    ) -> None:
        super().__init__(
            dsn,
            timeout=timeout,
            format=format,
            tls_chain=tls_chain,
            tls_cert=tls_cert,
            tls_key=tls_key,
            tls_ca_cert=tls_ca_cert,
            ssl_context=ssl_context,
            custom_transport=transport is not None,
            username=username,
            password=password,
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
        # Held while the token of an audience is read or replaced.
        self._locks: dict[str, asyncio.Lock] = {}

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

    async def retrieve_database(
        self, name: str, *, if_none_match: IfNoneMatch | None = None
    ) -> Database:
        """
        Returns the metadata of a database (see Client.retrieve_database).
        """
        request = self._retrieve_database_request(name, if_none_match=if_none_match)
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

    async def retrieve_collection(
        self, collection_id: str, *, if_none_match: IfNoneMatch | None = None
    ) -> Collection:
        """
        Returns the metadata of a collection (see Client.retrieve_collection).
        """
        request = self._retrieve_collection_request(
            collection_id, if_none_match=if_none_match
        )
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

    async def list_indexes(self, collection_id: str) -> list[Index]:
        """
        Returns the indexes of a collection (see Client.list_indexes).
        """
        request = self._list_indexes_request(collection_id)
        return read_list(await self._send(request), Index)

    async def create_index(self, collection_id: str, index: Index) -> Index:
        """
        Adds an index to a collection (see Client.create_index).
        """
        request = self._create_index_request(collection_id, index)
        return read_reply(await self._send(request), Index)

    async def retrieve_index(self, collection_id: str, index_id: str) -> Index:
        """
        Returns an index (see Client.retrieve_index).
        """
        request = self._retrieve_index_request(collection_id, index_id)
        return read_reply(await self._send(request), Index)

    async def update_index(self, collection_id: str, index: Index) -> Index:
        """
        Checks an update to an index (see Client.update_index).
        """
        request = self._update_index_request(collection_id, index)
        return read_reply(await self._send(request), Index)

    async def delete_index(self, collection_id: str, index_id: str) -> None:
        """
        Drops an index (see Client.delete_index).
        """
        request = self._delete_index_request(collection_id, index_id)
        check_reply(await self._send(request))

    async def reindex(self, collection_id: str, index_id: str | None = None) -> None:
        """
        Rebuilds one index or every index (see Client.reindex).
        """
        request = self._reindex_request(collection_id, index_id)
        check_reply(await self._send(request))

    def query_index(
        self,
        collection_id: str,
        index_id: str,
        *,
        value: IndexValue | None = None,
        prefix: IndexValue | None = None,
        start: IndexValue | None = None,
        end: IndexValue | None = None,
        data: bool = True,
    ) -> "AsyncObjectStream":
        """
        Returns an async iterator over the objects that match the query in the index
        (see Client.query_index). The method is not a coroutine: the request is sent
        when the iteration starts::

            async with client.query_index("turtles", "tag", value="a1") as objects:
                async for obj in objects:
                    print(obj.metadata.object_id, obj.data)
        """
        request = self._query_index_request(
            collection_id, index_id, value, prefix, start, end, data
        )
        return AsyncObjectStream(self._open_stream, request)

    async def lookup_unique(
        self, collection_id: str, index_id: str, value: IndexValue
    ) -> Object:
        """
        Returns the object that has the value in the UNIQUE index (see
        Client.lookup_unique).
        """
        if value is None:
            message = "a lookup needs a value"
            raise InvalidRequest(f"{InvalidRequest.default_message}: {message}")

        async with self.query_index(collection_id, index_id, value=value) as objects:
            async for obj in objects:
                return obj
        raise NotFound("no object has the value in the index")

    async def create_object(
        self,
        collection_id: str,
        data: bytes,
        mime: str = AUTO,
        *,
        object_id: str | None = None,
        schema: SchemaVersion | None = None,
        owner: str | None = None,
        group: str | None = None,
    ) -> Metadata:
        """
        Stores a new object in a collection (see Client.create_object).
        """
        request = self._create_object_request(
            collection_id, data, mime, object_id, schema, owner, group
        )
        return read_reply(await self._send(request), Metadata)

    async def update_object(
        self,
        collection_id: str,
        object_id: str,
        data: bytes,
        mime: str = AUTO,
        *,
        expected: Scalar | None = None,
        schema: SchemaVersion | None = None,
        owner: str | None = None,
        group: str | None = None,
    ) -> Metadata:
        """
        Stores a new version of an object (see Client.update_object).
        """
        request = self._update_object_request(
            collection_id, object_id, data, mime, expected, schema, owner, group
        )
        return read_reply(await self._send(request), Metadata)

    async def object_exists(self, collection_id: str, object_id: str) -> ObjectState:
        """
        Returns whether an object is live, deleted, or was never stored (see
        Client.object_exists).
        """
        request = self._object_exists_request(collection_id, object_id)
        return decode_object_state(await self._send(request))

    async def retrieve_object(
        self,
        collection_id: str,
        object_id: str,
        *,
        if_none_match: IfNoneMatch | None = None,
    ) -> Object:
        """
        Returns the latest version of an object (see Client.retrieve_object).
        """
        request = self._retrieve_object_request(
            collection_id, object_id, if_none_match=if_none_match
        )
        return decode_object(await self._send(request))

    async def retrieve_version(
        self,
        collection_id: str,
        object_id: str,
        version: Scalar,
        *,
        if_none_match: IfNoneMatch | None = None,
    ) -> Object:
        """
        Returns a version of an object (see Client.retrieve_version).
        """
        request = self._retrieve_version_request(
            collection_id, object_id, version, if_none_match=if_none_match
        )
        return decode_object(await self._send(request))

    async def retrieve_version_metadata(
        self,
        collection_id: str,
        object_id: str,
        version: Scalar,
        *,
        if_none_match: IfNoneMatch | None = None,
    ) -> Metadata:
        """
        Returns the metadata of a version of an object (see
        Client.retrieve_version_metadata).
        """
        request = self._retrieve_version_metadata_request(
            collection_id, object_id, version, if_none_match=if_none_match
        )
        return read_reply(await self._send(request), Metadata)

    async def restore_version(
        self, collection_id: str, object_id: str, version: Scalar
    ) -> Metadata:
        """
        Restores a version of an object (see Client.restore_version).
        """
        request = self._restore_version_request(collection_id, object_id, version)
        return read_reply(await self._send(request), Metadata)

    async def retrieve_metadata(
        self,
        collection_id: str,
        object_id: str,
        *,
        if_none_match: IfNoneMatch | None = None,
    ) -> Metadata:
        """
        Returns the metadata of an object (see Client.retrieve_metadata).
        """
        request = self._retrieve_metadata_request(
            collection_id, object_id, if_none_match=if_none_match
        )
        return read_reply(await self._send(request), Metadata)

    async def delete_object(self, collection_id: str, object_id: str) -> None:
        """
        Deletes an object (see Client.delete_object).
        """
        request = self._delete_object_request(collection_id, object_id, False)
        check_reply(await self._send(request))

    async def destroy_object(self, collection_id: str, object_id: str) -> None:
        """
        Destroys an object (see Client.destroy_object).
        """
        request = self._delete_object_request(collection_id, object_id, True)
        check_reply(await self._send(request))

    async def count_objects(self, collection_id: str) -> int:
        """
        Returns the number of live objects in a collection (see
        Client.count_objects).
        """
        request = self._count_objects_request(collection_id)
        return read_reply(await self._send(request), CountReply).count

    def list_objects(
        self,
        collection_id: str,
        *,
        start: str | None = None,
        tombstones: bool = False,
        destroyed: bool = False,
    ) -> "AsyncObjectStream":
        """
        Returns an async iterator over the latest version of each object in the
        collection (see Client.list_objects). The method is not a coroutine: the
        request is sent when the iteration starts::

            async with client.list_objects("ducks") as objects:
                async for obj in objects:
                    print(obj.metadata.object_id, obj.data)
        """
        request = self._list_objects_request(
            collection_id, start, tombstones, destroyed
        )
        return AsyncObjectStream(self._open_stream, request)

    def list_versions(self, collection_id: str, object_id: str) -> "AsyncObjectStream":
        """
        Returns an async iterator over every stored version of the object, from the
        newest to the oldest (see Client.list_versions). The method is not a
        coroutine: the request is sent when the iteration starts.
        """
        request = self._list_versions_request(collection_id, object_id)
        return AsyncObjectStream(self._open_stream, request)

    async def _send(
        self, request: httpx.Request, stream: bool = False
    ) -> httpx.Response:
        """
        Sends a request with the token of its audience (see Client._send).
        """
        if self.closed:
            raise ClientClosed()

        audience = self._audience(request)
        if audience is None:
            return await self._transmit(request, stream)

        token = await self._current_token(audience)
        response = await self._transmit(with_token(request, token), stream)
        if response.status_code != 401:
            return response

        # Read the reply, so that it can be returned if there is no retry.
        if stream:
            try:
                await response.aread()
            except httpx.TransportError as err:
                await response.aclose()
                raise RequestFailed.from_error(err) from err

        try:
            token = await self._refresh_token(audience, token)
        except HonuError as err:
            log_refresh_failure(audience, err)
            return response

        await response.aclose()
        return await self._transmit(with_token(request, token), stream)

    async def _current_token(self, audience: str) -> Token:
        """
        Returns the token of the audience (see Client._current_token).
        """
        async with self._locks.setdefault(audience, asyncio.Lock()):
            token = self._tokens.get(audience)
            if token is not None and token.fresh():
                return token
            return await self._authenticate(audience)

    async def _refresh_token(self, audience: str, used: Token) -> Token:
        """
        Replaces a rejected token (see Client._refresh_token).
        """
        async with self._locks.setdefault(audience, asyncio.Lock()):
            token = self._tokens.get(audience)
            if token is not None and token.value != used.value:
                return token
            return await self._authenticate(audience)

    async def _authenticate(self, audience: str) -> Token:
        """
        Requests a new token for the audience. The caller holds its lock.
        """
        response = await self._transmit(self._authenticate_request(audience))
        return self._read_token(audience, response)

    async def _transmit(
        self, request: httpx.Request, stream: bool = False
    ) -> httpx.Response:
        """
        Sends a request and reads its reply (see Client._transmit).
        """
        try:
            return await self._http.send(request, stream=stream)
        except httpx.TransportError as err:
            raise RequestFailed.from_error(err) from err
        except ssl.SSLError as err:
            # httpcore's asyncio backend does not wrap a TLS error after the handshake,
            # such as the alert of a replica that requires a client certificate (TLS
            # 1.3 sends it after the handshake); its blocking backend raises ReadError.
            error = httpx.ReadError(str(err), request=request)
            error.__cause__ = err
            raise RequestFailed.from_error(error) from error

    async def _open_stream(self, request: httpx.Request) -> httpx.Response:
        """
        Sends a stream request and returns its reply once the replica has started the
        stream (see Client._open_stream).
        """
        response = await self._send(request, stream=True)
        try:
            if not response.is_success:
                await response.aread()
            check_stream(response)
        except httpx.TransportError as err:
            await response.aclose()
            raise RequestFailed.from_error(err) from err
        except BaseException:
            await response.aclose()
            raise
        return response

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


class ObjectStream:
    """
    An iterator over the objects of a stream, such as the reply to list_objects or
    list_versions. The stream sends its request when the iteration starts, returns
    each object as soon as it arrives, and closes the reply when the stream ends, on
    an error, or when it is closed.

    A for loop that stops early closes the stream when the stream is no longer used.
    To close it at a set point, call close or use the stream as a context manager::

        with client.list_objects("ducks") as objects:
            first = next(objects)

    Closing a stream before its end resets it, so that the replica stops sending it
    and the connection can be reused. A stream cannot be iterated again.

    The iteration raises the APIError of a reply that is not 2xx or of a status frame
    that reports an error, UnexpectedContentType if the reply is not lani,
    LaniTruncated if the stream ends before its status frame, LaniTrailingData if
    data follows it, LaniUnknownCode for a frame of an unknown kind, and
    RequestFailed if the connection fails.
    """

    def __init__(
        self,
        open_stream: Callable[[httpx.Request], httpx.Response],
        request: httpx.Request,
    ) -> None:
        # The generator holds the reader but not the stream, so that a stream that is
        # no longer used is freed, and its reply closed, as soon as it is dropped.
        self._reader = ObjectStreamReader()
        self._objects = read_stream(open_stream, request, self._reader)

    @property
    def status(self) -> StreamStatus | None:
        """
        The status frame of the stream, once it has been read, or None before.
        """
        return self._reader.status

    def __iter__(self) -> Self:
        return self

    def __next__(self) -> Object:
        return next(self._objects)

    def close(self) -> None:
        """
        Closes the stream and its reply. Closing a stream twice, or before it has
        started, does nothing.
        """
        self._objects.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()


def read_stream(
    open_stream: Callable[[httpx.Request], httpx.Response],
    request: httpx.Request,
    reader: ObjectStreamReader,
) -> Generator[Object]:
    """
    Sends the request and returns the objects of its stream, read with the reader, as
    they arrive. The reply is closed when the generator ends or is closed, including
    when it is garbage collected.
    """
    response = open_stream(request)
    try:
        # With no chunk size, httpx yields each chunk as it arrives (an HTTP/2 DATA
        # frame) instead of waiting to fill a fixed size, so each object is returned
        # as soon as it is complete. The reader keeps a frame split across chunks.
        for chunk in response.iter_bytes():
            reader.feed(chunk)
            yield from reader
        status = reader.close()
    except httpx.TransportError as err:
        raise RequestFailed.from_error(err) from err
    finally:
        response.close()
    check_stream_status(status)


class AsyncObjectStream:
    """
    An async iterator over the objects of a stream, such as the reply to
    AsyncClient.list_objects or AsyncClient.list_versions, which behaves as
    ObjectStream does.

    An async for loop that stops early leaves the reply to be closed later by the
    event loop, once the stream is no longer used. To close it at a set point, call
    aclose or use the stream as an async context manager::

        async with client.list_objects("ducks") as objects:
            first = await anext(objects)
    """

    def __init__(
        self,
        open_stream: Callable[[httpx.Request], Awaitable[httpx.Response]],
        request: httpx.Request,
    ) -> None:
        # As in ObjectStream, the generator does not hold the stream.
        self._reader = ObjectStreamReader()
        self._objects = async_read_stream(open_stream, request, self._reader)

    @property
    def status(self) -> StreamStatus | None:
        """
        The status frame of the stream, once it has been read, or None before.
        """
        return self._reader.status

    def __aiter__(self) -> Self:
        return self

    async def __anext__(self) -> Object:
        return await anext(self._objects)

    async def aclose(self) -> None:
        """
        Closes the stream and its reply. Closing a stream twice, or before it has
        started, does nothing.
        """
        await self._objects.aclose()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.aclose()


async def async_read_stream(
    open_stream: Callable[[httpx.Request], Awaitable[httpx.Response]],
    request: httpx.Request,
    reader: ObjectStreamReader,
) -> AsyncGenerator[Object]:
    """
    Sends the request and returns the objects of its stream as they arrive (see
    read_stream).
    """
    response = await open_stream(request)
    try:
        # As in read_stream, each chunk is yielded as it arrives.
        async for chunk in response.aiter_bytes():
            reader.feed(chunk)
            for obj in reader:
                yield obj
        status = reader.close()
    except httpx.TransportError as err:
        raise RequestFailed.from_error(err) from err
    finally:
        await response.aclose()
    check_stream_status(status)


def with_token(request: httpx.Request, token: Token) -> httpx.Request:
    """
    Returns a copy of the request that sends the token as its bearer credential.
    """
    headers = httpx.Headers(request.headers)
    headers["Authorization"] = f"Bearer {token.value}"
    return httpx.Request(
        request.method,
        request.url,
        headers=headers,
        content=request.content,
        extensions=dict(request.extensions),
    )


def log_refresh_failure(audience: str, error: HonuError) -> None:
    """
    Logs why a token could not be replaced after a 401, since the caller only gets
    the 401. Neither the password nor a token is logged.
    """
    logger.debug("could not replace the token of %r after a 401: %s", audience, error)


def build_stream_request(
    endpoint: str, path: str, params: dict[str, str] | None = None
) -> httpx.Request:
    """
    Returns a GET request for a stream, which accepts lani whatever the client's
    format is, as in the Go client.
    """
    return build_request(
        endpoint, "GET", path, params=params or None, headers={"Accept": LANI}
    )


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


def check_object_id(object_id: str) -> str:
    """
    Returns the object ID in upper case, the form the replica writes it in. Raises
    InvalidRequest if it is empty or is not a ULID.
    """
    if not object_id:
        raise InvalidRequest(
            f"{InvalidRequest.default_message}: the object needs an ID"
        )
    if not is_ulid(object_id):
        message = f"the object ID must be a ULID, not {object_id!r}"
        raise InvalidRequest(f"{InvalidRequest.default_message}: {message}")
    return object_id.upper()


def object_headers(
    schema: SchemaVersion | None, owner: str | None, group: str | None
) -> dict[str, str]:
    """
    Returns the headers that send the schema, owner, and group of an object that is
    created or updated, for those that are given.
    """
    headers: dict[str, str] = {}
    if schema is not None:
        headers[HEADER_SCHEMA] = schema.header()
    if owner:
        headers[HEADER_OWNER] = owner
    if group:
        headers[HEADER_GROUP] = group
    return headers
