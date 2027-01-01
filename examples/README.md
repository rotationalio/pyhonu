# pyhonu examples

Each example is a script that runs on its own. The same examples are written for the blocking client and for the asyncio client:

| Example | Blocking | Asyncio |
| --- | --- | --- |
| Create, read, update, and list objects | [blocking/quickstart.py](blocking/quickstart.py) | [async/quickstart.py](async/quickstart.py) |
| Streamed lists of objects and versions | [blocking/streams.py](blocking/streams.py) | [async/streams.py](async/streams.py) |
| TLS, verifying the replica | [blocking/tls.py](blocking/tls.py) | [async/tls.py](async/tls.py) |
| Mutual TLS, with a client certificate | [blocking/mtls.py](blocking/mtls.py) | [async/mtls.py](async/mtls.py) |

## Run an example

Run these commands from the root of the repository. Install pyhonu first with `uv sync`.

The quickstart and stream examples connect to a replica in cleartext:

```bash
docker compose up -d
uv run python examples/blocking/quickstart.py
```

The TLS example needs development certificates and a replica that serves TLS:

```bash
scripts/devcerts.sh
HONU_TLS_CHAIN_PATH=/data/certs/honudb.pem docker compose up -d
uv run python examples/blocking/tls.py
```

The mutual TLS example needs a replica that also verifies its clients:

```bash
HONU_TLS_CHAIN_PATH=/data/certs/honudb.pem HONU_TLS_VERIFY_CLIENTS=true docker compose up -d
uv run python examples/blocking/mtls.py
```

Run `scripts/devcerts.sh` only once; it will not replace certificates that exist.

## Connect to another replica

Every example reads its DSN from `HONU_DSN`:

```bash
HONU_DSN="honu://admin:secret@db.example.com/reef?tlsmode=verify" \
    uv run python examples/blocking/quickstart.py
```

The quickstart and stream examples create the DSN's database if it does not exist. They delete their collection when they finish, even one that existed before: `quickstart` and `streams` for the blocking examples, and `async-quickstart` and `async-streams` for asyncio.
