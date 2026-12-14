"""
Fixtures that the tests share.
"""

import pytest

from mocks import FakeClock

import honu.certs
import honu.client


@pytest.fixture(autouse=True)
def tls_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Clears the environment variables that locate the client's certificates, so that
    the developer's environment does not change the tests.
    """
    for name in (
        honu.certs.ENV_TLS_CA_CERT,
        honu.certs.ENV_TLS_CERT,
        honu.certs.ENV_TLS_KEY,
        honu.certs.ENV_TLS_CHAIN,
    ):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    """
    Replaces the clock and the sleeps of wait_for_ready with a fake clock.
    """
    clock = FakeClock()
    monkeypatch.setattr(honu.client, "monotonic", clock.monotonic)
    monkeypatch.setattr(honu.client, "sleep", clock.sleep)
    monkeypatch.setattr(honu.client, "async_sleep", clock.async_sleep)
    return clock


@pytest.fixture
def anyio_backend() -> str:
    """
    Runs the async tests (marked with pytest.mark.anyio) with asyncio only.
    """
    return "asyncio"
