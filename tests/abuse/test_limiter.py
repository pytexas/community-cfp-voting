"""Tests for the sliding window limiter."""

import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from typing import TYPE_CHECKING

import pytest

from cfp_voting.abuse.limiter import SlidingWindowLimiter

if TYPE_CHECKING:
    from collections.abc import Iterator

    from tests.conftest import Clock

WINDOW = timedelta(minutes=1)


class TestLimit:
    """The Nth request in a window is allowed and the next is refused."""

    def test_requests_up_to_the_limit_are_allowed_and_the_next_is_refused(self, clock: Clock) -> None:
        """Three are allowed, the fourth waits."""
        limiter = SlidingWindowLimiter(3, WINDOW)

        results = [limiter.check("voter", clock.now()) for _request in range(4)]

        assert results[:3] == [None, None, None]
        assert results[3] is not None

    def test_a_refusal_returns_the_whole_seconds_until_the_next_request_is_allowed(self, clock: Clock) -> None:
        """The oldest request leaves the window 60 seconds after it, rounded up."""
        limiter = SlidingWindowLimiter(2, WINDOW)
        limiter.check("voter", clock.now())
        clock.advance(timedelta(seconds=10))
        limiter.check("voter", clock.now())
        clock.advance(timedelta(seconds=20.5))

        assert limiter.check("voter", clock.now()) == 30

    def test_requests_are_allowed_again_once_the_window_slides_past_the_old_ones(self, clock: Clock) -> None:
        """At the wait it gave, the request goes through."""
        limiter = SlidingWindowLimiter(2, WINDOW)
        limiter.check("voter", clock.now())
        limiter.check("voter", clock.now())
        wait = limiter.check("voter", clock.now())
        assert wait == 60

        clock.advance(timedelta(seconds=wait - 1))
        assert limiter.check("voter", clock.now()) == 1
        clock.advance(timedelta(seconds=1))
        assert limiter.check("voter", clock.now()) is None

    def test_the_wait_is_right_when_older_requests_have_left_but_a_newer_one_has_not(self, clock: Clock) -> None:
        """Limit 2 with hits at 0s and 30s: refused at 40s for 20s, allowed at exactly 60s."""
        limiter = SlidingWindowLimiter(2, WINDOW)
        limiter.check("voter", clock.now())
        clock.advance(timedelta(seconds=30))
        limiter.check("voter", clock.now())
        clock.advance(timedelta(seconds=10))

        wait = limiter.check("voter", clock.now())
        assert wait == 20

        clock.advance(timedelta(seconds=20))
        assert limiter.check("voter", clock.now()) is None

    def test_the_window_slides_instead_of_resetting(self, clock: Clock) -> None:
        """Only requests older than the window are forgotten."""
        limiter = SlidingWindowLimiter(2, WINDOW)
        limiter.check("voter", clock.now())
        clock.advance(timedelta(seconds=40))
        limiter.check("voter", clock.now())
        clock.advance(timedelta(seconds=30))

        assert limiter.check("voter", clock.now()) is None
        assert limiter.check("voter", clock.now()) is not None

    def test_separate_keys_have_separate_counts(self, clock: Clock) -> None:
        """One voter at the limit does not slow another."""
        limiter = SlidingWindowLimiter(1, WINDOW)
        limiter.check("first", clock.now())

        assert limiter.check("first", clock.now()) is not None
        assert limiter.check("second", clock.now()) is None

    def test_a_refused_request_does_not_push_the_wait_further_out(self, clock: Clock) -> None:
        """Hammering a closed door does not keep it closed."""
        limiter = SlidingWindowLimiter(1, WINDOW)
        limiter.check("voter", clock.now())
        for _attempt in range(5):
            clock.advance(timedelta(seconds=5))
            assert limiter.check("voter", clock.now()) is not None

        clock.advance(timedelta(seconds=35))

        assert limiter.check("voter", clock.now()) is None


class TestPeek:
    """Peek asks whether a key is over its limit without counting a request."""

    def test_it_is_none_under_the_limit_and_the_wait_at_it(self, clock: Clock) -> None:
        limiter = SlidingWindowLimiter(2, WINDOW)
        limiter.check("voter", clock.now())
        assert limiter.peek("voter", clock.now()) is None

        limiter.check("voter", clock.now())

        assert limiter.peek("voter", clock.now()) == 60

    def test_it_counts_nothing_however_often_it_is_asked(self, clock: Clock) -> None:
        limiter = SlidingWindowLimiter(2, WINDOW)
        limiter.check("voter", clock.now())
        for _ask in range(10):
            limiter.peek("voter", clock.now())

        assert limiter.check("voter", clock.now()) is None
        assert limiter.check("voter", clock.now()) is not None

    def test_it_ignores_requests_that_have_left_the_window(self, clock: Clock) -> None:
        limiter = SlidingWindowLimiter(1, WINDOW)
        limiter.check("voter", clock.now())
        clock.advance(WINDOW)

        assert limiter.peek("voter", clock.now()) is None

    def test_a_key_never_seen_is_none_and_is_not_remembered(self, clock: Clock) -> None:
        limiter = SlidingWindowLimiter(1, WINDOW)

        assert limiter.peek("stranger", clock.now()) is None
        assert limiter.key_count == 0


class TestMemory:
    """Keys with nothing recent are forgotten."""

    def test_keys_with_nothing_recent_are_dropped(self, clock: Clock) -> None:
        """After a window with no requests, a new request finds no old keys left."""
        limiter = SlidingWindowLimiter(5, WINDOW)
        for number in range(100):
            limiter.check(f"address-{number}", clock.now())
        assert limiter.key_count == 100

        clock.advance(WINDOW)
        limiter.check("late", clock.now())

        assert limiter.key_count == 1

    def test_a_key_with_a_recent_request_is_kept(self, clock: Clock) -> None:
        """Only idle keys go."""
        limiter = SlidingWindowLimiter(5, WINDOW)
        limiter.check("old", clock.now())
        clock.advance(timedelta(seconds=45))
        limiter.check("recent", clock.now())
        clock.advance(timedelta(seconds=30))

        limiter.check("late", clock.now())

        assert limiter.key_count == 2

    def test_a_busy_key_does_not_stop_idle_keys_behind_it_from_being_dropped(self, clock: Clock) -> None:
        """The busy key asked first, so it must move to the back or it would shield every idle key."""
        limiter = SlidingWindowLimiter(5, WINDOW)
        limiter.check("busy", clock.now())
        clock.advance(timedelta(seconds=1))
        for number in range(100):
            limiter.check(f"idle-{number}", clock.now())
        clock.advance(timedelta(seconds=29))
        limiter.check("busy", clock.now())
        clock.advance(timedelta(seconds=29))
        limiter.check("busy", clock.now())
        clock.advance(timedelta(seconds=31))

        limiter.check("late", clock.now())

        assert limiter.key_count == 2

    def test_a_key_that_keeps_asking_while_refused_still_ages_out(self, clock: Clock) -> None:
        """Refused requests are not recorded, so they cannot keep a key alive."""
        limiter = SlidingWindowLimiter(1, WINDOW)
        limiter.check("voter", clock.now())
        for _attempt in range(11):
            clock.advance(timedelta(seconds=5))
            limiter.check("voter", clock.now())

        assert limiter.key_count == 1
        clock.advance(WINDOW)
        limiter.check("other", clock.now())
        assert limiter.key_count == 1


@pytest.fixture
def fast_thread_switching() -> Iterator[None]:
    """Make the interpreter switch threads very often, so a missing lock shows up.

    Yields:
        Nothing. The old switch interval comes back when the test ends.
    """
    old_interval = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)
    yield
    sys.setswitchinterval(old_interval)


@pytest.mark.usefixtures("fast_thread_switching")
class TestThreads:
    """Many threads share one limiter."""

    def test_fifty_threads_sharing_keys_never_get_more_than_the_limit(self, clock: Clock) -> None:
        """Every key allows exactly the limit, however the threads interleave."""
        limit = 10
        key_count = 300
        thread_count = 50
        limiter = SlidingWindowLimiter(limit, WINDOW)
        start_together = Barrier(thread_count)
        now = clock.now()

        def hammer() -> list[int]:
            """Check every key once and count how many requests were allowed per key.

            Returns:
                A list of 1 for an allowed request and 0 for a refused one, one entry per key.
            """
            start_together.wait()
            return [int(limiter.check(f"key-{number}", now) is None) for number in range(key_count)]

        with ThreadPoolExecutor(max_workers=thread_count) as pool:
            futures = [pool.submit(hammer) for _thread in range(thread_count)]
            allowed_per_key = [sum(column) for column in zip(*(future.result() for future in futures), strict=True)]

        assert allowed_per_key == [limit] * key_count
