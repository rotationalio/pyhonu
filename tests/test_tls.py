"""
Test the TLS configuration of the clients: the SSL context of each TLS mode, which
certificate files the clients use, and TLS handshakes with them, run in memory
against a replica's SSL context.
"""

import ssl

from typing import Any, TypedDict
from pathlib import Path

import httpx
import pytest
import truststore

from mocks import (
    CA,
    KEY,
    CERT,
    CHAIN,
    MISSING,
    OTHER_CA,
    OTHER_KEY,
    OTHER_CERT,
    OTHER_CHAIN,
    SERVER_CHAIN,
    OTHER_SERVER_CHAIN,
    handshake,
    presented,
    server_context,
)

from honu.dsn import DSN, TLSMode
from honu.tls import configure_tls, create_ssl_context
from honu.certs import TLSFiles, CertFiles, ClientCertificate
from honu.client import Client, BaseClient, AsyncClient
from honu.exceptions import (
    TLSDisabled,
    CertificateKeyPair,
    InvalidCertificate,
    TLSOptionsConflict,
    CertificateConflict,
    MutualTLSCertificate,
)


class CertificateArguments(TypedDict, total=False):
    """
    The certificate arguments of the clients, which test cases pass as keyword
    arguments.
    """

    tls_chain: str | Path
    tls_cert: str
    tls_key: str
    tls_ca_cert: str


class TLSArguments(CertificateArguments, total=False):
    """
    The certificate arguments and the ssl_context argument of the clients.
    """

    ssl_context: ssl.SSLContext


CLIENTS = [
    pytest.param(Client, id="client"),
    pytest.param(AsyncClient, id="async-client"),
]


def read(path: str) -> str:
    return Path(path).read_text()


##########################################################################
## SSL contexts
##########################################################################


@pytest.mark.parametrize(
    "mode,verify_mode,check_hostname",
    [
        pytest.param(TLSMode.PREFER, ssl.CERT_NONE, False, id="prefer"),
        pytest.param(TLSMode.REQUIRE, ssl.CERT_NONE, False, id="require"),
        pytest.param(TLSMode.VERIFY, ssl.CERT_REQUIRED, True, id="verify"),
        pytest.param(TLSMode.MUTUAL, ssl.CERT_REQUIRED, True, id="mutual"),
    ],
)
def test_create_ssl_context(
    mode: TLSMode, verify_mode: ssl.VerifyMode, check_hostname: bool
):
    files = TLSFiles(ca_certs=read(CA), certificate=ClientCertificate(certfile=CHAIN))
    context = create_ssl_context(mode, files)
    assert context.minimum_version == ssl.TLSVersion.TLSv1_3
    assert context.verify_mode == verify_mode
    assert context.check_hostname == check_hostname
    assert len(context.get_ca_certs()) == 1


@pytest.mark.parametrize(
    "mode,system",
    [
        pytest.param(TLSMode.PREFER, False, id="prefer"),
        pytest.param(TLSMode.REQUIRE, False, id="require"),
        pytest.param(TLSMode.VERIFY, True, id="verify"),
    ],
)
def test_create_ssl_context_trust_store(mode: TLSMode, system: bool):
    """
    Without a CA bundle, verify uses the system's trust store; prefer and require do
    not verify, so they do not need it.
    """
    context = create_ssl_context(mode, TLSFiles())
    assert isinstance(context, truststore.SSLContext) == system
    assert context.minimum_version == ssl.TLSVersion.TLSv1_3


def test_create_ssl_context_disable():
    with pytest.raises(TLSDisabled, match="tlsmode=disable does not use TLS"):
        create_ssl_context(TLSMode.DISABLE, TLSFiles())


@pytest.mark.parametrize(
    "files",
    [
        pytest.param(TLSFiles(), id="no-files"),
        pytest.param(TLSFiles(ca_certs=read(CA)), id="ca-only"),
    ],
)
def test_create_ssl_context_mutual_without_certificate(files: TLSFiles):
    with pytest.raises(MutualTLSCertificate):
        create_ssl_context(TLSMode.MUTUAL, files)


@pytest.mark.parametrize(
    "files,message",
    [
        pytest.param(
            TLSFiles(ca_certs="-----BEGIN CERTIFICATE-----\nAAAA\n"),
            "could not load the CA certificates: ",
            id="invalid-ca",
        ),
        pytest.param(
            TLSFiles(certificate=ClientCertificate(certfile=CERT, keyfile=OTHER_KEY)),
            f"could not load client certificate {CERT} and key {OTHER_KEY}: "
            ".*KEY_VALUES_MISMATCH",
            id="key-mismatch",
        ),
        pytest.param(
            TLSFiles(certificate=ClientCertificate(certfile=MISSING)),
            f"could not load client certificate {MISSING}: .*No such file",
            id="missing-chain",
        ),
    ],
)
def test_create_ssl_context_invalid(files: TLSFiles, message: str):
    with pytest.raises(InvalidCertificate, match=message):
        create_ssl_context(TLSMode.VERIFY, files)


##########################################################################
## Handshakes
##########################################################################


@pytest.mark.parametrize(
    "mode,files,hostname,certificate",
    [
        pytest.param(TLSMode.REQUIRE, TLSFiles(), "localhost", None, id="require"),
        pytest.param(
            TLSMode.REQUIRE,
            TLSFiles(ca_certs=read(OTHER_CA)),
            "example.com",
            None,
            id="require-does-not-verify",
        ),
        pytest.param(
            TLSMode.PREFER,
            TLSFiles(ca_certs=read(OTHER_CA)),
            "example.com",
            None,
            id="prefer-does-not-verify",
        ),
        pytest.param(
            TLSMode.REQUIRE,
            TLSFiles(certificate=ClientCertificate(certfile=CHAIN)),
            "localhost",
            CERT,
            id="require-presents-certificate",
        ),
        pytest.param(
            TLSMode.VERIFY, TLSFiles(ca_certs=read(CA)), "127.0.0.1", None, id="verify"
        ),
        pytest.param(
            TLSMode.MUTUAL,
            TLSFiles(
                ca_certs=read(CA),
                certificate=ClientCertificate(certfile=CERT, keyfile=KEY),
            ),
            "localhost",
            CERT,
            id="mutual",
        ),
    ],
)
def test_handshake(
    mode: TLSMode, files: TLSFiles, hostname: str, certificate: str | None
):
    server = handshake(create_ssl_context(mode, files), server_context(), hostname)
    assert server.version() == "TLSv1.3"
    assert presented(server) == certificate


@pytest.mark.parametrize(
    "files,hostname",
    [
        pytest.param(TLSFiles(), "localhost", id="system-trust-store"),
        pytest.param(TLSFiles(ca_certs=read(OTHER_CA)), "localhost", id="other-ca"),
        pytest.param(TLSFiles(ca_certs=read(CA)), "example.com", id="wrong-hostname"),
    ],
)
def test_handshake_verify_fails(files: TLSFiles, hostname: str):
    """
    verify rejects a replica whose certificate is not from a trusted CA, or not for
    the replica's hostname.
    """
    context = create_ssl_context(TLSMode.VERIFY, files)
    with pytest.raises(ssl.SSLCertVerificationError):
        handshake(context, server_context(), hostname)


def test_handshake_untrusted_client_certificate():
    """
    A replica that requires a client certificate from its CA rejects one from another
    CA.
    """
    files = TLSFiles(ca_certs=read(CA), certificate=ClientCertificate(OTHER_CHAIN))
    server = server_context(client_cas=[CA])
    server.verify_mode = ssl.CERT_REQUIRED
    with pytest.raises(ssl.SSLCertVerificationError):
        handshake(create_ssl_context(TLSMode.MUTUAL, files), server)


@pytest.mark.parametrize(
    "mode",
    [
        pytest.param(TLSMode.PREFER, id="prefer"),
        pytest.param(TLSMode.REQUIRE, id="require"),
        pytest.param(TLSMode.VERIFY, id="verify"),
    ],
)
def test_handshake_requires_tls_1_3(mode: TLSMode):
    server = server_context()
    server.maximum_version = ssl.TLSVersion.TLSv1_2
    context = create_ssl_context(mode, TLSFiles(ca_certs=read(CA)))
    with pytest.raises(ssl.SSLError, match="UNSUPPORTED_PROTOCOL"):
        handshake(context, server)


##########################################################################
## Certificate files of the clients
##########################################################################

ENV = {
    "chain": "HONU_CLIENT_TLS_CHAIN",
    "cert": "HONU_CLIENT_TLS_CERT",
    "key": "HONU_CLIENT_TLS_KEY",
    "ca_cert": "HONU_CLIENT_TLS_CA_CERT",
}


@pytest.mark.parametrize(
    "arguments,options,environ,certificate,trusted",
    [
        pytest.param(
            {"tls_chain": CHAIN}, "", {}, CERT, SERVER_CHAIN, id="arguments-chain"
        ),
        pytest.param(
            {"tls_cert": CERT, "tls_key": KEY, "tls_ca_cert": CA},
            "",
            {},
            CERT,
            SERVER_CHAIN,
            id="arguments-cert-and-key",
        ),
        pytest.param(
            {"tls_chain": Path(CHAIN)}, "", {}, CERT, SERVER_CHAIN, id="arguments-path"
        ),
        pytest.param({}, f"tlschain={CHAIN}", {}, CERT, SERVER_CHAIN, id="dsn-chain"),
        pytest.param(
            {},
            f"tlscert={CERT}&tlskey={KEY}&tlscacert={CA}",
            {},
            CERT,
            SERVER_CHAIN,
            id="dsn-cert-and-key",
        ),
        pytest.param({}, "", {"chain": CHAIN}, CERT, SERVER_CHAIN, id="env-chain"),
        pytest.param(
            {},
            "",
            {"cert": CERT, "key": KEY, "ca_cert": CA},
            CERT,
            SERVER_CHAIN,
            id="env-cert-and-key",
        ),
        pytest.param(
            {"tls_chain": OTHER_CHAIN},
            f"tlschain={CHAIN}",
            {},
            OTHER_CERT,
            OTHER_SERVER_CHAIN,
            id="arguments-over-dsn",
        ),
        pytest.param(
            {"tls_chain": OTHER_CHAIN},
            "",
            {"chain": CHAIN},
            OTHER_CERT,
            OTHER_SERVER_CHAIN,
            id="arguments-over-env",
        ),
        pytest.param(
            {},
            f"tlschain={OTHER_CHAIN}",
            {"chain": CHAIN},
            OTHER_CERT,
            OTHER_SERVER_CHAIN,
            id="dsn-over-env",
        ),
        pytest.param(
            {"tls_chain": CHAIN, "tls_ca_cert": OTHER_CA},
            "",
            {},
            CERT,
            OTHER_SERVER_CHAIN,
            id="ca-bundle-over-chain",
        ),
        pytest.param(
            {"tls_cert": OTHER_CERT, "tls_key": OTHER_KEY},
            f"tlscacert={CA}",
            {},
            OTHER_CERT,
            SERVER_CHAIN,
            id="certificate-from-arguments-ca-from-dsn",
        ),
        pytest.param(
            {"tls_ca_cert": OTHER_CA},
            "",
            {"chain": CHAIN},
            CERT,
            OTHER_SERVER_CHAIN,
            id="ca-from-arguments-certificate-from-env",
        ),
        pytest.param(
            {"tls_chain": CHAIN},
            "",
            {"chain": MISSING},
            CERT,
            SERVER_CHAIN,
            id="env-not-read",
        ),
    ],
)
@pytest.mark.parametrize("cls", CLIENTS)
def test_client_certificate_files(
    monkeypatch: pytest.MonkeyPatch,
    cls: type[BaseClient],
    arguments: CertificateArguments,
    options: str,
    environ: dict[str, str],
    certificate: str,
    trusted: str,
):
    """
    The client presents the client certificate from the first source that sets it,
    and trusts the CAs from the first source that sets them, as the Go client's
    TestCertificateFiles checks.
    """
    for key, value in environ.items():
        monkeypatch.setenv(ENV[key], value)

    dsn = "honu://localhost?tlsmode=mutual" + (f"&{options}" if options else "")
    client = cls(dsn, **arguments)
    assert client.ssl_context is not None

    server = handshake(client.ssl_context, server_context(trusted))
    assert presented(server) == certificate

    # The replica of the other CA is not trusted.
    untrusted = OTHER_SERVER_CHAIN if trusted == SERVER_CHAIN else SERVER_CHAIN
    with pytest.raises(ssl.SSLCertVerificationError):
        handshake(client.ssl_context, server_context(untrusted))


@pytest.mark.parametrize(
    "dsn,arguments,environ,cls",
    [
        pytest.param(
            "honu://localhost?tlsmode=mutual", {}, {}, MutualTLSCertificate, id="mutual"
        ),
        pytest.param(
            "honu://localhost?tlsmode=mutual",
            {"tls_ca_cert": CA},
            {"ca_cert": OTHER_CA},
            MutualTLSCertificate,
            id="mutual-ca-only",
        ),
        pytest.param(
            "honu://localhost?tlsmode=verify",
            {"tls_cert": CERT},
            {},
            CertificateKeyPair,
            id="cert-without-key",
        ),
        pytest.param(
            "honu://localhost?tlsmode=verify",
            {"tls_chain": CHAIN, "tls_cert": CERT, "tls_key": KEY},
            {},
            CertificateConflict,
            id="chain-and-cert",
        ),
        pytest.param(
            "honu://localhost?tlsmode=verify",
            {"tls_chain": MISSING},
            {},
            InvalidCertificate,
            id="missing-chain",
        ),
        pytest.param(
            "honu://localhost?tlsmode=verify",
            {},
            {"chain": MISSING},
            InvalidCertificate,
            id="missing-env-chain",
        ),
        pytest.param(
            "honu://localhost?tlsmode=verify",
            {"tls_cert": CERT, "tls_key": OTHER_KEY},
            {},
            InvalidCertificate,
            id="key-mismatch",
        ),
        pytest.param(
            "honu://localhost?tlsmode=disable",
            {"tls_ca_cert": CA},
            {},
            TLSDisabled,
            id="disable",
        ),
    ],
)
@pytest.mark.parametrize("client", CLIENTS)
def test_client_certificate_files_invalid(
    monkeypatch: pytest.MonkeyPatch,
    client: type[BaseClient],
    dsn: str,
    arguments: CertificateArguments,
    environ: dict[str, str],
    cls: type[Exception],
):
    for key, value in environ.items():
        monkeypatch.setenv(ENV[key], value)

    with pytest.raises(cls):
        client(dsn, **arguments)


@pytest.mark.parametrize("cls", CLIENTS)
def test_client_disable_ignores_environment(
    monkeypatch: pytest.MonkeyPatch, cls: type[BaseClient]
):
    monkeypatch.setenv(ENV["chain"], MISSING)
    assert cls("honu://localhost?tlsmode=disable").ssl_context is None


@pytest.mark.parametrize("cls", CLIENTS)
def test_client_prefer_works_like_require(cls: type[BaseClient]):
    context = cls("honu://localhost?tlsmode=prefer").ssl_context
    assert context is not None
    assert context.verify_mode == ssl.CERT_NONE
    assert handshake(context, server_context(), "example.com").version() == "TLSv1.3"


##########################################################################
## ssl_context and transport arguments
##########################################################################


@pytest.mark.parametrize("cls", CLIENTS)
def test_client_ssl_context(monkeypatch: pytest.MonkeyPatch, cls: type[BaseClient]):
    """
    An ssl_context is used as it is, and the environment is ignored.
    """
    monkeypatch.setenv(ENV["chain"], MISSING)
    context = ssl.create_default_context()
    assert cls("honu://localhost?tlsmode=mutual", ssl_context=context).ssl_context is (
        context
    )


@pytest.mark.parametrize(
    "dsn,arguments,cls",
    [
        pytest.param(
            "honu://localhost",
            {"tls_chain": CHAIN},
            TLSOptionsConflict,
            id="arguments",
        ),
        pytest.param(
            f"honu://localhost?tlscacert={CA}", {}, TLSOptionsConflict, id="dsn"
        ),
        pytest.param("honu://localhost?tlsmode=disable", {}, TLSDisabled, id="disable"),
    ],
)
@pytest.mark.parametrize("client", CLIENTS)
def test_client_ssl_context_invalid(
    client: type[BaseClient],
    dsn: str,
    arguments: CertificateArguments,
    cls: type[Exception],
):
    context = ssl.create_default_context()
    with pytest.raises(cls):
        client(dsn, ssl_context=context, **arguments)


@pytest.mark.parametrize(
    "dsn,arguments",
    [
        pytest.param("honu://localhost", {"tls_ca_cert": CA}, id="arguments"),
        pytest.param(
            "honu://localhost",
            {"ssl_context": ssl.create_default_context()},
            id="ssl-context",
        ),
        pytest.param(f"honu://localhost?tlschain={CHAIN}", {}, id="dsn"),
    ],
)
def test_client_transport_conflict(dsn: str, arguments: TLSArguments):
    with pytest.raises(TLSOptionsConflict, match="transport cannot be combined"):
        Client(
            dsn,
            transport=httpx.MockTransport(lambda _: httpx.Response(200)),
            **arguments,
        )

    with pytest.raises(TLSOptionsConflict, match="transport cannot be combined"):
        AsyncClient(
            dsn,
            transport=httpx.MockTransport(lambda _: httpx.Response(200)),
            **arguments,
        )


def test_client_transport_ignores_environment(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(ENV["chain"], MISSING)
    transport = httpx.MockTransport(lambda _: httpx.Response(200))
    assert Client("honu://localhost", transport=transport).ssl_context is None


@pytest.mark.parametrize(
    "dsn,cleartext",
    [
        pytest.param("honu://localhost?tlsmode=disable", True, id="disable"),
        pytest.param(f"honu://localhost?tlschain={CHAIN}", False, id="verify"),
    ],
)
@pytest.mark.parametrize(
    "cls,http",
    [
        pytest.param(Client, "Client", id="client"),
        pytest.param(AsyncClient, "AsyncClient", id="async-client"),
    ],
)
def test_client_passes_ssl_context_to_httpx(
    monkeypatch: pytest.MonkeyPatch,
    cls: type[BaseClient],
    http: str,
    dsn: str,
    cleartext: bool,
):
    """
    The client gives httpx its SSL context, or verify=False in cleartext.
    """
    calls: list[Any] = []
    original = getattr(httpx, http)

    def spy(**kwargs: object) -> object:
        calls.append(kwargs["verify"])
        return original(**kwargs)

    monkeypatch.setattr(httpx, http, spy)
    client = cls(dsn)
    expected = False if cleartext else client.ssl_context
    assert calls == [expected]
    assert cleartext == (client.ssl_context is None)


def test_configure_tls_checks_dsn_options():
    """
    configure_tls also checks the certificate options of a DSN that was created
    directly rather than by parse_dsn, which checks them itself.
    """
    dsn = DSN(host="localhost", tls_mode=TLSMode.DISABLE, options={"tlschain": CHAIN})
    with pytest.raises(TLSDisabled):
        configure_tls(dsn, CertFiles.from_arguments())
