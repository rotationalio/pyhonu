"""
Locate the certificates that the client uses for TLS, as the Go client does (see
pkg/client/certs.go in rotationalio/honu and https://honudb.dev/user-guide/connecting/).

The certificates can be given as keyword arguments of the client, as DSN options, or
as environment variables, so that a deployed program can be configured without code
changes:

- A Honu certificate chain, the preferred way to supply a client certificate: the
  tls_chain argument, the tlschain option, or HONU_CLIENT_TLS_CHAIN.
- A client certificate and its key, as separate PEM files: the tls_cert and tls_key
  arguments, the tlscert and tlskey options, or HONU_CLIENT_TLS_CERT and
  HONU_CLIENT_TLS_KEY.
- A CA bundle, a PEM file of the CAs that verify the replica instead of the system's:
  the tls_ca_cert argument, the tlscacert option, or HONU_CLIENT_TLS_CA_CERT.

A certificate chain is a PEM file in the format of a Honu replica: the leaf
certificate, any intermediate CA certificates, the root CA certificate, and then the
leaf's private key. The client presents its leaf certificate and trusts its CAs.

Keyword arguments win over DSN options, which win over environment variables. The
trusted CAs and the client certificate are decided separately, and each comes from the
first source that sets it; only the files that are needed are read. Within one source,
tlscert and tlskey must be set together, tlschain cannot be combined with them, and a
CA bundle takes the place of a chain's CAs.
"""

import os
import re

from typing import TYPE_CHECKING
from dataclasses import dataclass
from collections.abc import Mapping, Callable, Iterable

from .exceptions import (
    NoCACertificates,
    CertificateKeyPair,
    InvalidCertificate,
    CertificateConflict,
)

if TYPE_CHECKING:  # pragma: no cover
    from .dsn import DSN

__all__ = [
    "CertFiles",
    "Chain",
    "ClientCertificate",
    "TLSFiles",
    "load_chain",
    "read_ca_bundle",
    "resolve",
]

# The DSN options that locate the certificates.
OPTION_TLS_CA_CERT = "tlscacert"
OPTION_TLS_CERT = "tlscert"
OPTION_TLS_KEY = "tlskey"
OPTION_TLS_CHAIN = "tlschain"

# The environment variables that locate the certificates. CLIENT keeps them apart from
# the replica's own HONU_TLS_CHAIN_PATH, so a client run on a replica's host does not
# pick up the replica's certificate.
ENV_TLS_CA_CERT = "HONU_CLIENT_TLS_CA_CERT"
ENV_TLS_CERT = "HONU_CLIENT_TLS_CERT"
ENV_TLS_KEY = "HONU_CLIENT_TLS_KEY"
ENV_TLS_CHAIN = "HONU_CLIENT_TLS_CHAIN"

# The sources of certificate files, for error messages.
SOURCE_ARGUMENTS = "arguments"
SOURCE_DSN = "dsn"
SOURCE_ENVIRONMENT = "environment"

# A PEM block: its type, such as CERTIFICATE, and the whole block.
PEM_BLOCK = re.compile(
    r"-----BEGIN (?P<type>[A-Z0-9 ]+)-----.*?-----END (?P=type)-----", re.DOTALL
)

CERTIFICATE_BLOCK = "CERTIFICATE"
KEY_BLOCKS = frozenset(("PRIVATE KEY", "EC PRIVATE KEY", "RSA PRIVATE KEY"))

# The reasons that a certificate chain is invalid, as in Go's pkg/certs.
NO_CERTIFICATES = "certificate chain must begin with the leaf certificate"
INCOMPLETE_CHAIN = (
    "certificate chain must contain the leaf certificate and the root CA certificate"
)
UNEXPECTED_BLOCK = "unexpected PEM block in certificate chain"
BLOCK_AFTER_KEY = "private key must be the last PEM block in the certificate chain"
MISSING_KEY = "certificate chain must end with the private key of the leaf certificate"

type PathLike = str | os.PathLike[str]

# A function that returns the exception for a file that cannot be read.
type InvalidFactory = Callable[[str], InvalidCertificate]


@dataclass(frozen=True)
class CertFiles:
    """
    The paths of the certificate files from one source: the keyword arguments of the
    client, the DSN, or the environment. An empty path is not set.
    """

    source: str
    ca_cert: str = ""
    cert: str = ""
    key: str = ""
    chain: str = ""

    @classmethod
    def from_arguments(
        cls,
        *,
        ca_cert: PathLike | None = None,
        cert: PathLike | None = None,
        key: PathLike | None = None,
        chain: PathLike | None = None,
    ) -> "CertFiles":
        """
        Returns the paths given as keyword arguments of the client.
        """
        return cls(
            source=SOURCE_ARGUMENTS,
            ca_cert=path(ca_cert),
            cert=path(cert),
            key=path(key),
            chain=path(chain),
        )

    @classmethod
    def from_dsn(cls, dsn: "DSN") -> "CertFiles":
        """
        Returns the paths in the options of a DSN.
        """
        return cls.from_options(dsn.options)

    @classmethod
    def from_options(cls, options: Mapping[str, str]) -> "CertFiles":
        """
        Returns the paths in the options of a DSN, whose names are case-insensitive.
        """
        # Imported here because honu.dsn imports this module.
        from .dsn import find_option

        return cls(
            source=SOURCE_DSN,
            ca_cert=find_option(options, OPTION_TLS_CA_CERT) or "",
            cert=find_option(options, OPTION_TLS_CERT) or "",
            key=find_option(options, OPTION_TLS_KEY) or "",
            chain=find_option(options, OPTION_TLS_CHAIN) or "",
        )

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "CertFiles":
        """
        Returns the paths in the environment (os.environ unless another mapping is
        given). An empty variable is not set.
        """
        environ = os.environ if environ is None else environ
        return cls(
            source=SOURCE_ENVIRONMENT,
            ca_cert=environ.get(ENV_TLS_CA_CERT, ""),
            cert=environ.get(ENV_TLS_CERT, ""),
            key=environ.get(ENV_TLS_KEY, ""),
            chain=environ.get(ENV_TLS_CHAIN, ""),
        )

    def empty(self) -> bool:
        """
        Returns True if no certificate file is set.
        """
        return not (self.ca_cert or self.cert or self.key or self.chain)

    def check(self) -> None:
        """
        Raises CertificateKeyPair if only one of the certificate and the key is set,
        and CertificateConflict if they are combined with a chain.
        """
        if bool(self.cert) != bool(self.key):
            raise CertificateKeyPair(
                f"{CertificateKeyPair.default_message} (in the {self.source})"
            )
        if self.chain and self.cert:
            raise CertificateConflict(
                f"{CertificateConflict.default_message} (in the {self.source})"
            )

    def load(
        self, ca_certs: bool, certificate: bool
    ) -> tuple[str | None, "ClientCertificate | None"]:
        """
        Loads the trusted CAs if ca_certs is True and the client certificate if
        certificate is True, from the files that are set, and returns them (None for
        what the files do not set). Files that are not needed are not read.
        """
        self.check()
        cas: str | None = None
        client: ClientCertificate | None = None

        # A chain supplies both, unless the CA bundle replaces its CAs.
        if self.chain and ((ca_certs and not self.ca_cert) or certificate):
            chain = load_chain(self.chain)
            if ca_certs and not self.ca_cert:
                cas = chain.ca_certs
            if certificate:
                client = ClientCertificate(certfile=chain.path)

        if certificate and self.cert:
            client = load_key_pair(self.cert, self.key)

        if ca_certs and self.ca_cert:
            cas = read_ca_bundle(self.ca_cert)

        return cas, client


@dataclass(frozen=True)
class ClientCertificate:
    """
    The files of a client certificate, as ssl.SSLContext.load_cert_chain takes them:
    a certificate file and its key file, or a chain file that has the key (keyfile is
    None).
    """

    certfile: str
    keyfile: str | None = None


@dataclass(frozen=True)
class Chain:
    """
    A certificate chain in the format of a Honu replica: its certificates in PEM
    format, leaf first, and its private key.
    """

    path: str
    certificates: tuple[str, ...]
    key: str

    @property
    def ca_certs(self) -> str:
        """
        The CA certificates of the chain (every certificate but the leaf) in PEM
        format, which the client trusts.
        """
        return "\n".join(self.certificates[1:]) + "\n"


@dataclass(frozen=True)
class TLSFiles:
    """
    The certificates that the client uses: the trusted CAs in PEM format (None for the
    system's trust store), and the client certificate (None for no certificate).
    """

    ca_certs: str | None = None
    certificate: ClientCertificate | None = None


def resolve(sources: Iterable[CertFiles]) -> TLSFiles:
    """
    Returns the trusted CAs and the client certificate, each from the first source
    that sets it, in order of precedence (arguments, then DSN, then environment), as
    Go's applyCertFiles does. Once both are set, the remaining sources are neither
    checked nor read.
    """
    ca_certs: str | None = None
    certificate: ClientCertificate | None = None

    for files in sources:
        if files.empty():
            continue

        need_cas, need_certificate = ca_certs is None, certificate is None
        if not need_cas and not need_certificate:
            break

        cas, client = files.load(need_cas, need_certificate)
        ca_certs = ca_certs if cas is None else cas
        certificate = certificate if client is None else client

    return TLSFiles(ca_certs=ca_certs, certificate=certificate)


def load_chain(path: str) -> Chain:
    """
    Loads a certificate chain file in the format of a Honu replica: the leaf
    certificate, any intermediate CA certificates, the root CA certificate, and the
    leaf's private key, in that order. Raises InvalidCertificate, naming the file, if
    it cannot be read or is not in that format.

    Unlike Go's certs.Load, the certificates are not verified (their signatures,
    validity, and usage); a certificate that is not valid fails the TLS handshake.
    """

    def invalid(reason: str) -> InvalidCertificate:
        return InvalidCertificate(f"could not load certificate chain {path}: {reason}")

    text = read_pem(path, invalid)
    certificates: list[str] = []
    key: str | None = None

    for block in PEM_BLOCK.finditer(text):
        if key is not None:
            raise invalid(BLOCK_AFTER_KEY)

        kind = block.group("type")
        if kind == CERTIFICATE_BLOCK:
            certificates.append(block.group(0))
        elif kind in KEY_BLOCKS:
            if not certificates:
                raise invalid(NO_CERTIFICATES)
            key = block.group(0)
        else:
            raise invalid(f"{UNEXPECTED_BLOCK}: {kind!r}")

    if not certificates:
        raise invalid(NO_CERTIFICATES)
    if key is None:
        raise invalid(MISSING_KEY)
    if len(certificates) < 2:
        raise invalid(INCOMPLETE_CHAIN)
    return Chain(path=path, certificates=tuple(certificates), key=key)


def load_key_pair(cert: str, key: str) -> ClientCertificate:
    """
    Checks that a client certificate file has a certificate and its key file has a
    private key, both in PEM format, and returns them. Raises InvalidCertificate,
    naming the files, if they cannot be read or do not.
    """

    def invalid(reason: str) -> InvalidCertificate:
        return InvalidCertificate(
            f"could not load client certificate {cert} and key {key}: {reason}"
        )

    if CERTIFICATE_BLOCK not in pem_types(read_pem(cert, invalid)):
        raise invalid(f"{cert} has no PEM certificate")
    if not KEY_BLOCKS & pem_types(read_pem(key, invalid)):
        raise invalid(f"{key} has no PEM private key")
    return ClientCertificate(certfile=cert, keyfile=key)


def read_ca_bundle(path: str) -> str:
    """
    Reads a CA bundle, a file of the certificates of the CAs that the client trusts,
    and returns the certificates in PEM format; other PEM blocks are ignored. Raises
    InvalidCertificate if the file cannot be read and NoCACertificates if it has no
    PEM certificates.
    """

    def invalid(reason: str) -> InvalidCertificate:
        return InvalidCertificate(f"could not read CA bundle {path}: {reason}")

    certificates = [
        block.group(0)
        for block in PEM_BLOCK.finditer(read_pem(path, invalid))
        if block.group("type") == CERTIFICATE_BLOCK
    ]
    if not certificates:
        raise NoCACertificates(f"{NoCACertificates.default_message}: {path}")
    return "\n".join(certificates) + "\n"


def read_pem(path: str, invalid: InvalidFactory) -> str:
    """
    Returns the text of a PEM file, raising the exception that invalid returns if the
    file cannot be read or is not ASCII text.
    """
    try:
        with open(path, encoding="ascii") as f:
            return f.read()
    except OSError as err:
        raise invalid(err.strerror or str(err)) from err
    except UnicodeDecodeError as err:
        raise invalid("the file is not in PEM format") from err


def pem_types(text: str) -> set[str]:
    """
    Returns the types of the PEM blocks in a text, such as CERTIFICATE.
    """
    return {block.group("type") for block in PEM_BLOCK.finditer(text)}


def path(value: PathLike | None) -> str:
    """
    Returns a path as a string, or an empty string for None.
    """
    return "" if value is None else os.fspath(value)
