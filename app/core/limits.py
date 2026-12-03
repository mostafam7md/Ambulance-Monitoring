"""Small in-process guards against local DoS (single uvicorn worker, localhost only)."""

import time
from collections import deque

# Passed to FastAPI(max_body_size=...): 413 before routing, parsing or auth.
MAX_BODY_BYTES = 256 * 1024  # largest legit body: an ECG batch of 10 000 samples (~50 KB)


class SlidingWindowLimiter:
    """At most `limit` events per `window` seconds (global). Used for /auth/token."""

    def __init__(self, limit: int, window: float) -> None:
        self.limit = limit
        self.window = window
        self._events: deque[float] = deque()

    def allow(self) -> bool:
        now = time.monotonic()
        while self._events and now - self._events[0] > self.window:
            self._events.popleft()
        if len(self._events) >= self.limit:
            return False
        self._events.append(now)
        return True
