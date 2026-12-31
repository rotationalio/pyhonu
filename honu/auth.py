"""
The credentials of a client and the tokens they are exchanged for, without doing any
I/O, so that the blocking and the asyncio clients share them (as in
pkg/client/auth.go of rotationalio/honu).

A replica issues a token to a user for one audience: the replica itself, which is
named "honu", or one database, named by its canonical name. The audience of a request
is decided by its path (see audience).
"""

from dataclasses import field, dataclass

from .dsn import DSN
from .lani import Timestamp
from .names import canonical_name
from .exceptions import IncompleteCredentials

__all__ = [
    "REFRESH_WINDOW",
    "SYSTEM_DATABASE",
    "Credentials",
    "Token",
    "audience",
    "resolve_credentials",
]

# The audience of the replica's own resources: the name of its system database.
SYSTEM_DATABASE = "honu"

# A token that expires within this many seconds is replaced before a request sends it,
# so that it does not expire while the request is being sent.
REFRESH_WINDOW = 60

NANOSECONDS = 1_000_000_000


@dataclass(frozen=True)
class Credentials:
    """
    The username and password of a user of a replica. The password is left out of
    the repr.
    """

    username: str
    password: str = field(repr=False)


@dataclass(frozen=True)
class Token:
    """
    The bearer token of one audience, and when the replica stops accepting it (None
    if the replica did not say). The value is left out of the repr.
    """

    value: str = field(repr=False)
    expires: Timestamp | None = None

    def fresh(self, now: Timestamp | None = None) -> bool:
        """
        True if the token expires more than REFRESH_WINDOW seconds after now, which
        is the current time unless it is given. A token without a value or an expiry
        is never fresh.
        """
        if not self.value or self.expires is None:
            return False
        now = now or Timestamp.now()
        window = REFRESH_WINDOW * NANOSECONDS
        return now.nanoseconds + window < self.expires.nanoseconds


def resolve_credentials(
    dsn: DSN, username: str | None = None, password: str | None = None
) -> Credentials | None:
    """
    Returns the credentials of a client: the username and password arguments, each of
    which overrides the DSN's if it is not None, or None if there is neither a
    username nor a password. An empty string is the same as none.

    Raises IncompleteCredentials if there is a username without a password, or a
    password without a username.
    """
    username = dsn.username if username is None else username
    password = dsn.password if password is None else password

    if username and password:
        return Credentials(username, password)
    if username or password:
        raise IncompleteCredentials()
    return None


def audience(path: str) -> str | None:
    """
    Returns the audience that a request to the path needs a token for, or None if it
    needs none. The path is not percent-encoded.

    The replica's own resources, such as the databases at /v1/db, use the audience of
    the replica (SYSTEM_DATABASE). The resources of a database, such as its
    collections at /v1/db/{db}/clct, use the audience of that database. The status,
    the authenticate routes, and paths outside of /v1 need no token.
    """
    if not path.startswith("/v1/") or path == "/v1/status":
        return None

    match path.removeprefix("/").split("/"):
        case [_, "authenticate"] | [_, "db", _, "authenticate"]:
            return None
        case [_, "db", name, _, *_]:
            return canonical_name(name)
        case _:
            return SYSTEM_DATABASE
