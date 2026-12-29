import math
import time
from collections import deque
from collections.abc import Callable

from app.domain.exceptions import RateLimitExceededError


class SlidingWindowRateLimiter:
    """In-memory per-key sliding-window rate limiter for audio endpoints."""

    def __init__(
        self,
        *,
        max_units: int = 60,
        window_seconds: float = 60.0,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._max_units = max(1, max_units)
        self._window_seconds = max(1.0, window_seconds)
        self._now = time.monotonic if clock is None else clock
        self._hits: dict[str, deque[float]] = {}

    def check(self, key: str, *, units: int = 1) -> None:
        now = float(self._now())
        cutoff = now - self._window_seconds
        bucket = self._hits.setdefault(key, deque())

        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

        cost = max(1, units)
        if len(bucket) + cost > self._max_units:
            retry_after = (
                max(1, math.ceil(self._window_seconds - (now - bucket[0])))
                if bucket
                else int(self._window_seconds)
            )
            raise RateLimitExceededError(
                "Limite de requisições de áudio atingido. Tente novamente em instantes.",
                retry_after_seconds=retry_after,
            )

        for _ in range(cost):
            bucket.append(now)

        # Opportunistic cleanup to keep memory bounded across long-lived instances
        if len(self._hits) > 2048:
            stale = [k for k, dq in self._hits.items() if not dq or dq[-1] <= cutoff]
            for k in stale:
                self._hits.pop(k, None)
