# Honu Python Drivers

**Python driver and API client for the Honu replicated database.**

## Usage

Connect to a Honu replica with the same DSN as the Go client:

```
honu://[username[:password]@]host[:port][/db][?tlsmode=mode&timeout=duration]
```

The port defaults to 3264. `tlsmode` is `disable`, `prefer` (the default), `require`, `verify`, or `mutual`, and `timeout` limits each request, such as `30s`; by default requests have no timeout.

```python
import honu

with honu.Client("honu://localhost?tlsmode=disable") as client:
    # Wait up to 5 minutes for the replica to be ready, then check its status
    client.wait_for_ready()
    print(client.status())
```

`honu.AsyncClient` has the same methods for asyncio code:

```python
async with honu.AsyncClient("honu://localhost?tlsmode=disable") as client:
    await client.wait_for_ready()
    print(await client.status())
```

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

`docker-compose.yaml` runs a HonuDB replica on `localhost:3264` for development. Its image is the HonuDB release that this version of pyhonu targets. The replica keeps its data in `tmp/honudb`, which git ignores; delete that folder to start over with an empty database.

```bash
# Start the replica in cleartext (connect with honu://localhost?tlsmode=disable)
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

# Serve TLS (connect with honu://localhost?tlsmode=verify, trusting ca.pem)
HONU_TLS_CHAIN_PATH=/data/certs/honudb.pem docker compose up -d

# Serve mutual TLS (connect with honu://localhost?tlsmode=mutual and the client certificate)
HONU_TLS_CHAIN_PATH=/data/certs/honudb.pem HONU_TLS_VERIFY_CLIENTS=true docker compose up -d
```

Running `docker compose up -d` again without the variables switches the replica back to cleartext. Set `HONU_VERSION` to run another HonuDB release, such as `HONU_VERSION=v0.6.0`.

### Release

To release a new version, bump it in `pyproject.toml` (for example with `uv version --bump minor`), then change `__version__` in `honu/__init__.py` to match. A test fails if the two disagree.
