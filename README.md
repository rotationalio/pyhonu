# Honu Python Drivers

**Python driver and API client for the Honu replicated database.**

pyhonu connects Python programs to [HonuDB](https://honudb.dev). It has a blocking client and an asyncio client with the same methods, for databases, collections, objects, versions, and indexes.

## Installation

pyhonu needs Python 3.12 or later. It is published to [PyPI](https://pypi.org/project/honudb/) as `honudb` and imported as `honu`:

```bash
# Install using pip
pip install honudb
```

```bash
# Or add it to a uv project
uv add honudb
```

## Quick start

You need a HonuDB replica to connect to; [Getting Started](https://honudb.dev/quickstart/) shows how to run one. This program creates a database and a collection, then stores and reads a document:

```python
from contextlib import suppress

import honu

dsn = "honu://admin:honudb@localhost/reef?tlsmode=disable"

with honu.Client(dsn) as client:
    # Ignore the error if the database or collection already exists
    with suppress(honu.AlreadyExists):
        client.create_database("reef")

    with suppress(honu.AlreadyExists):
        client.create_collection("ducks")

    meta = client.create_object("ducks", b'{"name": "Mallard"}')
    obj = client.retrieve_object("ducks", meta.object_id)
    print(obj.data)  # b'{"name": "Mallard"}'
```

`honu.AsyncClient` has the same methods for asyncio code:

```python
import asyncio

from contextlib import suppress

import honu

dsn = "honu://admin:honudb@localhost/reef?tlsmode=disable"


async def main() -> None:
    async with honu.AsyncClient(dsn) as client:
        with suppress(honu.AlreadyExists):
            await client.create_database("reef")

        with suppress(honu.AlreadyExists):
            await client.create_collection("ducks")

        meta = await client.create_object("ducks", b'{"name": "Mallard"}')
        obj = await client.retrieve_object("ducks", meta.object_id)
        print(obj.data)  # b'{"name": "Mallard"}'


asyncio.run(main())
```

These programs connect in cleartext, which is only safe for local development. Use `tlsmode=verify` or `tlsmode=mutual` to protect your password on a network.

## Documentation

The [Python user guide](https://honudb.dev/user-guide/python/) is on honudb.dev:

- [Databases and collections](https://honudb.dev/user-guide/python/databases/)
- [Objects, versions, and streamed lists](https://honudb.dev/user-guide/python/objects/)
- [Indexes and queries](https://honudb.dev/user-guide/python/indexes/)
- [Formats, msgpack, and lani](https://honudb.dev/user-guide/python/formats/)
- [Errors](https://honudb.dev/user-guide/python/errors/)

[Connecting to Honu](https://honudb.dev/user-guide/connecting/) describes the DSN, TLS, certificates, and authentication.

## Examples

The [examples](https://github.com/rotationalio/pyhonu/tree/main/examples) are scripts that you can run, for blocking and asyncio code: a quickstart, streamed lists, TLS, and mutual TLS.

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

`docker-compose.yaml` runs a HonuDB replica on `localhost:3264` for development. Its image is the HonuDB release that this version of pyhonu targets. The replica keeps its databases in `tmp/honudb/data`, which git ignores; delete that folder to start over with no databases. A new replica has no databases, so create one (see [Databases and collections](https://honudb.dev/user-guide/python/databases/)) before you use collections.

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

Publishing a GitHub release uploads the package to [PyPI](https://pypi.org/project/honudb/) as `honudb`. To release version 1.1.0, for example:

1. On a branch, bump the version in `pyproject.toml` with `uv version --bump minor`, then change `__version__` in `honu/__init__.py` to match. A test fails if the two disagree. Commit `uv.lock` too, since it records the version.
2. Open a pull request and merge it once CI passes.
3. Create and publish the release from `main`, with a tag of `v` and the version:

   ```bash
   gh release create v1.1.0 --target main --generate-notes
   ```

Publishing the release runs `.github/workflows/publish.yaml`. It checks that the tag matches the package version, builds the source distribution and wheel, checks them with `twine`, and uploads them to PyPI. If the tag does not match, the workflow fails before uploading anything; delete the release and its tag, fix the version or the tag, and publish again. PyPI never accepts the same version twice, so a version that was uploaded cannot be replaced, only followed by a new one.

The upload uses [trusted publishing](https://docs.pypi.org/trusted-publishers/): PyPI accepts uploads from this repository's `publish.yaml` workflow in the `pypi` environment, so no API token is stored in GitHub. A maintainer of `honudb` on PyPI sets this up once, under the project's Settings → Publishing, with the owner `rotationalio`, the repository `pyhonu`, the workflow `publish.yaml`, and the environment `pypi`.
