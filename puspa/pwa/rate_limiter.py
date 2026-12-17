"""Sliding-window rate limiter for the PWA demo/auth routes.

Split out of ``puspa.pwa.demo_backend`` (size ratchet); re-exported
there as ``RateLimiter``. Process-local: enough for a one-server
demo, not a substitute for proxy rate limiting.
"""

from __future__ import annotations

import time
from collections import defaultdict, deque


class RateLimiter:
    """Sliding-window sederhana per kunci (IP). Proses-lokal, cukup
    untuk demo satu server; bukan pengganti rate limit di proxy."""

    def __init__(self, limit: int, window_seconds: float = 60.0):
        self.limit = max(1, int(limit))
        self.window = float(window_seconds)
        self._hits: dict[str, deque] = defaultdict(deque)

    def allow(self, key: str, *, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        hits = self._hits[key or "unknown"]
        while hits and hits[0] <= now - self.window:
            hits.popleft()
        if len(hits) >= self.limit:
            return False
        hits.append(now)
        return True

    def retry_after(self, key: str, *, now: float | None = None) -> int:
        now = time.time() if now is None else now
        hits = self._hits.get(key or "unknown")
        if not hits:
            return 0
        return max(1, int(hits[0] + self.window - now) + 1)
