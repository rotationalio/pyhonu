"""
Test locating the certificates of the client, with the cases of the Go client's
TestCertificateFiles (pkg/client/certs_test.go in rotationalio/honu).
"""

from pathlib import Path

import pytest

from honu.dsn import parse_dsn
from honu.certs import (
    TLSFiles,
    CertFiles,
    ClientCertificate,
    resolve,
    load_chain,
    load_key_pair,
    read_ca_bundle,
)
from honu.exceptions import (
    TLSDisabled,
    NoCACertificates,
    CertificateKeyPair,
    InvalidCertificate,
    CertificateConflict,
)

TESTDATA = Path(__file__).parent / "testdata"
CERTS = TESTDATA / "certs"
OTHER = TESTDATA / "other-certs"

CA = str(CERTS / "ca.pem")
CERT = str(CERTS / "client.crt")
KEY = str(CERTS / "client.key")
CHAIN = str(CERTS / "client.pem")
OTHER_CA = str(OTHER / "ca.pem")
OTHER_CHAIN = str(OTHER / "client.pem")
MISSING = str(TESTDATA / "missing.pem")


def read(path: str) -> str:
    return Path(path).read_text()


##########################################################################
## Sources
##########################################################################


def test_from_arguments():
    files = CertFiles.from_arguments(ca_cert=Path(CA), cert=CERT, key=Path(KEY))
    assert files == CertFiles(source="arguments", ca_cert=CA, cert=CERT, key=KEY)
    assert CertFiles.from_arguments().empty()


def test_from_dsn():
    dsn = parse_dsn(f"honu://localhost?tlschain={CHAIN}&TLSCACERT={CA}")
    files = CertFiles.from_dsn(dsn)
    assert files == CertFiles(source="dsn", ca_cert=CA, chain=CHAIN)
    assert CertFiles.from_dsn(parse_dsn("honu://localhost")).empty()


def test_from_env():
    environ = {
        "HONU_CLIENT_TLS_CA_CERT": CA,
        "HONU_CLIENT_TLS_CERT": CERT,
        "HONU_CLIENT_TLS_KEY": KEY,
        "HONU_CLIENT_TLS_CHAIN": "",
        "HONU_TLS_CHAIN_PATH": CHAIN,
    }
    files = CertFiles.from_env(environ)
    assert files == CertFiles(source="environment", ca_cert=CA, cert=CERT, key=KEY)


def test_from_env_default(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("HONU_CLIENT_TLS_CHAIN", CHAIN)
    monkeypatch.delenv("HONU_CLIENT_TLS_CA_CERT", raising=False)
    assert CertFiles.from_env() == CertFiles(source="environment", chain=CHAIN)


@pytest.mark.parametrize(
    "files",
    [
        pytest.param(CertFiles("dsn"), id="empty"),
        pytest.param(CertFiles("dsn", ca_cert=CA), id="ca-cert"),
        pytest.param(CertFiles("dsn", cert=CERT, key=KEY), id="cert-and-key"),
        pytest.param(CertFiles("dsn", chain=CHAIN), id="chain"),
        pytest.param(CertFiles("dsn", chain=CHAIN, ca_cert=CA), id="chain-and-ca"),
    ],
)
def test_check(files: CertFiles):
    files.check()


@pytest.mark.parametrize(
    "files,cls,message",
    [
        pytest.param(
            CertFiles("dsn", cert=CERT),
            CertificateKeyPair,
            "tlscert and tlskey must be set together (in the dsn)",
            id="cert-without-key",
        ),
        pytest.param(
            CertFiles("environment", key=KEY),
            CertificateKeyPair,
            "tlscert and tlskey must be set together (in the environment)",
            id="key-without-cert",
        ),
        pytest.param(
            CertFiles("arguments", chain=CHAIN, cert=CERT, key=KEY),
            CertificateConflict,
            "tlschain cannot be combined with tlscert and tlskey (in the arguments)",
            id="chain-and-cert",
        ),
    ],
)
def test_check_invalid(files: CertFiles, cls: type[Exception], message: str):
    with pytest.raises(cls) as excinfo:
        files.check()
    assert str(excinfo.value) == message


##########################################################################
## Files
##########################################################################


def test_load_chain():
    chain = load_chain(CHAIN)
    assert chain.path == CHAIN
    assert len(chain.certificates) == 2
    assert chain.certificates[0] == read(CERT).strip()
    assert chain.ca_certs == read(CA)
    assert chain.key == read(KEY).strip()


def test_load_chain_with_intermediates(tmp_path: Path):
    # The leaf, an intermediate, and the root: the CAs are everything but the leaf.
    path = tmp_path / "chain.pem"
    path.write_text(read(CERT) + read(OTHER_CA) + read(CA) + read(KEY))
    chain = load_chain(str(path))
    assert len(chain.certificates) == 3
    assert chain.ca_certs == read(OTHER_CA) + read(CA)


@pytest.mark.parametrize(
    "parts,reason",
    [
        pytest.param([], "certificate chain must begin with the leaf", id="empty"),
        pytest.param(
            [KEY, CERT, CA],
            "certificate chain must begin with the leaf certificate",
            id="key-first",
        ),
        pytest.param(
            [CERT, CA],
            "certificate chain must end with the private key",
            id="no-key",
        ),
        pytest.param(
            [CERT, KEY],
            "certificate chain must contain the leaf certificate and the root CA",
            id="no-root",
        ),
        pytest.param(
            [CERT, CA, KEY, CA],
            "private key must be the last PEM block",
            id="block-after-key",
        ),
    ],
)
def test_load_chain_invalid(tmp_path: Path, parts: list[str], reason: str):
    path = tmp_path / "chain.pem"
    path.write_text("".join(read(part) for part in parts))
    with pytest.raises(InvalidCertificate) as excinfo:
        load_chain(str(path))
    assert str(excinfo.value).startswith(f"could not load certificate chain {path}: ")
    assert reason in str(excinfo.value)


def test_load_chain_unexpected_block(tmp_path: Path):
    path = tmp_path / "chain.pem"
    request = (
        "-----BEGIN CERTIFICATE REQUEST-----\nAAAA\n-----END CERTIFICATE REQUEST-----\n"
    )
    path.write_text(read(CERT) + request + read(CA) + read(KEY))
    with pytest.raises(InvalidCertificate, match="unexpected PEM block"):
        load_chain(str(path))


def test_load_chain_missing():
    with pytest.raises(InvalidCertificate) as excinfo:
        load_chain(MISSING)
    assert str(excinfo.value) == (
        f"could not load certificate chain {MISSING}: No such file or directory"
    )


def test_load_chain_not_text(tmp_path: Path):
    path = tmp_path / "chain.der"
    path.write_bytes(b"\x30\x82\x01\xff\xfe")
    with pytest.raises(InvalidCertificate, match="not in PEM format"):
        load_chain(str(path))


def test_read_ca_bundle():
    assert read_ca_bundle(CA) == read(CA)

    # The certificates of a chain are a bundle, and its key is ignored.
    assert read_ca_bundle(CHAIN) == read(CERT) + read(CA)


@pytest.mark.parametrize(
    "content",
    [
        pytest.param("", id="empty"),
        pytest.param("not a certificate\n", id="text"),
        pytest.param(read(KEY), id="key-only"),
    ],
)
def test_read_ca_bundle_no_certificates(tmp_path: Path, content: str):
    path = tmp_path / "ca.pem"
    path.write_text(content)
    with pytest.raises(NoCACertificates) as excinfo:
        read_ca_bundle(str(path))
    assert str(excinfo.value) == f"the CA bundle has no PEM certificates: {path}"


def test_read_ca_bundle_missing():
    with pytest.raises(InvalidCertificate, match=f"could not read CA bundle {MISSING}"):
        read_ca_bundle(MISSING)


def test_load_key_pair():
    assert load_key_pair(CERT, KEY) == ClientCertificate(certfile=CERT, keyfile=KEY)


@pytest.mark.parametrize(
    "cert,key,reason",
    [
        pytest.param(CERT, MISSING, "No such file or directory", id="missing-key"),
        pytest.param(MISSING, KEY, "No such file or directory", id="missing-cert"),
        pytest.param(KEY, KEY, f"{KEY} has no PEM certificate", id="cert-is-key"),
        pytest.param(CERT, CERT, f"{CERT} has no PEM private key", id="key-is-cert"),
    ],
)
def test_load_key_pair_invalid(cert: str, key: str, reason: str):
    with pytest.raises(InvalidCertificate) as excinfo:
        load_key_pair(cert, key)
    assert str(excinfo.value) == (
        f"could not load client certificate {cert} and key {key}: {reason}"
    )


##########################################################################
## Precedence
##########################################################################

CHAIN_CERTIFICATE = ClientCertificate(certfile=CHAIN)
OTHER_CHAIN_CERTIFICATE = ClientCertificate(certfile=OTHER_CHAIN)
PAIR_CERTIFICATE = ClientCertificate(certfile=CERT, keyfile=KEY)


def arguments(**kwargs: str) -> CertFiles:
    return CertFiles("arguments", **kwargs)


def dsn(**kwargs: str) -> CertFiles:
    return CertFiles("dsn", **kwargs)


def env(**kwargs: str) -> CertFiles:
    return CertFiles("environment", **kwargs)


@pytest.mark.parametrize(
    "sources,ca_certs,certificate",
    [
        pytest.param([], None, None, id="none"),
        pytest.param([dsn(), env()], None, None, id="empty"),
        pytest.param([dsn(chain=CHAIN)], CA, CHAIN_CERTIFICATE, id="dsn-chain"),
        pytest.param(
            [dsn(ca_cert=CA, cert=CERT, key=KEY)],
            CA,
            PAIR_CERTIFICATE,
            id="dsn-cert-and-key",
        ),
        pytest.param([env(chain=CHAIN)], CA, CHAIN_CERTIFICATE, id="env-chain"),
        pytest.param(
            [env(ca_cert=CA, cert=CERT, key=KEY)],
            CA,
            PAIR_CERTIFICATE,
            id="env-cert-and-key",
        ),
        pytest.param(
            [dsn(chain=CHAIN), env(chain=OTHER_CHAIN)],
            CA,
            CHAIN_CERTIFICATE,
            id="dsn-over-env",
        ),
        pytest.param(
            [arguments(chain=CHAIN), dsn(chain=OTHER_CHAIN)],
            CA,
            CHAIN_CERTIFICATE,
            id="arguments-over-dsn",
        ),
        pytest.param(
            [arguments(ca_cert=OTHER_CA), dsn(cert=CERT, key=KEY)],
            OTHER_CA,
            PAIR_CERTIFICATE,
            id="argument-cas-dsn-certificate",
        ),
        pytest.param(
            [dsn(cert=CERT, key=KEY), env(ca_cert=OTHER_CA)],
            OTHER_CA,
            PAIR_CERTIFICATE,
            id="dsn-certificate-env-cas",
        ),
        pytest.param(
            [dsn(chain=CHAIN), env(ca_cert=OTHER_CA)],
            CA,
            CHAIN_CERTIFICATE,
            id="chain-sets-both",
        ),
        pytest.param(
            [dsn(chain=CHAIN, ca_cert=OTHER_CA)],
            OTHER_CA,
            CHAIN_CERTIFICATE,
            id="ca-cert-replaces-chain-cas",
        ),
        pytest.param(
            [arguments(chain=CHAIN), env(chain=MISSING, ca_cert=MISSING)],
            CA,
            CHAIN_CERTIFICATE,
            id="arguments-skip-env-files",
        ),
        pytest.param(
            # Once both are set, a later source is not even checked.
            [dsn(chain=CHAIN), env(cert=CERT)],
            CA,
            CHAIN_CERTIFICATE,
            id="later-source-not-checked",
        ),
        pytest.param([dsn(ca_cert=CA)], CA, None, id="cas-only"),
        pytest.param(
            [env(cert=CERT, key=KEY)], None, PAIR_CERTIFICATE, id="certificate-only"
        ),
    ],
)
def test_resolve(
    sources: list[CertFiles],
    ca_certs: str | None,
    certificate: ClientCertificate | None,
):
    expected = TLSFiles(
        ca_certs=None if ca_certs is None else read(ca_certs),
        certificate=certificate,
    )
    assert resolve(sources) == expected


@pytest.mark.parametrize(
    "sources,cls",
    [
        pytest.param([env(cert=CERT)], CertificateKeyPair, id="env-cert-without-key"),
        pytest.param(
            [env(chain=CHAIN, cert=CERT, key=KEY)],
            CertificateConflict,
            id="env-chain-and-cert",
        ),
        pytest.param(
            # The DSN sets only the CAs, so the environment is checked for the
            # certificate.
            [dsn(ca_cert=CA), env(key=KEY)],
            CertificateKeyPair,
            id="env-checked-when-needed",
        ),
        pytest.param(
            [dsn(chain=CHAIN, ca_cert=str(TESTDATA / "certs" / "client.key"))],
            NoCACertificates,
            id="empty-ca-bundle",
        ),
        pytest.param([dsn(chain=MISSING)], InvalidCertificate, id="missing-chain"),
        pytest.param(
            [env(cert=CERT, key=MISSING)], InvalidCertificate, id="missing-key"
        ),
        pytest.param(
            [dsn(chain=CHAIN, ca_cert=MISSING)],
            InvalidCertificate,
            id="missing-ca-bundle",
        ),
    ],
)
def test_resolve_invalid(sources: list[CertFiles], cls: type[Exception]):
    with pytest.raises(cls):
        resolve(sources)


##########################################################################
## DSN options
##########################################################################


@pytest.mark.parametrize(
    "uri,cls",
    [
        pytest.param(
            f"honu://admin:secret@localhost?tlscert={CERT}",
            CertificateKeyPair,
            id="cert-without-key",
        ),
        pytest.param(
            f"honu://admin:secret@localhost?tlskey={KEY}",
            CertificateKeyPair,
            id="key-without-cert",
        ),
        pytest.param(
            f"honu://admin:secret@localhost?tlschain={CHAIN}&tlscert={CERT}&tlskey={KEY}",
            CertificateConflict,
            id="chain-and-cert",
        ),
        pytest.param(
            f"honu://admin:secret@localhost?tlsmode=disable&tlschain={CHAIN}",
            TLSDisabled,
            id="chain-without-tls",
        ),
        pytest.param(
            f"honu://admin:secret@localhost?tlsmode=disable&TLSCACERT={CA}",
            TLSDisabled,
            id="ca-cert-without-tls",
        ),
    ],
)
def test_parse_dsn_certificate_options(uri: str, cls: type[Exception]):
    with pytest.raises(cls) as excinfo:
        parse_dsn(uri)
    assert "secret" not in str(excinfo.value)


def test_parse_dsn_does_not_read_files():
    """
    Parsing a DSN checks its certificate options but does not read the files, which
    the client reads when it is created.
    """
    dsn = parse_dsn(f"honu://localhost?tlschain={MISSING}")
    assert dsn.option("tlschain") == MISSING
