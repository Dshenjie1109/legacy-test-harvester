"""Legacy sliding-window in-memory rate limiter."""

from __future__ import annotations

import time
from typing import Callable, Dict, List


class SlidingWindowLimiter:
    """Allows up to `limit` requests per `window_seconds` per key."""

    def __init__(
        self,
        limit: int,
        window_seconds: float,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if limit <= 0:
            raise ValueError("limit must be positive")
        if window_seconds <= 0:
            raise ValueError("window_seconds must be positive")
        self.limit = limit
        self.window_seconds = window_seconds
        self._clock = clock
        self._events: Dict[str, List[float]] = {}

    def _prune(self, key: str, now: float) -> List[float]:
        cutoff = now - self.window_seconds
        bucket = [ts for ts in self._events.get(key, []) if ts > cutoff]
        self._events[key] = bucket
        return bucket

    def allow(self, key: str) -> bool:
        if not key:
            raise ValueError("key must be non-empty")
        now = self._clock()
        bucket = self._prune(key, now)
        if len(bucket) >= self.limit:
            return False
        bucket.append(now)
        return True

    def remaining(self, key: str) -> int:
        if not key:
            raise ValueError("key must be non-empty")
        now = self._clock()
        bucket = self._prune(key, now)
        left = self.limit - len(bucket)
        return left if left > 0 else 0
