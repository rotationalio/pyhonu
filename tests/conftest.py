"""
Fixtures that the tests share.
"""

import pytest

from mocks import FakeClock

import honu.client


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
