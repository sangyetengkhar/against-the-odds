"""Client-side request throttle for the football data provider (Python port).

Port of server/src/services/providers/rateLimiter.js, with the same behaviour:

The free plan allows roughly 10 requests per minute. We count our own requests in a sliding
one-minute window, and also obey the provider's own "requests left" / "reset in N seconds"
headers when it sends them. When the budget is used up the call is refused locally instead
of sending a request that the provider would reject.

`reserve` keeps a few slots free for important calls: head-to-head lookups ask with a reserve
so they can never starve the season sync.

Unlike JavaScript, FastAPI runs synchronous endpoints in a thread pool, so every method holds
a lock: checking the budget and recording a request happen as one step.
"""

import math
import threading
import time
from collections import deque
from collections.abc import Callable
from typing import TypedDict

from app.js_compat import is_finite_number, math_max


class RateLimitSnapshot(TypedDict):
    """Part of the API's JSON (meta.rateLimit), so the keys stay camelCase."""

    limitPerMinute: int
    usedThisMinute: int
    providerRemainingThisMinute: float | None
    blockedForSeconds: int


def wall_clock_ms() -> int:
    """Date.now(): whole milliseconds since the epoch."""
    return time.time_ns() // 1_000_000


class RateLimiter:
    def __init__(self, limit: int, *, window_ms: float = 60_000, now: Callable[[], float] = wall_clock_ms) -> None:
        self._limit = limit
        self._window_ms = window_ms
        self._now = now
        self._lock = threading.Lock()
        self._sent_at: deque[float] = deque()
        self._blocked_until: float = 0
        self._provider_remaining: float | None = None

    def _prune(self, moment: float) -> None:
        while self._sent_at and moment - self._sent_at[0] >= self._window_ms:
            self._sent_at.popleft()

    def try_acquire(self, *, reserve: int = 0) -> bool:
        """Records a request and returns True if it may be sent now; False if the budget is used up."""
        with self._lock:
            moment = self._now()
            self._prune(moment)
            if moment < self._blocked_until:
                return False
            if len(self._sent_at) >= max(1, self._limit - reserve):
                return False
            # The provider says we're out; allow one probe per window so we notice when it resets.
            if self._provider_remaining is not None and self._provider_remaining <= reserve and self._sent_at:
                return False
            self._sent_at.append(moment)
            return True

    def retry_after_seconds(self) -> int:
        """Seconds until another request could be sent."""
        with self._lock:
            moment = self._now()
            self._prune(moment)
            until_block_ends = math_max(0, self._blocked_until - moment)
            until_slot_frees = math_max(0, self._window_ms - (moment - self._sent_at[0])) if self._sent_at else 0
            return max(1, math.ceil(math_max(until_block_ends, until_slot_frees) / 1000))

    def update_from_provider(self, *, remaining: float | None = None, reset_seconds: float | None = None) -> None:
        """Applies the provider's own quota headers (either value may be None)."""
        with self._lock:
            if is_finite_number(remaining):
                self._provider_remaining = remaining
            if remaining == 0 and is_finite_number(reset_seconds) and reset_seconds > 0:
                self._blocked_until = math_max(self._blocked_until, self._now() + reset_seconds * 1000)

    def block_for(self, seconds: float) -> None:
        """Stops all requests for a while, e.g. after the provider answered HTTP 429."""
        with self._lock:
            self._blocked_until = math_max(self._blocked_until, self._now() + seconds * 1000)
            self._provider_remaining = 0

    def snapshot(self) -> RateLimitSnapshot:
        with self._lock:
            moment = self._now()
            self._prune(moment)
            blocked = moment < self._blocked_until
            return {
                "limitPerMinute": self._limit,
                "usedThisMinute": len(self._sent_at),
                "providerRemainingThisMinute": self._provider_remaining,
                "blockedForSeconds": math.ceil((self._blocked_until - moment) / 1000) if blocked else 0,
            }

    def reset(self) -> None:
        with self._lock:
            self._sent_at.clear()
            self._blocked_until = 0
            self._provider_remaining = None
