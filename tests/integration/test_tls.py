"""
Test every TLS mode of the clients against every test replica, as the Go client's
TestTransport does (pkg/client/transport_test.go in rotationalio/honu), and each
place a client finds its certificates: arguments, DSN options, and environment
variables.
"""

from typing import TypedDict

import pytest

from mocks import OTHER_CA, OTHER_CHAIN

from honu.client import Client, AsyncClient
from honu.exceptions import RequestFailed

from .conftest import CA, TLS, CERTS, CHAIN, MUTUAL, TIMEOUT, CLEARTEXT, Replica

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("replicas_ready")]

CERT = str(CERTS / "client.crt")
KEY = str(CERTS / "client.key")


class CertificateArguments(TypedDict, total=False):
    tls_chain: str
    tls_cert: str
    tls_key: str
    tls_ca_cert: str


# A client TLS mode, its certificate arguments, and whether it can connect to the
# replica.
TRANSPORT = [
    # A cleartext replica
    pytest.param(CLEARTEXT, "disable", {}, True, id="cleartext-disable"),
    pytest.param(CLEARTEXT, "prefer", {}, True, id="cleartext-prefer"),
    pytest.param(CLEARTEXT, "require", {}, False, id="cleartext-require"),
    pytest.param(
        CLEARTEXT, "verify", {"tls_ca_cert": CA}, False, id="cleartext-verify"
    ),
    pytest.param(
        CLEARTEXT, "mutual", {"tls_chain": CHAIN}, False, id="cleartext-mutual"
    ),
    # A TLS replica
    pytest.param(TLS, "disable", {}, False, id="tls-disable"),
    pytest.param(TLS, "prefer", {}, True, id="tls-prefer"),
    pytest.param(TLS, "require", {}, True, id="tls-require"),
    pytest.param(TLS, "verify", {}, False, id="tls-verify-system-ca"),
    pytest.param(TLS, "verify", {"tls_ca_cert": CA}, True, id="tls-verify"),
    pytest.param(
        TLS, "verify", {"tls_ca_cert": OTHER_CA}, False, id="tls-verify-other-ca"
    ),
    pytest.param(TLS, "mutual", {"tls_chain": CHAIN}, True, id="tls-mutual"),
    pytest.param(
        TLS,
        "mutual",
        {"tls_chain": OTHER_CHAIN, "tls_ca_cert": CA},
        True,
        id="tls-mutual-other-certificate",
    ),
    # A mutual TLS replica
    pytest.param(MUTUAL, "disable", {}, False, id="mutual-disable"),
    pytest.param(MUTUAL, "prefer", {}, False, id="mutual-prefer"),
    pytest.param(
        MUTUAL,
        "prefer",
        {"tls_chain": CHAIN},
        True,
        id="mutual-prefer-certificate",
    ),
    pytest.param(MUTUAL, "require", {}, False, id="mutual-require"),
    pytest.param(
        MUTUAL,
        "require",
        {"tls_chain": CHAIN},
        True,
        id="mutual-require-certificate",
    ),
    pytest.param(MUTUAL, "verify", {"tls_ca_cert": CA}, False, id="mutual-verify"),
    pytest.param(MUTUAL, "mutual", {"tls_chain": CHAIN}, True, id="mutual-mutual"),
    pytest.param(
        MUTUAL,
        "mutual",
        {"tls_chain": OTHER_CHAIN, "tls_ca_cert": CA},
        False,
        id="mutual-mutual-other-certificate",
    ),
]


@pytest.mark.parametrize("replica,tlsmode,arguments,ok", TRANSPORT)
def test_transport(
    replica: Replica, tlsmode: str, arguments: CertificateArguments, ok: bool
):
    with Client(replica.dsn(tlsmode), timeout=TIMEOUT, **arguments) as client:
        if ok:
            assert client.status().status == "ok"
        else:
            with pytest.raises(RequestFailed):
                client.status()


@pytest.mark.anyio
@pytest.mark.parametrize("replica,tlsmode,arguments,ok", TRANSPORT)
async def test_async_transport(
    replica: Replica, tlsmode: str, arguments: CertificateArguments, ok: bool
):
    async with AsyncClient(replica.dsn(tlsmode), timeout=TIMEOUT, **arguments) as c:
        if ok:
            assert (await c.status()).status == "ok"
        else:
            with pytest.raises(RequestFailed):
                await c.status()


# Where the mutual TLS client finds its certificates: arguments, DSN options, and
# environment variables, each with a chain or a separate certificate and key.
SOURCES = [
    pytest.param({"tls_chain": CHAIN}, {}, {}, id="arguments-chain"),
    pytest.param(
        {"tls_cert": CERT, "tls_key": KEY, "tls_ca_cert": CA},
        {},
        {},
        id="arguments-cert-and-key",
    ),
    pytest.param({}, {"tlschain": CHAIN}, {}, id="dsn-chain"),
    pytest.param(
        {},
        {"tlscert": CERT, "tlskey": KEY, "tlscacert": CA},
        {},
        id="dsn-cert-and-key",
    ),
    pytest.param({}, {}, {"HONU_CLIENT_TLS_CHAIN": CHAIN}, id="env-chain"),
    pytest.param(
        {},
        {},
        {
            "HONU_CLIENT_TLS_CERT": CERT,
            "HONU_CLIENT_TLS_KEY": KEY,
            "HONU_CLIENT_TLS_CA_CERT": CA,
        },
        id="env-cert-and-key",
    ),
    pytest.param(
        {"tls_chain": CHAIN},
        {"tlschain": OTHER_CHAIN},
        {"HONU_CLIENT_TLS_CHAIN": OTHER_CHAIN},
        id="arguments-over-dsn-and-env",
    ),
    pytest.param(
        {},
        {"tlschain": CHAIN},
        {"HONU_CLIENT_TLS_CHAIN": OTHER_CHAIN},
        id="dsn-over-env",
    ),
]


@pytest.mark.parametrize("arguments,options,environ", SOURCES)
def test_certificate_sources(
    monkeypatch: pytest.MonkeyPatch,
    arguments: CertificateArguments,
    options: dict[str, str],
    environ: dict[str, str],
):
    for name, value in environ.items():
        monkeypatch.setenv(name, value)

    dsn = MUTUAL.dsn("mutual", **options)
    with Client(dsn, timeout=TIMEOUT, **arguments) as client:
        assert client.status().status == "ok"


@pytest.mark.anyio
@pytest.mark.parametrize("arguments,options,environ", SOURCES)
async def test_async_certificate_sources(
    monkeypatch: pytest.MonkeyPatch,
    arguments: CertificateArguments,
    options: dict[str, str],
    environ: dict[str, str],
):
    for name, value in environ.items():
        monkeypatch.setenv(name, value)

    dsn = MUTUAL.dsn("mutual", **options)
    async with AsyncClient(dsn, timeout=TIMEOUT, **arguments) as client:
        assert (await client.status()).status == "ok"
