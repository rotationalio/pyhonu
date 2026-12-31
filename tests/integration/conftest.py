"""
Fixtures for the integration tests, which run against the replicas of the integration
profile of docker compose: one in cleartext, one with TLS, and one with mutual TLS.

Start the replicas and run the tests with::

    scripts/devcerts.sh
    docker compose --profile integration up -d
    HONU_INTEGRATION=1 uv run pytest -m integration

HONU_TEST_HOST and HONU_TEST_CERTS change the replicas' host (localhost) and the
folder of the certificates that scripts/devcerts.sh wrote (tmp/honudb/certs).

The clients authenticate as the admin user that docker-compose.yaml creates on each
replica.

A new replica has no databases, so the clients' DSNs name the test database,
pyhonutest, which is created on each replica once per test session, as pkg/honutest
does in Go.
"""

import os

from pathlib import Path
from contextlib import suppress
from dataclasses import replace, dataclass
from collections.abc import Iterator, AsyncIterator

import pytest

from mocks import INTEGRATION_ENV, integration_enabled

from honu.client import Client, AsyncClient
from honu.exceptions import JSON, LANI, MSGPACK, AlreadyExists

ROOT = Path(__file__).parents[2]
HOST = os.environ.get("HONU_TEST_HOST", "localhost")
CERTS = Path(os.environ.get("HONU_TEST_CERTS", ROOT / "tmp" / "honudb" / "certs"))

CA = str(CERTS / "ca.pem")
CHAIN = str(CERTS / "client.pem")

# The admin user that docker-compose.yaml creates on every test replica.
USERNAME = "admin"
PASSWORD = "pyhonu-integration"

# The database that the clients of the tests use, which the database fixture creates.
DATABASE = "pyhonutest"

# How long a test waits for a replica to be ready, and the timeout of each request.
READY_TIMEOUT = 30.0
TIMEOUT = 10.0


@dataclass(frozen=True)
class Replica:
    """
    A test replica, and the TLS mode and certificates that connect to it with the
    most verification: verify trusting the CA for TLS, and mutual with the client's
    chain for mutual TLS.
    """

    name: str
    port: int
    tlsmode: str
    tls_ca_cert: str | None = None
    tls_chain: str | None = None
    format: str = LANI

    def dsn(
        self, tlsmode: str | None = None, database: str = DATABASE, **options: str
    ) -> str:
        """
        Returns the DSN of the replica for the database (the test database unless
        another is given, and none if it is empty), with the replica's TLS mode unless
        another is given, and any other DSN options.
        """
        query = "&".join(
            f"{key}={value}"
            for key, value in {"tlsmode": tlsmode or self.tlsmode, **options}.items()
        )
        return f"honu://{HOST}:{self.port}/{database}?{query}"

    def client(self, database: str = DATABASE) -> Client:
        """
        Returns a blocking client of the replica in its TLS mode, for the database
        (the test database unless another is given, and none if it is empty).
        """
        return Client(
            self.dsn(database=database),
            timeout=TIMEOUT,
            format=self.format,
            tls_ca_cert=self.tls_ca_cert,
            tls_chain=self.tls_chain,
            username=USERNAME,
            password=PASSWORD,
        )

    def async_client(self, database: str = DATABASE) -> AsyncClient:
        """
        Returns an asyncio client of the replica in its TLS mode, for the database
        (see client).
        """
        return AsyncClient(
            self.dsn(database=database),
            timeout=TIMEOUT,
            format=self.format,
            tls_ca_cert=self.tls_ca_cert,
            tls_chain=self.tls_chain,
            username=USERNAME,
            password=PASSWORD,
        )


CLEARTEXT = Replica("cleartext", 3265, "disable")
TLS = Replica("tls", 3266, "verify", tls_ca_cert=CA)
MUTUAL = Replica("mutual", 3267, "mutual", tls_chain=CHAIN)
REPLICAS = [CLEARTEXT, TLS, MUTUAL]


@pytest.fixture(scope="session", autouse=True)
def certificates() -> None:
    """
    Fails the integration tests at once if the certificates are missing, rather than
    with a TLS error in every test.
    """
    if integration_enabled() and not (Path(CA).is_file() and Path(CHAIN).is_file()):
        pytest.fail(
            f"{INTEGRATION_ENV}=1 needs the certificates of scripts/devcerts.sh in "
            f"{CERTS} (set HONU_TEST_CERTS to use another folder)"
        )


@pytest.fixture(scope="session")
def replicas_ready() -> None:
    """
    Waits until every test replica is ready, once per test session, for tests that
    connect to the replicas in other ways than their own client.
    """
    for replica in REPLICAS:
        with replica.client() as client:
            client.wait_for_ready(READY_TIMEOUT)


@pytest.fixture(scope="session")
def database(replicas_ready: None) -> None:
    """
    Creates the test database on every test replica, once per test session. The
    replicas keep it until they restart, so a database that exists is kept.
    """
    for replica in REPLICAS:
        with replica.client() as client, suppress(AlreadyExists):
            client.create_database(DATABASE)


# The formats that the integration tests run in, with the names of their test IDs.
FORMATS = [(LANI, "lani"), (JSON, "json"), (MSGPACK, "msgpack")]


@pytest.fixture(
    params=[
        pytest.param((replica, format), id=f"{replica.name}-{name}")
        for replica in REPLICAS
        for format, name in FORMATS
    ]
)
def replica(request: pytest.FixtureRequest) -> Replica:
    """
    Each test replica in turn (cleartext, TLS, and mutual TLS), in each format
    (lani, JSON, and msgpack).
    """
    replica, format = request.param
    return replace(replica, format=format)


@pytest.fixture
def client(replica: Replica, database: None) -> Iterator[Client]:
    """
    A blocking client of the test database on each test replica, once the replica is
    ready.
    """
    with replica.client() as client:
        client.wait_for_ready(READY_TIMEOUT)
        yield client


@pytest.fixture
async def async_client(replica: Replica, database: None) -> AsyncIterator[AsyncClient]:
    """
    An asyncio client of the test database on each test replica, once the replica is
    ready.
    """
    async with replica.async_client() as client:
        await client.wait_for_ready(READY_TIMEOUT)
        yield client
