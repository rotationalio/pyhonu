"""
Parse the DSN that describes how to connect to a Honu replica.

The client accepts the same DSNs as the Go client in rotationalio/honu (pkg/client):

    honu[+driver]://[username[:password]@]host[:port][/db][?option=value&...]

The provider is case-insensitive, and honudb is an alias of honu. A DSN with a driver
is rejected, so that drivers can be added later without changing what an existing DSN
means. The port defaults to 3264, the default port of the Honu server.

The path names the database, which must be a valid name (see honu.names), as in
honu://localhost/reef. The DSN keeps the database as it is written; names are
case-insensitive. The username and password are the client's credentials, which it
exchanges for tokens (see honu.client.Client); both must be given, or neither.
Percent-encode reserved characters in them, such as @ as %40, : as %3A, and / as %2F.

The tlsmode option configures TLS (see TLSMode) and defaults to prefer. The timeout
option, a duration such as 30s, limits the time of each request; by default there is
no timeout. The tlschain, tlscert, tlskey, and tlscacert options locate the
certificates of the client (see honu.certs). Option names are case-insensitive.
"""

import re
import json
import ipaddress

from enum import StrEnum
from types import MappingProxyType
from fractions import Fraction
from dataclasses import field, dataclass
from urllib.parse import quote, unquote, urlsplit, parse_qsl, urlencode
from collections.abc import Mapping

from .certs import CertFiles
from .names import validate_name
from .exceptions import (
    InvalidDSN,
    InvalidName,
    TLSDisabled,
    UnknownDriver,
    InvalidTimeout,
    InvalidTLSMode,
)

__all__ = ["DEFAULT_PORT", "DSN", "TLSMode", "parse_dsn"]

# The default port of the Honu server.
DEFAULT_PORT = 3264

# The providers of a DSN for a Honu replica (honudb is an alias of honu).
PROVIDERS = frozenset(("honu", "honudb"))

# The names of the DSN options.
OPTION_TLS_MODE = "tlsmode"
OPTION_TIMEOUT = "timeout"

# The characters allowed in a hostname or IPv4 address, as in Go's url.Parse: the
# unreserved and sub-delimiter characters of RFC 3986, and percent escapes.
HOST_PATTERN = re.compile(r"[A-Za-z0-9\-._~!$&'()*+,;=%]+")

# The units of a duration, in seconds, as in Go's time.ParseDuration. The micro sign
# (U+00B5) and the Greek letter mu (U+03BC) are both accepted for microseconds.
DURATION_UNITS: Mapping[str, Fraction] = MappingProxyType(
    {
        "ns": Fraction(1, 1_000_000_000),
        "us": Fraction(1, 1_000_000),
        "\u00b5s": Fraction(1, 1_000_000),
        "\u03bcs": Fraction(1, 1_000_000),
        "ms": Fraction(1, 1_000),
        "s": Fraction(1),
        "m": Fraction(60),
        "h": Fraction(3600),
    }
)

# One part of a duration: a number with an optional fraction, and its unit.
DURATION_PART = re.compile(r"([0-9]*)(?:\.([0-9]*))?([^0-9.]*)")

# The longest duration Go can represent: 2^63-1 nanoseconds, about 292 years.
MAX_DURATION_NS = 2**63 - 1


class TLSMode(StrEnum):
    """
    How the client uses TLS to connect to the server, set by the tlsmode option.
    """

    # Connect in cleartext, without TLS.
    DISABLE = "disable"

    # Connect with TLS if the server supports it, and in cleartext if it does not. As
    # with REQUIRE, the certificate of the server is not verified.
    PREFER = "prefer"

    # Connect with TLS and fail if the server does not support it. The connection is
    # encrypted but the certificate of the server is not verified, so it does not
    # protect against an attacker that impersonates the server.
    REQUIRE = "require"

    # Connect with TLS and verify that the certificate of the server is issued by a
    # trusted certificate authority for its hostname.
    VERIFY = "verify"

    # Connect as VERIFY does and present a client certificate, for a server that
    # verifies its clients (mutual TLS).
    MUTUAL = "mutual"

    @classmethod
    def parse(cls, value: str) -> "TLSMode":
        """
        Parses the value of the tlsmode option, ignoring case and surrounding spaces.
        """
        try:
            return cls(value.strip().lower())
        except ValueError:
            raise InvalidTLSMode(
                f"{InvalidTLSMode.default_message}: {quoted(value)}"
            ) from None


DEFAULT_TLS_MODE = TLSMode.PREFER


@dataclass(frozen=True)
class DSN:
    """
    A parsed DSN for a Honu replica. Create one with parse_dsn.

    The password is left out of the repr, and str() returns the DSN with the password
    redacted, so that logging a DSN does not reveal it.
    """

    host: str
    port: int = DEFAULT_PORT
    username: str | None = None
    password: str | None = field(default=None, repr=False)
    database: str = ""
    tls_mode: TLSMode = DEFAULT_TLS_MODE
    timeout: float | None = None
    options: Mapping[str, str] = field(
        default_factory=lambda: MappingProxyType({}), hash=False
    )

    def option(self, key: str) -> str | None:
        """
        Returns the value of an option, matching its name without regard to case, or
        None if the DSN does not have it.
        """
        return find_option(self.options, key)

    @property
    def endpoint(self) -> str:
        """
        The URL of the replica's API: http for tlsmode=disable, and https otherwise.
        """
        scheme = "http" if self.tls_mode is TLSMode.DISABLE else "https"
        return f"{scheme}://{self.hostport}"

    @property
    def hostport(self) -> str:
        """
        The host and port, with an IPv6 address in brackets.
        """
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"{host}:{self.port}"

    def redacted(self) -> str:
        """
        Returns the DSN with its password replaced by xxxxx.
        """
        userinfo = ""
        if self.username is not None or self.password is not None:
            userinfo = quote(self.username or "", safe="")
            if self.password is not None:
                userinfo += ":xxxxx"
            userinfo += "@"

        dsn = f"honu://{userinfo}{self.hostport}"
        if self.database:
            dsn += "/" + quote(self.database)
        if self.options:
            dsn += "?" + urlencode(sorted(self.options.items()))
        return dsn

    def __str__(self) -> str:
        return self.redacted()


def parse_dsn(dsn: str) -> DSN:
    """
    Parses a DSN for a Honu replica.

    Raises InvalidDSN if the DSN cannot be parsed, is not for a Honu replica, or its
    path is not a valid database name, UnknownDriver if it names a driver,
    InvalidTLSMode if its tlsmode is not one of the TLS modes, CertificateKeyPair or
    CertificateConflict if its certificate options break the rules in honu.certs,
    TLSDisabled if it has certificate options and tlsmode=disable, and InvalidTimeout
    if its timeout is not a duration that is not negative. The messages never include
    the password of the DSN.
    """
    # urlsplit strips surrounding spaces and removes tabs and newlines, which Go's
    # url.Parse rejects, so reject them before splitting.
    if dsn != dsn.strip() or any(ord(c) < 0x20 or c == "\x7f" for c in dsn):
        raise InvalidDSN()

    try:
        parts = urlsplit(dsn)
    except ValueError:
        raise InvalidDSN() from None

    provider, driver = parse_scheme(parts.scheme)
    if provider.lower() not in PROVIDERS:
        raise InvalidDSN()

    username, password, host, port = parse_netloc(parts.netloc)
    if not host:
        raise InvalidDSN()

    if driver is not None:
        raise UnknownDriver(f"{UnknownDriver.default_message}: {quoted(driver)}")

    database = parse_database(parts.path)

    options = parse_options(parts.query)
    tls_mode = DEFAULT_TLS_MODE
    if (value := find_option(options, OPTION_TLS_MODE)) is not None:
        tls_mode = TLSMode.parse(value)

    # The certificate options follow the rules of the Go client (see honu.certs), and
    # cannot be used without TLS.
    files = CertFiles.from_options(options)
    files.check()
    if tls_mode is TLSMode.DISABLE and not files.empty():
        raise TLSDisabled()

    timeout = None
    if (value := find_option(options, OPTION_TIMEOUT)) is not None:
        timeout = parse_timeout(value)

    return DSN(
        host=host,
        port=port or DEFAULT_PORT,
        username=username,
        password=password,
        database=database,
        tls_mode=tls_mode,
        timeout=timeout,
        options=MappingProxyType(options),
    )


def parse_scheme(scheme: str) -> tuple[str, str | None]:
    """
    Splits the scheme of a DSN into its provider and its driver, if it has one.
    """
    if not scheme:
        raise InvalidDSN()

    # As in Go, an empty driver (honu+://) is the same as no driver.
    provider, _, driver = scheme.partition("+")
    if not provider or "+" in driver:
        raise InvalidDSN()
    return provider, driver or None


def parse_netloc(netloc: str) -> tuple[str | None, str | None, str, int]:
    """
    Splits the network location of a DSN into its username, password, host, and port
    (zero if it has none), checking the host and port as Go's url.Parse does.
    """
    userinfo, at, hostport = netloc.rpartition("@")

    username = password = None
    if at:
        user, colon, secret = userinfo.partition(":")
        username = unquote(user)
        password = unquote(secret) if colon else None

    if hostport.startswith("["):
        # An IPv6 address, such as [::1]:3264. urlsplit already rejects a missing
        # bracket and text after the bracket; the checks are kept in case it changes.
        end = hostport.find("]")
        if end < 0:  # pragma: no cover
            raise InvalidDSN()
        host, rest = hostport[1:end], hostport[end + 1 :]
        if rest and not rest.startswith(":"):  # pragma: no cover
            raise InvalidDSN()
        port = rest[1:]
        try:
            ipaddress.IPv6Address(unquote(host))
        except ValueError:
            raise InvalidDSN() from None
    else:
        host, _, port = hostport.partition(":")
        if host and not HOST_PATTERN.fullmatch(host):
            raise InvalidDSN()

    return username, password, unquote(host), parse_port(port)


def parse_database(path: str) -> str:
    """
    Returns the database named by the path of a DSN, or an empty string if the path is
    empty or just a slash. Raises InvalidDSN if it is not a valid database name, such
    as a name with a space or a path with more than one part.
    """
    database = unquote(path.removeprefix("/"))
    check_database(database)
    return database


def check_database(database: str) -> None:
    """
    Raises InvalidDSN, caused by the InvalidName error, if the database of a DSN is not
    empty and is not a valid database name.
    """
    if not database:
        return
    try:
        validate_name(database)
    except InvalidName as err:
        raise InvalidDSN(
            f"{InvalidDSN.default_message}: database {quoted(database)}: {err}"
        ) from err


def parse_port(port: str) -> int:
    """
    Parses the port of a DSN, which must be a number that fits in 16 bits, or empty.
    """
    if not port:
        return 0
    if not port.isascii() or not port.isdigit() or int(port) > 65535:
        raise InvalidDSN(f"{InvalidDSN.default_message}: invalid port number")
    return int(port)


def parse_options(query: str) -> dict[str, str]:
    """
    Parses the options in the query of a DSN. If an option is given more than once,
    the first value is kept, as in Go's url.Values.Get.
    """
    options: dict[str, str] = {}
    for key, value in parse_qsl(query, keep_blank_values=True):
        options.setdefault(key, value)
    return options


def find_option(options: Mapping[str, str], key: str) -> str | None:
    """
    Returns the value of an option, matching its name exactly or, failing that,
    without regard to case.
    """
    if key in options:
        return options[key]

    folded = key.casefold()
    for name, value in options.items():
        if name.casefold() == folded:
            return value
    return None


def parse_timeout(value: str) -> float | None:
    """
    Parses the value of the timeout option, a duration such as 30s or 1m30s, and
    returns it in seconds. A zero duration means no timeout and returns None.
    """
    seconds = parse_duration(value)
    if seconds is None or seconds < 0:
        raise InvalidTimeout(f"{InvalidTimeout.default_message}: {quoted(value)}")
    return seconds or None


def parse_duration(value: str) -> float | None:
    """
    Parses a duration as Go's time.ParseDuration does and returns it in seconds, or
    None if it is not a duration.

    A duration is an optional sign and one or more numbers, each with an optional
    fraction and a unit: ns, us (or \u00b5s), ms, s, m, or h, such as 300ms, 1.5h, or
    -2h45m. The only duration without a unit is 0.
    """
    sign, rest = 1, value
    if rest[:1] in ("+", "-"):
        sign, rest = (-1 if rest[0] == "-" else 1), rest[1:]

    if rest == "0":
        return 0.0
    if not rest:
        return None

    total = Fraction(0)
    pos = 0
    while pos < len(rest):
        part = DURATION_PART.match(rest, pos)
        assert part is not None  # every group is optional, so the pattern matches
        whole, fraction, unit = part.groups()
        if not whole and not fraction:
            return None
        if unit not in DURATION_UNITS:
            return None

        number = Fraction(int(whole or "0"))
        if fraction:
            number += Fraction(int(fraction), 10 ** len(fraction))
        total += number * DURATION_UNITS[unit]
        pos = part.end()

    # Go truncates to whole nanoseconds and rejects what does not fit in 63 bits.
    nanoseconds = int(total * 1_000_000_000)
    if nanoseconds > MAX_DURATION_NS:
        return None
    return sign * nanoseconds / 1_000_000_000


def quoted(value: str) -> str:
    """
    Returns a value in double quotes with special characters escaped, as Go's %q
    formats it in an error message.
    """
    return json.dumps(value, ensure_ascii=False)
