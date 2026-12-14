"""
Fixtures that the tests share, and the switch for the integration tests.
"""

import pytest

from mocks import INTEGRATION_ENV, FakeClock, integration_enabled

import honu.certs
import honu.client

SKIP_INTEGRATION = pytest.mark.skip(
    reason=f"integration tests need the test replicas and {INTEGRATION_ENV}=1"
)


def pytest_collection_modifyitems(
    config: pytest.Config, items: list[pytest.Item]
) -> None:
    """
    Skips the tests marked integration unless HONU_INTEGRATION=1.
    """
    if integration_enabled():
        return
    for item in items:
        if item.get_closest_marker("integration") is not None:
            item.add_marker(SKIP_INTEGRATION)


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
