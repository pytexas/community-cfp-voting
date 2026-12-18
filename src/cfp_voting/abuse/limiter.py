"""A sliding window rate limiter that keeps its counts in memory."""

import math
from collections import OrderedDict, deque
from threading import Lock
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import datetime, timedelta


class SlidingWindowLimiter:
    """Allow each key a fixed number of requests in any window of time.

    Counts live in memory, so the app must run as one process, and a restart clears them.
    Each key holds a deque of the times of its allowed requests. Refused requests are not
    recorded, so hammering a closed door does not keep it closed.

    The keys are kept in order of their newest request, so idle keys sit at the front and are
    dropped from there without scanning the rest. One lock covers each whole check, because
    the read, the prune, and the append must not interleave between threads.

    Attributes:
        limit: How many requests a key may make in one window.
        window: The length of the window.
    """

    def __init__(self, limit: int, window: timedelta) -> None:
        """Create an empty limiter.

        Args:
            limit: How many requests a key may make in one window.
            window: The length of the window.
        """
        self.limit = limit
        self.window = window
        self._hits: OrderedDict[str, deque[datetime]] = OrderedDict()
        self._lock = Lock()

    @property
    def key_count(self) -> int:
        """How many keys the limiter is holding in memory.

        Returns:
            The number of keys with a request in the last window, as of the latest check.
        """
        with self._lock:
            return len(self._hits)

    def peek(self, key: str, now: datetime) -> int | None:
        """Ask whether a key is over its limit, without counting a request or changing anything.

        Args:
            key: Who is asking, such as an address hash.
            now: The current time, with a UTC offset.

        Returns:
            None when the key is under its limit, or the whole seconds (at least 1) until it would be.
        """
        with self._lock:
            cutoff = now - self.window
            recent = [hit for hit in self._hits.get(key, ()) if hit > cutoff]
            if len(recent) < self.limit:
                return None
            return max(1, math.ceil((recent[0] + self.window - now).total_seconds()))

    def check(self, key: str, now: datetime) -> int | None:
        """Count one request from a key, unless the key is over its limit.

        Args:
            key: Who is asking, such as an address hash or a voter ID.
            now: The current time, with a UTC offset.

        Returns:
            None when the request is allowed and counted, or the whole seconds to wait
            (at least 1) before the next request would be allowed.
        """
        with self._lock:
            cutoff = now - self.window

            # Idle keys are a prefix: the newest request of the first key is the oldest of any key's newest.
            while self._hits:
                oldest_key = next(iter(self._hits))
                if self._hits[oldest_key][-1] > cutoff:
                    break
                del self._hits[oldest_key]

            hits = self._hits.get(key)
            if hits is None:
                hits = self._hits[key] = deque()
            while hits and hits[0] <= cutoff:
                hits.popleft()

            if len(hits) >= self.limit:
                return max(1, math.ceil((hits[0] + self.window - now).total_seconds()))

            hits.append(now)
            self._hits.move_to_end(key)
            return None
