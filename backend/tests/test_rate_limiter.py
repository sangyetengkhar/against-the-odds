"""Unit tests for the provider request throttle (fake clock, no network).

The first four port server/tests/rateLimiter.test.js; the rest check thread safety, which
JavaScript never needed.
"""

import sys
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator

import pytest

from app.football.rate_limiter import RateLimiter, wall_clock_ms


class FakeClock:
    def __init__(self, start: float = 0) -> None:
        self.time = start

    def now(self) -> float:
        return self.time

    def advance(self, ms: float) -> None:
        self.time += ms


# ---- Ported from JavaScript (4 tests) ----


def test_allows_the_per_minute_limit_then_refuses_until_the_window_slides() -> None:
    clock = FakeClock()
    limiter = RateLimiter(10, now=clock.now)
    for _ in range(10):
        assert limiter.try_acquire() is True
    assert limiter.try_acquire() is False
    assert limiter.retry_after_seconds() == 60
    clock.advance(60_000)
    assert limiter.try_acquire() is True


def test_a_reserve_keeps_slots_free_for_the_season_sync() -> None:
    limiter = RateLimiter(10, now=FakeClock().now)
    for _ in range(8):
        assert limiter.try_acquire(reserve=2) is True
    assert limiter.try_acquire(reserve=2) is False  # head-to-head refused
    assert limiter.try_acquire() is True  # sync still allowed
    assert limiter.try_acquire() is True
    assert limiter.try_acquire() is False


def test_obeys_the_providers_own_requests_left_and_reset_headers() -> None:
    clock = FakeClock()
    limiter = RateLimiter(10, now=clock.now)
    assert limiter.try_acquire() is True
    limiter.update_from_provider(remaining=0, reset_seconds=30)
    assert limiter.try_acquire() is False
    assert limiter.snapshot()["blockedForSeconds"] == 30
    clock.advance(30_000)
    assert limiter.try_acquire() is False  # our own request is still inside the window
    clock.advance(30_000)
    assert limiter.try_acquire() is True  # one probe per window once the block has passed


def test_block_for_stops_all_requests_after_a_provider_429() -> None:
    clock = FakeClock()
    limiter = RateLimiter(10, now=clock.now)
    limiter.block_for(45)
    assert limiter.try_acquire() is False
    assert limiter.retry_after_seconds() == 45
    clock.advance(45_000)
    assert limiter.try_acquire() is True


# ---- Python-specific ----


@pytest.fixture
def frequent_thread_switches() -> Iterator[None]:
    """Makes the interpreter switch threads very often, so races would show up."""
    previous = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)
    try:
        yield
    finally:
        sys.setswitchinterval(previous)


def run_together(threads: int, work: Callable[[], None]) -> None:
    start = threading.Barrier(threads)

    def worker() -> None:
        start.wait()
        work()

    pool = [threading.Thread(target=worker) for _ in range(threads)]
    for thread in pool:
        thread.start()
    for thread in pool:
        thread.join()


class SwitchingDeque(deque[float]):
    """Lets other threads run between checking the budget and recording a request: the exact
    moment where two threads could both see a free slot if the limiter had no lock."""

    def __len__(self) -> int:
        size = super().__len__()
        time.sleep(0)
        return size


def contended_limiter(limit: int) -> RateLimiter:
    limiter = RateLimiter(limit, now=lambda: 5_000.0)
    limiter._sent_at = SwitchingDeque()  # test hook: widens the window a race would need
    return limiter


def acquire_from_threads(limiter: RateLimiter, reserve: int, *, threads: int, attempts: int) -> list[bool]:
    granted: list[bool] = []
    lock = threading.Lock()

    def attempt() -> None:
        for _ in range(attempts):
            result = limiter.try_acquire(reserve=reserve)
            with lock:
                granted.append(result)

    run_together(threads, attempt)
    return granted


@pytest.mark.usefixtures("frequent_thread_switches")
def test_concurrent_requests_never_exceed_the_limit() -> None:
    # Repeated because a race is probabilistic: without the lock, most runs exceed the limit.
    for limit, reserve in [(10, 0), (10, 2), (1, 0)] * 5:
        limiter = contended_limiter(limit)
        granted = acquire_from_threads(limiter, reserve, threads=32, attempts=25)
        assert granted.count(True) == max(1, limit - reserve)
        assert len(granted) == 32 * 25
        assert limiter.snapshot()["usedThisMinute"] == max(1, limit - reserve)


@pytest.mark.usefixtures("frequent_thread_switches")
def test_concurrent_reads_and_updates_keep_the_state_consistent() -> None:
    clock = FakeClock(1_000)
    limiter = RateLimiter(5, now=clock.now)
    errors: list[BaseException] = []

    def mixed() -> None:
        try:
            for i in range(200):
                limiter.try_acquire(reserve=i % 3)
                snapshot = limiter.snapshot()
                assert 0 <= snapshot["usedThisMinute"] <= 5
                limiter.retry_after_seconds()
                if i % 50 == 0:
                    limiter.update_from_provider(remaining=3, reset_seconds=None)
        except BaseException as error:  # reported below, from the main thread
            errors.append(error)

    run_together(16, mixed)
    assert errors == []
    assert limiter.snapshot()["usedThisMinute"] <= 5


def test_the_default_clock_counts_whole_milliseconds_like_date_now() -> None:
    before = time.time() * 1000
    value = wall_clock_ms()
    assert isinstance(value, int)
    assert before - 1 <= value <= time.time() * 1000 + 1
    assert RateLimiter(10).try_acquire() is True


def test_snapshot_keys_are_the_api_field_names() -> None:
    assert list(RateLimiter(10, now=FakeClock().now).snapshot()) == [
        "limitPerMinute",
        "usedThisMinute",
        "providerRemainingThisMinute",
        "blockedForSeconds",
    ]
