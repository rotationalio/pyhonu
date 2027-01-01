"""
Connect with mutual TLS using the asyncio client: the client verifies the
replica, and presents its own certificate for the replica to verify
(tlsmode=mutual).

Generate development certificates, start the local replica with them, and run::

    scripts/devcerts.sh
    HONU_TLS_CHAIN_PATH=/data/certs/honudb.pem HONU_TLS_VERIFY_CLIENTS=true \\
        docker compose up -d
    uv run python examples/async/mtls.py

HONU_DSN connects to another replica, with its own certificates.
"""

import os
import asyncio

from pathlib import Path
from urllib.parse import quote

import honu

# Where scripts/devcerts.sh writes the development certificates
CERTS = Path(__file__).resolve().parents[2] / "tmp" / "honudb" / "certs"
CHAIN = quote(str(CERTS / "client.pem"))

# tlschain is one file with the client's certificate, its CA, and its key. It can
# also be given as the tls_chain argument or in HONU_CLIENT_TLS_CHAIN. Separate
# files work too: the tlscert, tlskey, and tlscacert options.
DSN = os.environ.get(
    "HONU_DSN",
    f"honu://admin:honudb@localhost?tlsmode=mutual&tlschain={CHAIN}",
)


async def main() -> None:
    async with honu.AsyncClient(DSN) as client:
        await client.wait_for_ready(timeout=30)
        print("connected with tlsmode", client.tls_mode)
        print("replica status:", (await client.status()).status)

        # A client certificate does not replace the username and password
        print("databases:", len(await client.list_databases()))


if __name__ == "__main__":
    asyncio.run(main())
