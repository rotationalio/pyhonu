"""
A Python API client and database driver to interact with Honu replicas. The Honu
database is a scalable geographic distributed data store that uses smart anti-entropy
replication to maintain consistency across multiple replicas. The HonuDB is intended
to store documents and vectors for AI/ML workloads.
"""

from .api import StatusReply
from .dsn import DSN, TLSMode, parse_dsn
from .client import Client, AsyncClient
from .exceptions import (
    Deleted,
    APIError,
    NotFound,
    NotReady,
    HonuError,
    InvalidDSN,
    ErrorDetail,
    TLSDisabled,
    ClientClosed,
    InvalidReply,
    AlreadyExists,
    RequestFailed,
    UnknownDriver,
    InvalidTimeout,
    InvalidTLSMode,
    RequestTimeout,
    VersionMismatch,
    NoCACertificates,
    CertificateKeyPair,
    ConfigurationError,
    InvalidCertificate,
    ServiceUnavailable,
    TLSOptionsConflict,
    CertificateConflict,
    MutualTLSCertificate,
    UnexpectedContentType,
)

# The package version; keep it in step with the version in pyproject.toml.
__version__ = "0.1.0"

__all__ = [
    "__version__",
    "AlreadyExists",
    "APIError",
    "AsyncClient",
    "CertificateConflict",
    "CertificateKeyPair",
    "Client",
    "ClientClosed",
    "ConfigurationError",
    "Deleted",
    "DSN",
    "ErrorDetail",
    "HonuError",
    "InvalidCertificate",
    "InvalidDSN",
    "InvalidReply",
    "InvalidTimeout",
    "InvalidTLSMode",
    "MutualTLSCertificate",
    "NoCACertificates",
    "NotFound",
    "NotReady",
    "RequestFailed",
    "RequestTimeout",
    "ServiceUnavailable",
    "StatusReply",
    "TLSDisabled",
    "TLSMode",
    "TLSOptionsConflict",
    "UnexpectedContentType",
    "UnknownDriver",
    "VersionMismatch",
    "parse_dsn",
]
