"""
Connect with TLS using the asyncio client, verifying the replica's certificate
and hostname (tlsmode=verify).

Generate development certificates, start the local replica with them, and run::

    scripts/devcerts.sh
    HONU_TLS_CHAIN_PATH=/data/certs/honudb.pem docker compose up -d
    uv run python examples/async/tls.py

HONU_DSN connects to another replica, with its own certificates.
"""

import os
import asyncio

from pathlib import Path
from urllib.parse import quote

import honu

# Where scripts/devcerts.sh writes the development certificates
CERTS = Path(__file__).resolve().parents[2] / "tmp" / "honudb" / "certs"
CA = quote(str(CERTS / "ca.pem"))

# tlscacert names the certificate authority that issued the replica's
# certificate. Leave it out to trust the system's authorities instead. It can also
# be given as the tls_ca_cert argument or in HONU_CLIENT_TLS_CA_CERT.
DSN = os.environ.get(
    "HONU_DSN",
    f"honu://admin:honudb@localhost?tlsmode=verify&tlscacert={CA}",
)


async def main() -> None:
    async with honu.AsyncClient(DSN) as client:
        await client.wait_for_ready(timeout=30)
        print("connected with tlsmode", client.tls_mode)
        print("replica status:", (await client.status()).status)

        # Unlike the status, this request needs the username and password
        print("databases:", len(await client.list_databases()))


if __name__ == "__main__":
    asyncio.run(main())
