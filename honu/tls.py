"""
Configure TLS for the client, as the Go client does (see pkg/client/transport.go in
rotationalio/honu and https://honudb.dev/user-guide/connecting/).

Every TLS mode except disable uses TLS 1.3 or later:

- prefer and require encrypt the connection without verifying the replica's
  certificate. prefer falls back to cleartext if the replica does not have TLS (see
  honu.transport).
- verify and mutual verify the replica's certificate and hostname, against the CAs of
  the certificate files if they have any, or else the system's trust store.
- mutual also requires a client certificate, which the other modes present if one is
  set.

The certificate files are found as honu.certs describes. An ssl.SSLContext can be
given instead, and is used as it is.
"""

import ssl

import truststore

from .dsn import DSN, TLSMode
from .certs import TLSFiles, CertFiles, resolve
from .exceptions import (
    TLSDisabled,
    InvalidCertificate,
    TLSOptionsConflict,
    MutualTLSCertificate,
)

__all__ = ["configure_tls", "create_ssl_context"]

CONTEXT_CONFLICT = (
    "ssl_context cannot be combined with the tls_chain, tls_cert, tls_key, and "
    "tls_ca_cert arguments or the dsn's certificate options"
)


def configure_tls(
    dsn: DSN, arguments: CertFiles, context: ssl.SSLContext | None = None
) -> ssl.SSLContext | None:
    """
    Returns the SSL context of a client, or None for tlsmode=disable, from the client's
    DSN, the certificate files given as its arguments, and the ssl.SSLContext given as
    its argument (if any).

    The context argument is returned as it is, and cannot be combined with certificate
    files in the arguments or the DSN (TLSOptionsConflict). Otherwise the certificate
    files are found in the arguments, the DSN, and the environment (see honu.certs),
    and create_ssl_context makes the context.

    With tlsmode=disable, the environment is ignored, and certificate files in the
    arguments or the DSN, or a context, raise TLSDisabled.
    """
    options = CertFiles.from_dsn(dsn)
    if context is not None:
        if not (arguments.empty() and options.empty()):
            raise TLSOptionsConflict(CONTEXT_CONFLICT)
        if dsn.tls_mode is TLSMode.DISABLE:
            raise TLSDisabled()
        return context

    arguments.check()
    if dsn.tls_mode is TLSMode.DISABLE:
        if not (arguments.empty() and options.empty()):
            raise TLSDisabled()
        return None

    files = resolve([arguments, options, CertFiles.from_env()])
    return create_ssl_context(dsn.tls_mode, files)


def create_ssl_context(mode: TLSMode, files: TLSFiles) -> ssl.SSLContext:
    """
    Returns an SSL context for a TLS mode (any but disable) and the certificate files
    found for it (see the module's description).

    Raises MutualTLSCertificate for tlsmode=mutual without a client certificate,
    InvalidCertificate if OpenSSL cannot load the files, such as a key that does not
    match its certificate, and TLSDisabled for tlsmode=disable.
    """
    if mode is TLSMode.DISABLE:
        raise TLSDisabled("tlsmode=disable does not use TLS")
    if mode is TLSMode.MUTUAL and files.certificate is None:
        raise MutualTLSCertificate()

    verify = mode in (TLSMode.VERIFY, TLSMode.MUTUAL)
    if verify and files.ca_certs is None:
        # Verify with the system's trust store, as Go's crypto/tls does.
        context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    else:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)

    context.minimum_version = ssl.TLSVersion.TLSv1_3
    if not verify:
        # check_hostname must be turned off before verify_mode.
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE

    if files.ca_certs is not None:
        try:
            context.load_verify_locations(cadata=files.ca_certs)
        except ssl.SSLError as err:
            raise InvalidCertificate(
                f"could not load the CA certificates: {err}"
            ) from err

    if files.certificate is not None:
        certfile, keyfile = files.certificate.certfile, files.certificate.keyfile
        try:
            context.load_cert_chain(certfile, keyfile)
        except (ssl.SSLError, OSError) as err:
            names = certfile if keyfile is None else f"{certfile} and key {keyfile}"
            raise InvalidCertificate(
                f"could not load client certificate {names}: {err}"
            ) from err

    return context
