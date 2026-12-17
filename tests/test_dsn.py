"""
Test parsing DSNs, with cases ported from the Go client's tests in rotationalio/honu
(pkg/client/dsn_test.go and transport_test.go), so that both clients accept and
reject the same DSNs.
"""

from dataclasses import FrozenInstanceError

import pytest

import honu

from honu.dsn import DSN, DEFAULT_PORT, TLSMode, parse_dsn, parse_duration
from honu.exceptions import (
    InvalidDSN,
    InvalidName,
    UnknownDriver,
    InvalidTimeout,
    InvalidTLSMode,
)


@pytest.mark.parametrize(
    "uri,endpoint,mode",
    [
        ("honu://localhost", "https://localhost:3264", TLSMode.PREFER),
        ("honu://localhost:3264", "https://localhost:3264", TLSMode.PREFER),
        ("honu://localhost:3264/", "https://localhost:3264", TLSMode.PREFER),
        (
            "honu://db.example.com:443/ducks?tlsmode=verify",
            "https://db.example.com:443",
            TLSMode.VERIFY,
        ),
        ("honu://localhost?tlsmode=disable", "http://localhost:3264", TLSMode.DISABLE),
        ("honu://localhost?TLSMODE=Require", "https://localhost:3264", TLSMode.REQUIRE),
        (
            "honu://admin:secret@10.0.0.1:3264?tlsmode=prefer",
            "https://10.0.0.1:3264",
            TLSMode.PREFER,
        ),
        ("honu://[::1]:3264?tlsmode=disable", "http://[::1]:3264", TLSMode.DISABLE),
        (
            "honu://localhost:3264?tlsmode=verify",
            "https://localhost:3264",
            TLSMode.VERIFY,
        ),
        (
            "honu://localhost?tlsmode=disable&timeout=30s",
            "http://localhost:3264",
            TLSMode.DISABLE,
        ),
        ("honudb://localhost:3264", "https://localhost:3264", TLSMode.PREFER),
        ("HONU://localhost?tlsmode=disable", "http://localhost:3264", TLSMode.DISABLE),
        (
            "HonuDB://localhost:443?tlsmode=verify",
            "https://localhost:443",
            TLSMode.VERIFY,
        ),
        # Cases not in the Go tests
        ("honu://localhost:0", "https://localhost:3264", TLSMode.PREFER),
        ("honu://localhost:", "https://localhost:3264", TLSMode.PREFER),
        ("honu+://localhost", "https://localhost:3264", TLSMode.PREFER),
        ("honu://[::1]", "https://[::1]:3264", TLSMode.PREFER),
        (
            "honu://localhost?tlsmode=%20mutual%20",
            "https://localhost:3264",
            TLSMode.MUTUAL,
        ),
    ],
    ids=lambda value: value if isinstance(value, str) and "://" in value else None,
)
def test_parse_dsn(uri: str, endpoint: str, mode: TLSMode):
    """
    A DSN is parsed into the endpoint and TLS mode of the client, with the default
    port and TLS mode when the DSN does not set them.
    """
    dsn = parse_dsn(uri)
    assert dsn.endpoint == endpoint
    assert dsn.tls_mode is mode


@pytest.mark.parametrize(
    "value,mode",
    [
        pytest.param("disable", TLSMode.DISABLE, id="disable"),
        pytest.param("prefer", TLSMode.PREFER, id="prefer"),
        pytest.param("require", TLSMode.REQUIRE, id="require"),
        pytest.param("verify", TLSMode.VERIFY, id="verify"),
        pytest.param("mutual", TLSMode.MUTUAL, id="mutual"),
        pytest.param("VERIFY", TLSMode.VERIFY, id="upper-case"),
        pytest.param(" mutual ", TLSMode.MUTUAL, id="spaces"),
    ],
)
def test_parse_tls_mode(value: str, mode: TLSMode):
    assert TLSMode.parse(value) is mode


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("", id="empty"),
        pytest.param("allow", id="allow"),
        pytest.param("verify-full", id="verify-full"),
        pytest.param("true", id="true"),
    ],
)
def test_parse_tls_mode_invalid(value: str):
    with pytest.raises(InvalidTLSMode) as excinfo:
        TLSMode.parse(value)
    assert str(excinfo.value) == (
        f'tlsmode must be one of disable, prefer, require, verify, or mutual: "{value}"'
    )


@pytest.mark.parametrize(
    "uri,exception",
    [
        pytest.param("http://localhost:3264", InvalidDSN, id="http-scheme"),
        pytest.param(
            "postgres://localhost:5432/ducks", InvalidDSN, id="other-provider"
        ),
        pytest.param("localhost:3264", InvalidDSN, id="no-scheme"),
        pytest.param("", InvalidDSN, id="empty"),
        pytest.param("honu://:3264", InvalidDSN, id="no-host"),
        pytest.param("honu://", InvalidDSN, id="no-host-or-path"),
        pytest.param("honu:///ducks", InvalidDSN, id="path-without-host"),
        pytest.param("honu://local host:3264", InvalidDSN, id="malformed"),
        pytest.param(
            "honu://admin:secret@local host:3264",
            InvalidDSN,
            id="malformed-with-password",
        ),
        pytest.param("honu://localhost:99999", InvalidDSN, id="invalid-port"),
        pytest.param(
            "honu://admin:secret@localhost:99999",
            InvalidDSN,
            id="invalid-port-with-password",
        ),
        pytest.param("honu+grpc://localhost:3264", UnknownDriver, id="driver"),
        pytest.param(
            "honu://localhost:3264?tlsmode=always", InvalidTLSMode, id="invalid-tlsmode"
        ),
        # Cases not in the Go tests
        pytest.param("honu+grpc+x://localhost", InvalidDSN, id="two-drivers"),
        pytest.param("+grpc://localhost", InvalidDSN, id="driver-without-provider"),
        pytest.param("honu://localhost:port", InvalidDSN, id="port-not-a-number"),
        pytest.param("honu://localhost:-1", InvalidDSN, id="negative-port"),
        pytest.param("honu://localhost:٣٢٦٤", InvalidDSN, id="non-ascii-port"),
        pytest.param("honu://::1:3264", InvalidDSN, id="ipv6-without-brackets"),
        pytest.param("honu://[::1", InvalidDSN, id="unclosed-bracket"),
        pytest.param("honu://[::1]x", InvalidDSN, id="text-after-bracket"),
        pytest.param("honu://[localhost]:3264", InvalidDSN, id="brackets-not-ipv6"),
        pytest.param("honu://[v1.abc]:3264", InvalidDSN, id="ipv-future"),
        pytest.param("honu://local\thost", InvalidDSN, id="tab"),
        pytest.param("honu://localhost\n", InvalidDSN, id="newline"),
        pytest.param(" honu://localhost", InvalidDSN, id="leading-space"),
        pytest.param("honu://localhost ", InvalidDSN, id="trailing-space"),
        pytest.param(
            "honu+grpc://admin:secret@local host", InvalidDSN, id="driver-bad-host"
        ),
    ],
)
def test_parse_dsn_invalid(uri: str, exception: type[Exception]):
    """
    A DSN that is not for a Honu replica, cannot be parsed, names a driver, or has an
    invalid tlsmode is rejected, and the error never includes the password.
    """
    with pytest.raises(exception) as excinfo:
        parse_dsn(uri)
    assert "secret" not in str(excinfo.value)
    assert "secret" not in repr(excinfo.value)


def test_unknown_driver_message():
    with pytest.raises(UnknownDriver) as excinfo:
        parse_dsn("honu+grpc://localhost:3264")
    assert str(excinfo.value) == (
        'the dsn specifies a driver that the client does not support: "grpc"'
    )


def test_invalid_port_message():
    with pytest.raises(InvalidDSN) as excinfo:
        parse_dsn("honu://admin:secret@localhost:99999")
    assert str(excinfo.value).endswith(": invalid port number")


@pytest.mark.parametrize(
    "uri,username,password,host,port,database",
    [
        pytest.param("honu://localhost", None, None, "localhost", 3264, "", id="host"),
        pytest.param(
            "honu://admin@localhost", "admin", None, "localhost", 3264, "", id="user"
        ),
        pytest.param(
            "honu://admin:secret@localhost:443/ducks",
            "admin",
            "secret",
            "localhost",
            443,
            "ducks",
            id="everything",
        ),
        pytest.param(
            "honu://admin:@localhost",
            "admin",
            "",
            "localhost",
            3264,
            "",
            id="empty-pass",
        ),
        pytest.param(
            "honu://ad%40min:p%3Ass%2Fw%40rd@localhost",
            "ad@min",
            "p:ss/w@rd",
            "localhost",
            3264,
            "",
            id="escaped-userinfo",
        ),
        pytest.param(
            "honu://a:b:c@localhost",
            "a",
            "b:c",
            "localhost",
            3264,
            "",
            id="colon-in-pass",
        ),
        pytest.param(
            "honu://localhost/caf%C3%A9",
            None,
            None,
            "localhost",
            3264,
            "café",
            id="escaped-database",
        ),
        pytest.param(
            "honu://DB.Example.COM",
            None,
            None,
            "DB.Example.COM",
            3264,
            "",
            id="host-case-kept",
        ),
        pytest.param(
            "honu://[fe80::1%25en0]:3264",
            None,
            None,
            "fe80::1%en0",
            3264,
            "",
            id="ipv6-zone",
        ),
    ],
)
def test_parse_dsn_parts(
    uri: str,
    username: str | None,
    password: str | None,
    host: str,
    port: int,
    database: str,
):
    """
    The username, password, and database are parsed and kept, and percent escapes are
    decoded.
    """
    dsn = parse_dsn(uri)
    assert dsn.username == username
    assert dsn.password == password
    assert dsn.host == host
    assert dsn.port == port
    assert dsn.database == database


@pytest.mark.parametrize(
    "uri,database",
    [
        pytest.param("honu://localhost", "", id="none"),
        pytest.param("honu://localhost/", "", id="slash"),
        pytest.param("honu://localhost/reef", "reef", id="reef"),
        pytest.param(
            "honu://localhost:3264/REEF?tlsmode=disable", "REEF", id="case-kept"
        ),
        pytest.param("honu://localhost/Cafe%CC%81", "Cafe\u0301", id="escaped"),
    ],
)
def test_dsn_database(uri: str, database: str):
    """
    The path of the DSN names its database, which is kept as it is written. The
    cases are those of the Go client's TestDSNDatabase, where the client keeps the
    canonical form instead (see honu.names).
    """
    assert parse_dsn(uri).database == database


@pytest.mark.parametrize(
    "uri",
    [
        pytest.param("honu://localhost/two%20words", id="space"),
        pytest.param("honu://localhost/reef/ducks", id="nested"),
        pytest.param("honu://localhost/-reef", id="dash-start"),
        pytest.param("honu://localhost/1reef", id="digit-start"),
        pytest.param("honu://localhost/%F0%9F%A6%86", id="emoji"),
        pytest.param("honu://localhost//reef", id="double-slash"),
    ],
)
def test_dsn_database_invalid(uri: str):
    """
    A path that is not a valid database name is an invalid DSN, caused by the
    InvalidName error.
    """
    with pytest.raises(InvalidDSN) as excinfo:
        parse_dsn(uri)
    assert isinstance(excinfo.value.__cause__, InvalidName)


def test_dsn_database_message():
    with pytest.raises(InvalidDSN) as excinfo:
        parse_dsn("honu://admin:secret@localhost/two%20words?tlsmode=disable")
    assert str(excinfo.value) == (
        "the dsn must be formatted as "
        "honu://[username[:password]@]host[:port][/db][?tlsmode=mode]: "
        'database "two words": identifier names cannot contain spaces or '
        "punctuation: invalid character ' ' at position 3"
    )


def test_options():
    """
    Options are kept as given, the first value of a repeated option wins, and
    option() finds an option without regard to case.
    """
    dsn = parse_dsn("honu://localhost?TLSMode=verify&custom=1&custom=2&empty=&a%20b=c")
    assert dict(dsn.options) == {
        "TLSMode": "verify",
        "custom": "1",
        "empty": "",
        "a b": "c",
    }
    assert dsn.option("tlsmode") == "verify"
    assert dsn.option("TLSMODE") == "verify"
    assert dsn.option("custom") == "1"
    assert dsn.option("empty") == ""
    assert dsn.option("missing") is None

    with pytest.raises(TypeError):
        dsn.options["custom"] = "3"  # type: ignore[index]


def test_option_exact_match_first():
    dsn = parse_dsn("honu://localhost?Mode=upper&mode=lower")
    assert dsn.option("mode") == "lower"
    assert dsn.option("Mode") == "upper"
    assert dsn.option("MODE") in ("upper", "lower")


def test_dsn_is_frozen():
    dsn = parse_dsn("honu://localhost")
    with pytest.raises(FrozenInstanceError):
        dsn.host = "example.com"  # type: ignore[misc]


@pytest.mark.parametrize(
    "uri,redacted",
    [
        pytest.param("honu://localhost", "honu://localhost:3264", id="host"),
        pytest.param(
            "HonuDB://localhost:443/ducks?tlsmode=verify",
            "honu://localhost:443/ducks?tlsmode=verify",
            id="provider-normalized",
        ),
        pytest.param(
            "honu://admin:secret@localhost",
            "honu://admin:xxxxx@localhost:3264",
            id="password",
        ),
        pytest.param(
            "honu://admin:@localhost",
            "honu://admin:xxxxx@localhost:3264",
            id="empty-password",
        ),
        pytest.param(
            "honu://admin@localhost", "honu://admin@localhost:3264", id="user"
        ),
        pytest.param(
            "honu://ad%40min:secret@[::1]/caf%C3%A9?b=2&a=1",
            "honu://ad%40min:xxxxx@[::1]:3264/caf%C3%A9?a=1&b=2",
            id="escaped",
        ),
    ],
)
def test_redacted(uri: str, redacted: str):
    """
    The redacted DSN replaces the password with xxxxx, and str() and repr() never
    include the password.
    """
    dsn = parse_dsn(uri)
    assert dsn.redacted() == redacted
    assert str(dsn) == redacted
    assert "secret" not in repr(dsn)

    # The redacted DSN can be parsed again, with the same parts
    again = parse_dsn(redacted)
    assert (again.host, again.port, again.username, again.database) == (
        dsn.host,
        dsn.port,
        dsn.username,
        dsn.database,
    )


def test_dsn_defaults():
    dsn = DSN(host="localhost")
    assert dsn.port == DEFAULT_PORT == 3264
    assert dsn.tls_mode is TLSMode.PREFER
    assert dsn.username is None
    assert dsn.password is None
    assert dsn.database == ""
    assert dsn.timeout is None
    assert dict(dsn.options) == {}
    assert dsn.endpoint == "https://localhost:3264"


@pytest.mark.parametrize(
    "uri,timeout",
    [
        pytest.param("honu://localhost", None, id="Default"),
        pytest.param("honu://localhost?timeout=30s", 30.0, id="DSN"),
        pytest.param("honu://localhost?timeout=1m30s", 90.0, id="DSNCompound"),
        pytest.param("honu://localhost?timeout=0s", None, id="DSNZero"),
        pytest.param("honu://localhost?TIMEOUT=10s", 10.0, id="DSNUpperCase"),
        pytest.param("honu://localhost?timeout=0", None, id="DSNBareZero"),
        pytest.param("honu://localhost?timeout=250ms", 0.25, id="DSNMilliseconds"),
        pytest.param("honu://localhost?timeout=-0s", None, id="DSNNegativeZero"),
        pytest.param(
            "honu://localhost?timeout=5s&timeout=10s", 5.0, id="DSNFirstValueWins"
        ),
    ],
)
def test_timeout(uri: str, timeout: float | None):
    assert parse_dsn(uri).timeout == timeout


@pytest.mark.parametrize(
    "uri,raw",
    [
        pytest.param("honu://localhost?timeout=soon", "soon", id="DSNNotADuration"),
        pytest.param("honu://localhost?timeout=30", "30", id="DSNNoUnit"),
        pytest.param("honu://localhost?timeout=-1s", "-1s", id="DSNNegative"),
        pytest.param("honu://localhost?timeout=", "", id="DSNEmpty"),
        pytest.param("honu://localhost?timeout=%2030s", " 30s", id="DSNSpace"),
    ],
)
def test_timeout_invalid(uri: str, raw: str):
    with pytest.raises(InvalidTimeout) as excinfo:
        parse_dsn(uri)
    assert str(excinfo.value) == f'{InvalidTimeout.default_message}: "{raw}"'


# Cases from the tests of Go's time.ParseDuration.
@pytest.mark.parametrize(
    "value,seconds",
    [
        pytest.param("0", 0.0, id="zero"),
        pytest.param("+0", 0.0, id="plus-zero"),
        pytest.param("-0", 0.0, id="minus-zero"),
        pytest.param("5s", 5.0, id="seconds"),
        pytest.param("+5s", 5.0, id="plus"),
        pytest.param("-5s", -5.0, id="minus"),
        pytest.param("5.6s", 5.6, id="fraction"),
        pytest.param("5.s", 5.0, id="trailing-point"),
        pytest.param(".5s", 0.5, id="leading-point"),
        pytest.param("1.004s", 1.004, id="small-fraction"),
        pytest.param("100.00100s", 100.001, id="padded-fraction"),
        pytest.param("10ns", 10e-9, id="nanoseconds"),
        pytest.param("11us", 11e-6, id="microseconds"),
        pytest.param("12\u00b5s", 12e-6, id="micro-sign"),
        pytest.param("12\u03bcs", 12e-6, id="mu"),
        pytest.param("13ms", 0.013, id="milliseconds"),
        pytest.param("15m", 900.0, id="minutes"),
        pytest.param("16h", 57600.0, id="hours"),
        pytest.param("3h30m", 12600.0, id="compound"),
        pytest.param("10.5s4m", 250.5, id="compound-fraction"),
        pytest.param("-2m3.4s", -123.4, id="compound-minus"),
        pytest.param("1h2m3s4ms5us6ns", 3723.004005006, id="all-units"),
        pytest.param("39h9m14.425s", 140_954.425, id="long"),
        pytest.param("0.100000000000000000000h", 360.0, id="many-digits"),
        pytest.param("1.0000000001ns", 1e-9, id="truncated"),
        pytest.param("9223372036854775807ns", 9_223_372_036.854775807, id="max"),
    ],
)
def test_parse_duration(value: str, seconds: float):
    assert parse_duration(value) == pytest.approx(seconds, rel=1e-15, abs=0)


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("", id="empty"),
        pytest.param("3", id="no-unit"),
        pytest.param("-", id="sign-only"),
        pytest.param("s", id="unit-only"),
        pytest.param(".", id="point-only"),
        pytest.param("-.", id="sign-point"),
        pytest.param(".s", id="point-unit"),
        pytest.param("+.s", id="sign-point-unit"),
        pytest.param("1d", id="unknown-unit"),
        pytest.param("1s2", id="trailing-number"),
        pytest.param("1.2.3s", id="two-points"),
        pytest.param(" 1s", id="space"),
        pytest.param("\u0661s", id="non-ascii-digit"),
        pytest.param("9223372036854775808ns", id="overflow"),
        pytest.param("3000000h", id="overflow-hours"),
    ],
)
def test_parse_duration_invalid(value: str):
    assert parse_duration(value) is None


def test_exports():
    assert honu.DSN is DSN
    assert honu.TLSMode is TLSMode
    assert honu.parse_dsn is parse_dsn
    for name in ("DSN", "TLSMode", "parse_dsn"):
        assert name in honu.__all__
