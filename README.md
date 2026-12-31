# Honu Python Drivers

**Python driver and API client for the Honu replicated database.**

## Usage

Connect to a Honu replica with the same DSN as the Go client:

```
honu://[username[:password]@]host[:port][/db][?tlsmode=mode&timeout=duration]
```

The path names the database whose collections the client uses, such as `reef` in `honu://localhost/reef`. The port defaults to 3264. `tlsmode` is `disable`, `prefer` (the default), `require`, `verify`, or `mutual`, and `timeout` limits each request, such as `30s`; by default requests have no timeout.

```python
import honu

with honu.Client("honu://admin:honudb@localhost/reef?tlsmode=disable") as client:
    # Wait up to 5 minutes for the replica to be ready, then check its status
    client.wait_for_ready()
    print(client.status())
```

`honu.AsyncClient` has the same methods for asyncio code:

```python
async with honu.AsyncClient(
    "honu://admin:honudb@localhost/reef?tlsmode=disable"
) as client:
    await client.wait_for_ready()
    print(await client.status())
```

### Authentication

A replica requires a user for every request except its status. Give the client a username and password in the DSN, or as arguments:

```python
# In the DSN, with reserved characters percent-encoded (the password is "p@ss/word")
client = honu.Client("honu://admin:p%40ss%2Fword@db.example.com/reef?tlsmode=verify")

# As arguments, which need no encoding
client = honu.Client(
    "honu://db.example.com/reef?tlsmode=verify",
    username="admin",
    password="p@ss/word",
)
```

Each argument overrides the matching part of the DSN. A username without a password, or a password without a username, raises `honu.IncompleteCredentials`. The examples here use `admin` and `honudb`, the admin user of the [local replica](#run-a-local-honudb).

**Use `tlsmode=verify` or `tlsmode=mutual` with credentials.** They are the only modes that guarantee your password and tokens are secure:

| `tlsmode` | What can read the password and tokens |
| --- | --- |
| `disable` | Anyone on the network, since they are sent in cleartext. |
| `prefer` (the default) | Anyone on the network if the replica has no TLS or an attacker makes it look that way. An attacker who impersonates the replica. |
| `require` | An attacker who impersonates the replica, since its certificate is not verified. |
| `verify`, `mutual` | Only the replica. |

A client certificate does not replace a username and password: a `mutual` client needs both.

The client exchanges the username and password for a token the first time it needs one. Listing and managing databases uses one token, and each database has its own for its collections and objects. The client replaces a token a minute before it expires, and if the replica rejects a request with 401, it gets a new token and sends the request once more.

| Error | When |
| --- | --- |
| `honu.NotAuthenticated` | The username or password is wrong, or the client has none. |
| `honu.PermissionDenied` | The replica does not permit the request. |
| `honu.ServiceUnavailable` | The replica is busy with other authentication requests; try again. |

### Databases

A replica holds databases, and each database holds its own collections. A new replica has no databases, so create one before you use collections. Any client can list, create, retrieve, and drop databases, whether or not its DSN names one:

```python
with honu.Client("honu://admin:honudb@localhost?tlsmode=disable") as client:
    reef = client.create_database("reef")
    print(reef.id, reef.version)

    reef = client.retrieve_database("reef")

    for database in client.list_databases():
        print(database)

    # Drop the database and all of its collections
    client.drop_database("reef")
```

Database, collection, and index names are case-insensitive: the replica stores them in lowercase, so `Reef` and `reef` name the same database. A name may contain letters, digits, underscores, and dashes, and cannot start with a digit or a dash. `honu` is reserved for the replica's system database. The DSN's database must be a valid name, or the client raises `honu.InvalidDSN`.

Creating a database that exists raises `honu.AlreadyExists`, and a database that does not exist raises `honu.NotFound`.

### Collections

A collection holds objects, and is named by its unique name or by the ID the replica gives it. The client lists, creates, retrieves, updates, and drops the collections of its DSN's database; a client whose DSN names no database raises `honu.NoDatabase` instead:

```python
with honu.Client("honu://admin:honudb@localhost/reef?tlsmode=disable") as client:
    ducks = client.create_collection("ducks")
    print(ducks.id, ducks.version)

    # Retrieve a collection by its name or its ID
    ducks = client.retrieve_collection("ducks")

    # Update a collection, found by its ID or else its name; names cannot change
    ducks = client.update_collection(honu.Collection("ducks", permissions=6))

    for collection in client.list_collections():
        print(collection)

    # Drop the collection and all its objects
    client.delete_collection("ducks")
```

Collections are frozen dataclasses: to change one, make a new one with `dataclasses.replace`. `create_collection` takes a name or a `honu.Collection` with more metadata. Creating a collection that exists raises `honu.AlreadyExists`, and a collection that does not exist raises `honu.NotFound`.

### Objects

An object is a document stored in a collection, as bytes, with its MIME type. Every write makes a new version of the object, and each version has metadata: the object's ID, the version, the MIME type, and the schema, owner, and group, if they are set.

```python
with honu.Client("honu://admin:honudb@localhost/reef?tlsmode=disable") as client:
    # Store a document; the replica assigns the object's ID and first version
    meta = client.create_object("ducks", b'{"name": "Mallard"}')
    print(meta.object_id, meta.version.scalar, meta.mime)  # ... 1.1 application/json

    # Retrieve the document and its metadata
    obj = client.retrieve_object("ducks", meta.object_id)
    duck = json.loads(obj.data)

    # Write a new version, only if no one else has written one since
    meta = client.update_object(
        "ducks", meta.object_id, b'{"name": "Teal"}', expected=meta.version.scalar
    )

    print(client.count_objects("ducks"))  # 1

    # Delete the object, keeping its versions, or destroy it and its versions
    client.delete_object("ducks", meta.object_id)
    client.destroy_object("ducks", meta.object_id)
```

The client detects a document's MIME type unless you give one: a JSON object or array is `application/json`, other UTF-8 text is `text/plain; charset=utf-8`, and binary formats such as PNG and PDF are recognized by their first bytes. Pass the type as the third argument, such as `"text/csv"`, when the detected type is not the one you want. `create_object` and `update_object` also take the `schema` (a `honu.SchemaVersion`), `owner`, and `group` as keyword arguments, and `create_object` takes the `object_id` to store the object under.

Object IDs are ULIDs, such as `01KCDH9B8XQ0A1N7V5JZQ2R3T0`, and the client raises `honu.InvalidRequest` for any other ID without sending a request. The other errors come from the replica:

| Error | When |
| --- | --- |
| `honu.AlreadyExists` | An object with the ID is live. |
| `honu.NotFound` | The object or the collection does not exist, or is already deleted when deleting it. |
| `honu.Deleted` | The object was deleted. Its `tombstone` has the metadata of the deleting version, when the replica sends it. |
| `honu.VersionMismatch` | The latest version is not the `expected` version of an update. |

`retrieve_object` reads the metadata from the reply's headers, which do not include all of it, such as the collection ID. Use `retrieve_metadata` for all of it. To check an object without reading it, `object_exists` returns `honu.ObjectState.LIVE`, `DELETED`, or `NOT_FOUND`.

#### Lists of objects and versions

`list_objects` returns the latest version of each object in a collection, in order of object ID. `list_versions` returns every version of an object, newest first, including its tombstone. Both read the replica's stream as it arrives, without pagination, so a long list is never held in memory at once:

```python
with honu.Client("honu://admin:honudb@localhost/reef?tlsmode=disable") as client:
    for obj in client.list_objects("ducks"):
        print(obj.metadata.object_id, obj.data)

    # Include deleted objects, or deleted and destroyed ones, from a starting ID
    client.list_objects("ducks", tombstones=True)
    client.list_objects("ducks", destroyed=True, start="01KCDH9B8XQ0A1N7V5JZQ2R3T0")

    # Stop early: leaving the with block closes the stream
    with client.list_objects("ducks") as objects:
        first = next(objects)
```

The request is sent when the iteration starts, so errors such as `honu.NotFound` for a missing collection are raised by the loop, not by the call. A list that ends before its last frame raises `honu.LaniTruncated`, and a list that the replica ends early raises the `honu.APIError` it reports, so a partial list is never mistaken for a complete one.

Stopping a list early closes its stream, so the replica stops sending it and the client can send the next request. A blocking `for` loop that stops early closes the stream as soon as the stream is no longer used. In the asyncio client, the event loop closes it later, so use `async with` or `aclose()` to close it at once:

```python
async with client.list_objects("ducks") as objects:
    async for obj in objects:
        ...
```

### Versions

Every write to an object creates a new version. `retrieve_version` reads a specific version by its scalar (a `honu.Scalar` such as `Scalar(1, 2)`), and `retrieve_version_metadata` reads its metadata without its document. `restore_version` creates a new version with the document and metadata of an earlier one:

```python
from honu.metadata import Scalar

with honu.Client("honu://admin:honudb@localhost/reef?tlsmode=disable") as client:
    meta = client.create_object("ducks", b"v1")
    client.update_object("ducks", meta.object_id, b"v2")

    # Read the first version
    obj = client.retrieve_version("ducks", meta.object_id, Scalar(1, 1))
    assert obj.data == b"v1"

    # Restore it as the latest version
    restored = client.restore_version("ducks", meta.object_id, Scalar(1, 1))
    assert client.retrieve_object("ducks", meta.object_id).data == b"v1"
```

`retrieve_version` raises `honu.NotFound` for a version that was never stored, and `honu.Deleted` for a deleted object. `restore_version` raises `honu.NotFound` for a missing version and `honu.Deleted` for a deleted object.

### Indexes

An index finds objects by the value of a field in their documents. A `UNIQUE` index allows each value once, and an `INDEX` allows objects to share a value. A collection with indexes stores only JSON and msgpack documents.

```python
from datetime import UTC, datetime

import honu

from honu import Field, FieldType, Index, IndexType

with honu.Client("honu://admin:honudb@localhost/reef?tlsmode=disable") as client:
    client.create_collection("turtles")

    # Create indexes; the replica fills them from the objects already stored
    client.create_index(
        "turtles", Index("tag", IndexType.UNIQUE, Field("tag", FieldType.STRING))
    )
    client.create_index(
        "turtles", Index("length", IndexType.INDEX, Field("length", FieldType.INT))
    )
    client.create_index(
        "turtles", Index("seen", IndexType.INDEX, Field("seen", FieldType.TIME))
    )

    client.create_object(
        "turtles",
        b'{"tag": "green", "length": 95, "seen": "2026-12-15T00:00:00Z"}',
    )

    # The one object with a value in a UNIQUE index, or honu.NotFound
    turtle = client.lookup_unique("turtles", "tag", "green")

    # An exact value, a prefix, or a range
    client.query_index("turtles", "length", value=95)
    client.query_index("turtles", "tag", prefix="gr")
    for obj in client.query_index("turtles", "length", start=90, end=180):
        print(obj.metadata.object_id, obj.data)

    # Every turtle seen since a time, without the documents
    since = datetime(2026, 12, 14, tzinfo=UTC)
    client.query_index("turtles", "seen", start=since, data=False)

    for index in client.list_indexes("turtles"):
        print(index.name, index.type)
    print(client.retrieve_index("turtles", "tag").field)

    # Rebuild one index or all of them, then drop an index
    client.reindex("turtles", "tag")
    client.reindex("turtles")
    client.delete_index("turtles", "length")
```

`query_index` streams its results in order of value, then of object ID, and behaves as the lists above do: the request is sent when the iteration starts, and stopping early closes the stream. Give one kind of match, or none for every object in the index:

| Match | Returns the objects whose field |
| --- | --- |
| `value=v` | is `v` |
| `prefix=p` | starts with `p`, for `STRING` and `BLOB` fields |
| `start=s, end=e` | is at least `s` and less than `e`; leave either out to leave that end open |

A value is a `str`, `bytes`, `int`, `float`, `bool`, `datetime` with a time zone, `honu.Timestamp`, or `uuid.UUID`, and must suit the type of the field. A ULID is a `str`.

An index cannot be changed: `update_index` accepts only an update that changes nothing. To change one, delete it and create it again. The replica reports these errors:

| Error | When |
| --- | --- |
| `honu.AlreadyExists` | A write, or a new `UNIQUE` index over stored objects, would repeat a unique value. A new index is then not created. |
| `honu.NotFound` | The index or the collection does not exist, or no object has the value of a lookup. |
| `honu.APIError` | The request is invalid (400), such as an index name that is taken, a change to an index, or a value that does not suit the field. A write of a document that is not JSON or msgpack is a 415, and of one whose value does not suit an index is a 422. |

### Msgpack documents

Msgpack is a space efficient binary encoding of JSON data that can be indexed on Honu and is generally a better choice for database storage than raw JSON. `honu.encode_msgpack` returns the document and its MIME type, which you can pass straight to `create_object` or `update_object`. `honu.decode_msgpack` decodes the document of a retrieved or listed object:

```python
from datetime import UTC, datetime
from dataclasses import dataclass


@dataclass
class Duck:
    name: str
    banded: datetime


duck = Duck("mallard", datetime(2026, 4, 12, 7, 30, tzinfo=UTC))

with honu.Client("honu://admin:honudb@localhost/reef?tlsmode=disable") as client:
    meta = client.create_object("ducks", *honu.encode_msgpack(duck))
    obj = client.retrieve_object("ducks", meta.object_id)

    fields = honu.decode_msgpack(obj)  # {"name": "mallard", "banded": datetime(...)}
    assert Duck(**fields) == duck
```

Dicts, lists, strings, bytes, numbers, booleans, `None`, and datetimes can be encoded. So can dataclasses, named tuples, and objects with an `asdict` or `_asdict` method, which are stored as maps. Decoding returns a `dict` for a map and a `list` for an array, so rebuild your own types yourself. The map keys are your field names: for a Go program to read them, the `msg` tags of its struct must match.

**Timestamps are msgpack extension type 5**, the type that the Go client's [msgp](https://github.com/tinylib/msgp) library writes: int64 seconds since the Unix epoch and int32 nanoseconds, big-endian. It is not the standard msgpack timestamp (type -1), so other msgpack libraries need a hook to read it. `decode_msgpack` reads both types. A datetime must have a time zone, and is decoded in UTC. A datetime holds only microseconds, so finer nanoseconds written by Go are dropped.

`encode_msgpack` raises `honu.UnencodableDocument` for a value it cannot encode. `decode_msgpack` raises `honu.NotMsgpack` if the object's MIME type is not `application/msgpack`, `honu.InvalidMsgpack` if the document cannot be decoded, and its subclass `honu.MsgpackTrailingData` if there is data after the value.

### Conditional retrieves

A retrieve of one database, collection, object, or version can ask the replica whether it has changed. Pass the version you already hold as `if_none_match` to `retrieve_database`, `retrieve_collection`, `retrieve_object`, `retrieve_metadata`, `retrieve_version`, or `retrieve_version_metadata`. If it still matches, the replica replies `304 Not Modified` and the client raises `honu.NotModified` without decoding a body, so you keep the copy you have:

```python
meta = client.retrieve_metadata("ducks", object_id)

try:
    meta = client.retrieve_metadata(
        "ducks", object_id, if_none_match=meta.version.scalar
    )
except honu.NotModified:
    pass  # The metadata has not changed; keep the copy you already have
```

The tag can be a `honu.Scalar`, an unquoted version string such as `"1.2"`, or `"*"` to match any existing resource. Pass a list or another iterable for several tags, such as `if_none_match=[Scalar(1, 1), "1.2"]`. A malformed or already quoted tag raises `honu.InvalidETag` before the request is sent. A missing or deleted resource still raises `honu.NotFound` or `honu.Deleted`, whatever the tag is.

### Formats

The client sends requests and accepts replies in [lani](#lani) by default, as the Go client does. The `format` argument chooses msgpack or JSON instead. To use JSON for every request and reply, pass `format="json"`:

```python
with honu.Client(
    "honu://admin:honudb@localhost/reef?tlsmode=disable", format="json"
) as client:
    print(client.status())
```

`format` accepts `lani`, `msgpack`, `json`, or their media types (`application/honu+lani`, `application/msgpack`, and `application/json`), in any case. A value that cannot be encoded or decoded in the format is sent or accepted as JSON instead. With `format="msgpack"`, databases, collections, and the other replies are msgpack, but object metadata is JSON, since it has no msgpack encoding. Object and version streams are always lani, whatever the format, since the replica streams them only in lani.

The format only chooses how the client talks to the replica. It does not change your documents; to store a document as msgpack, see [Msgpack documents](#msgpack-documents).

### Lani

[Lani](https://honudb.dev/architecture/lani/) is the binary format that Honu stores metadata in. `honu.lani` encodes and decodes it. Lani has no field names: a type writes its fields in a fixed order with an `Encoder` and reads them back in the same order with a `Decoder`. A type that does this has an `encode_lani` method and a `decode_lani` class method, as `honu.Scalar` does:

```python
from honu import Scalar
from honu.lani import marshal, unmarshal

data = marshal(Scalar(8, 12))  # b"\x02\x08\x0c": the size 2, then the PID and VID
scalar = unmarshal(data, Scalar)
```

`marshal` returns a frame: the size of the encoding as a uvarint, followed by the encoding. To read frames from a stream as its chunks arrive, feed the chunks to a `honu.lani.FrameReader` and iterate over it for each complete frame. Data that cannot be encoded or decoded raises a subclass of `honu.LaniError`.

Lani writes a time as int64 nanoseconds since the Unix epoch, which `honu.Timestamp` holds; `None` is Go's zero time. The `created` and `modified` times of databases, collections, objects, and versions are `Timestamp`s too. A `Timestamp` keeps the nanoseconds that a `datetime` cannot:

```python
from datetime import UTC, datetime
from honu import Timestamp

ts = Timestamp.parse("2025-09-16T12:00:00.123456789Z")
print(ts)  # 2025-09-16T12:00:00.123456789Z
ts.to_datetime()  # datetime(2025, 9, 16, 12, 0, 0, 123456, tzinfo=UTC)
Timestamp.from_datetime(datetime.now(UTC))
```

`Encoder.encode_time` also takes a `datetime` with a time zone or an `int` of nanoseconds, and `Decoder.decode_time` returns a `Timestamp`.

The metadata types (`Metadata`, `Collection`, `Database`, `Version`, and the types they hold) and the API replies (`Reply`, `StatusReply`, `CountReply`, `RestoreRequest`, `StreamStatus`) and the authentication types (`AuthenticateRequest`, `AuthenticateReply`) all encode and decode with `marshal` and `unmarshal`. A region is written as its numeric code; a code this client does not know decodes as its digits, such as `"9999"`.

An `Object` encodes in the stored object format: the storage version (1), the document, and the metadata. A tombstone stores an empty document. `honu.streams` reads the bodies that hold many values, as their chunks arrive:

- An object stream is a stored object for each object, then a `StreamStatus` that ends the stream. `ObjectStreamReader` returns the objects as they complete, and its `close` method returns the status, or raises `LaniTruncated` if the stream ended before it.
- A collection list is a frame for each collection; an empty body is an empty list. `CollectionListReader` returns the collections as they complete.

```python
from honu.streams import ObjectStreamReader

reader = ObjectStreamReader()
for chunk in body:
    reader.feed(chunk)
    for obj in reader:
        print(obj.metadata.object_id)
status = reader.close()  # StreamStatus(code=200, message="", count=2)
```

### TLS

The client speaks only HTTP/2, and uses TLS 1.3 or later in every mode except `disable`. The `tlsmode` option sets how it connects:

| `tlsmode` | Connection |
| --- | --- |
| `disable` | Cleartext. |
| `prefer` | TLS without verifying the replica's certificate, or cleartext if the replica does not have TLS. The default. |
| `require` | TLS without verifying the replica's certificate. |
| `verify` | TLS, verifying the replica's certificate and hostname. |
| `mutual` | Like `verify`, and the client presents its own certificate. |

`prefer` tries a TLS handshake before the first request, and remembers whether it worked. `verify` and `mutual` trust the system's certificate authorities unless you give a CA bundle.

Give the certificates as keyword arguments, DSN options, or environment variables:

| Certificate | Argument | DSN option | Environment variable |
| --- | --- | --- | --- |
| A Honu certificate chain (the client certificate, its CAs, and its key) | `tls_chain` | `tlschain` | `HONU_CLIENT_TLS_CHAIN` |
| A client certificate, in PEM format | `tls_cert` | `tlscert` | `HONU_CLIENT_TLS_CERT` |
| The client certificate's key, in PEM format | `tls_key` | `tlskey` | `HONU_CLIENT_TLS_KEY` |
| A CA bundle that replaces the system's CAs | `tls_ca_cert` | `tlscacert` | `HONU_CLIENT_TLS_CA_CERT` |

A chain is the simplest choice: the client presents its certificate and trusts its CAs. `tls_cert` and `tls_key` go together, and cannot be combined with a chain from the same source. A CA bundle replaces the chain's CAs.

```python
# Mutual TLS with a certificate chain
client = honu.Client("honu://db.example.com?tlsmode=mutual", tls_chain="client.pem")

# Verify the replica with your own CA, set in the DSN
client = honu.Client("honu://db.example.com?tlsmode=verify&tlscacert=/etc/honu/ca.pem")
```

Arguments win over DSN options, which win over environment variables, so a deployed program can be configured without code changes. The client certificate and the CAs are chosen separately: for example, the certificate can come from the arguments and the CAs from the environment. With `tlsmode=disable`, certificate arguments and options raise `honu.TLSDisabled`, and the environment variables are ignored.

To configure TLS yourself, pass an `ssl.SSLContext` as `ssl_context`. The client uses it as it is, ignores the environment variables, and raises `honu.TLSOptionsConflict` if you also give certificate arguments or options.

Every exception the client raises subclasses `honu.HonuError`. A reply that is not 2xx raises a `honu.APIError`, such as `honu.NotFound` for 404, and a replica that cannot be reached raises `honu.RequestFailed`, whose `error` attribute is the underlying httpx exception.

## Development

pyhonu supports Python 3.12 and later, and uses [uv](https://docs.astral.sh/uv/) to manage its environment and build the package.

```bash
# Create a virtual environment with the package and its development dependencies
uv sync

# Run the tests
uv run pytest

# Lint and format the code
uv run ruff check .
uv run ruff format .

# Check the types
uv run basedpyright

# Build the source distribution and wheel into dist/
uv build
```

### Run a local HonuDB

`docker-compose.yaml` runs a HonuDB replica on `localhost:3264` for development. Its image is the HonuDB release that this version of pyhonu targets. The replica keeps its databases in `tmp/honudb/data`, which git ignores; delete that folder to start over with no databases. A new replica has no databases, so create one (see [Databases](#databases)) before you use collections.

A replica with no users creates an admin user, `admin` with the password `honudb`. Set `HONU_AUTH_ADMIN_USERNAME` and `HONU_AUTH_ADMIN_PASSWORD` to choose others before the replica first starts; they do not change a user that exists. These are for development only.

```bash
# Start the replica in cleartext (connect with honu://admin:honudb@localhost?tlsmode=disable)
docker compose up -d

# Follow its logs, and stop it
docker compose logs -f
docker compose down
```

To connect with TLS, generate development certificates with `scripts/devcerts.sh`. It requires `openssl` and writes these files to `tmp/honudb/certs`:

| File | What it is |
| --- | --- |
| `ca.pem` | The certificate authority that issues the other certificates |
| `honudb.pem` | The replica's certificate chain: its certificate, the CA, and its key |
| `client.crt`, `client.key` | The client certificate and key, for mutual TLS |
| `client.pem` | The client certificate chain, in the same format as `honudb.pem` |

The replica's certificate is valid for `localhost`, `127.0.0.1`, and `::1`. Run the script with `--force` to replace the certificates, for example when they expire after a year.

```bash
scripts/devcerts.sh

# Serve TLS (connect with honu://admin:honudb@localhost?tlsmode=verify&tlscacert=tmp/honudb/certs/ca.pem)
HONU_TLS_CHAIN_PATH=/data/certs/honudb.pem docker compose up -d

# Serve mutual TLS (connect with honu://admin:honudb@localhost?tlsmode=mutual&tlschain=tmp/honudb/certs/client.pem)
HONU_TLS_CHAIN_PATH=/data/certs/honudb.pem HONU_TLS_VERIFY_CLIENTS=true docker compose up -d
```

Running `docker compose up -d` again without the variables switches the replica back to cleartext. Set `HONU_VERSION` to run another HonuDB release, such as `HONU_VERSION=v0.8.1`. Releases before v0.9.0 have no authentication, so use them without a username and password; releases before v0.8.0 have no databases, so pyhonu cannot reach their collections; releases before v0.8.1 do not support conditional retrieves.

### Run the integration tests

The integration tests in `tests/integration` run both clients against real HonuDB replicas, one for each TLS mode. `uv run pytest` skips them unless `HONU_INTEGRATION=1` is set. The `integration` profile of docker compose starts the replicas, which keep their data in memory and use the certificates of `scripts/devcerts.sh`. The tests authenticate as the admin user that `docker-compose.yaml` sets on each replica, and create the `pyhonutest` database there:

| Replica | Port | Connect with |
| --- | --- | --- |
| `honudb-cleartext` | 3265 | `tlsmode=disable` |
| `honudb-tls` | 3266 | `tlsmode=verify`, trusting `ca.pem` |
| `honudb-mutual` | 3267 | `tlsmode=mutual`, with `client.pem` |

```bash
# Generate the certificates once, then start the replicas
scripts/devcerts.sh
docker compose --profile integration up -d

# Run only the integration tests
HONU_INTEGRATION=1 uv run pytest -m integration

# Stop the replicas
docker compose --profile integration down
```

Set `HONU_TEST_HOST` to reach the replicas on another host, and `HONU_TEST_CERTS` to use certificates from another folder than `tmp/honudb/certs`. Restart the replicas (`docker compose --profile integration restart`) to delete their databases.

### Lani golden vectors

`tests/lani/test_golden.py` checks the lani encoder and decoder against the [golden vectors](https://honudb.dev/lani/golden.zip) that every lani implementation must match byte for byte, with a subtest for each vector. The tests download the zip once per run into the pytest cache (`.pytest_cache`). If the download fails, they use the copy from an earlier run, with a warning, and fail if there is none. To test against a local zip, such as a new version of the vectors, set `HONU_LANI_GOLDEN` to its path:

```bash
HONU_LANI_GOLDEN=path/to/golden.zip uv run pytest tests/lani/test_golden.py
```

### Msgpack golden vectors

`tests/test_msgp_golden.py` checks the msgpack codec of the API and metadata types against [golden vectors](https://honudb.dev/msgpack/golden.zip) that Honu generates from its Go types, with a subtest for each vector. The tests download and cache them as they do the lani vectors. To test against a local zip, set `HONU_MSGPACK_GOLDEN` to its path:

```bash
HONU_MSGPACK_GOLDEN=path/to/golden.zip uv run pytest tests/test_msgp_golden.py
```

### Release

Publishing a GitHub release uploads the package to [PyPI](https://pypi.org/project/honudb/) as `honudb`. To release version 0.3.0, for example:

1. On a branch, bump the version in `pyproject.toml` with `uv version --bump minor`, then change `__version__` in `honu/__init__.py` to match. A test fails if the two disagree. Commit `uv.lock` too, since it records the version.
2. Open a pull request and merge it once CI passes.
3. Create and publish the release from `main`, with a tag of `v` and the version:

   ```bash
   gh release create v0.3.0 --target main --generate-notes
   ```

Publishing the release runs `.github/workflows/publish.yaml`. It checks that the tag matches the package version, builds the source distribution and wheel, checks them with `twine`, and uploads them to PyPI. If the tag does not match, the workflow fails before uploading anything; delete the release and its tag, fix the version or the tag, and publish again. PyPI never accepts the same version twice, so a version that was uploaded cannot be replaced, only followed by a new one.

The upload uses [trusted publishing](https://docs.pypi.org/trusted-publishers/): PyPI accepts uploads from this repository's `publish.yaml` workflow in the `pypi` environment, so no API token is stored in GitHub. A maintainer of `honudb` on PyPI sets this up once, under the project's Settings → Publishing, with the owner `rotationalio`, the repository `pyhonu`, the workflow `publish.yaml`, and the environment `pypi`.
