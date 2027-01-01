"""
Run the scripts in examples/ against the test replicas, as a user would: each in its
own process, configured with HONU_DSN.
"""

import os
import sys
import subprocess

import pytest

from integration.conftest import (
    HOST,
    ROOT,
    PASSWORD,
    USERNAME,
    CLEARTEXT,
    Replica,
)

pytestmark = pytest.mark.integration

# A database of their own, since other tests drop every collection of theirs.
DATABASE = "pyhonu-examples"


def example_dsn(replica: Replica) -> str:
    """
    Returns the DSN of the replica with the credentials of its admin user.
    """
    return (
        f"honu://{USERNAME}:{PASSWORD}@{HOST}:{replica.port}/{DATABASE}"
        f"?tlsmode={replica.tlsmode}&timeout=10s"
    )


def run_example(name: str, dsn: str) -> str:
    """
    Runs the example and returns what it prints, failing if it exits with an error.
    """
    result = subprocess.run(
        [sys.executable, str(ROOT / "examples" / name)],
        env={**os.environ, "HONU_DSN": dsn},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


@pytest.mark.parametrize(
    "name, expected",
    [
        pytest.param(
            "blocking/quickstart.py",
            ["updated to version 1.2", "listed {'name': 'Teal'}", "objects: 1"],
            id="blocking-quickstart",
        ),
        pytest.param(
            "async/quickstart.py",
            ["created 3 objects", "listed {'name': 'Wigeon'}", "objects: 3"],
            id="async-quickstart",
        ),
        pytest.param(
            "blocking/streams.py",
            ["listed 50 objects", "first object: duck 0\n", "duck 0, banded"],
            id="blocking-streams",
        ),
        pytest.param(
            "async/streams.py",
            ["listed 50 objects", "first object: duck 0\n", "duck 0, banded"],
            id="async-streams",
        ),
    ],
)
def test_example(name: str, expected: list[str], replicas_ready: None) -> None:
    # The second run checks that an example can be run again
    for _ in range(2):
        output = run_example(name, example_dsn(CLEARTEXT))
        for text in expected:
            assert text in output
