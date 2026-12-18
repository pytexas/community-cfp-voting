"""Tests for the shared-address and speed flags."""

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from cfp_voting.abuse.service import shared_ip_flag, speed_flag
from cfp_voting.voting.models import FlagReason

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from sqlalchemy.ext.asyncio import AsyncSession

    from cfp_voting.voting.models import Voter
    from tests.conftest import Clock

LIMIT = 10
HASH = "a" * 64
OTHER_HASH = "b" * 64


def times_every(clock: Clock, gap: timedelta, count: int) -> list[datetime]:
    """Make vote times spaced evenly apart.

    Args:
        clock: The test clock, whose current time is the first vote.
        gap: The time between neighbors.
        count: How many times to make.

    Returns:
        The times, oldest first.
    """
    return [clock.now() + gap * index for index in range(count)]


class TestSharedIpFlag:
    """The first voters on an address count normally and later ones are flagged."""

    async def test_the_first_ten_voters_are_not_flagged_and_the_eleventh_is(
        self, session: AsyncSession, make_voter: Callable[..., Awaitable[Voter]]
    ) -> None:
        """Ten voters are already stored, so the next one is the 11th."""
        for stored in range(LIMIT):
            assert await shared_ip_flag(session, HASH, LIMIT) is None, stored
            await make_voter(session, ip_hash=HASH)

        assert await shared_ip_flag(session, HASH, LIMIT) is FlagReason.SHARED_IP

    async def test_the_limit_comes_from_the_argument(
        self, session: AsyncSession, make_voter: Callable[..., Awaitable[Voter]]
    ) -> None:
        """A limit of two flags the third voter."""
        await make_voter(session, ip_hash=HASH)
        await make_voter(session, ip_hash=HASH)

        assert await shared_ip_flag(session, HASH, 2) is FlagReason.SHARED_IP
        assert await shared_ip_flag(session, HASH, 3) is None

    async def test_voters_on_other_addresses_are_unaffected(
        self, session: AsyncSession, make_voter: Callable[..., Awaitable[Voter]]
    ) -> None:
        """Only voters with the same hash count."""
        for _voter in range(LIMIT + 3):
            await make_voter(session, ip_hash=HASH)

        assert await shared_ip_flag(session, OTHER_HASH, LIMIT) is None

    async def test_voters_with_deleted_hashes_never_share_an_address(
        self, session: AsyncSession, make_voter: Callable[..., Awaitable[Voter]]
    ) -> None:
        """After deletion, many voters have no hash, and that is not an address."""
        for _voter in range(LIMIT + 3):
            await make_voter(session, ip_hash=None)
            await make_voter(session, ip_hash="")

        assert await shared_ip_flag(session, "", LIMIT) is None


class TestSpeedFlag:
    """A voter who answers cards faster than a person can read is flagged."""

    def test_twenty_cards_with_a_median_gap_of_half_a_second_is_flagged(self, clock: Clock) -> None:
        """The median gap is 0.5 seconds."""
        times = times_every(clock, timedelta(seconds=0.5), 20)

        assert speed_flag(times) is FlagReason.SPEED

    def test_nineteen_cards_at_that_speed_is_not_flagged(self, clock: Clock) -> None:
        """Short ballots never trip the rule."""
        times = times_every(clock, timedelta(seconds=0.5), 19)

        assert speed_flag(times) is None

    def test_twenty_cards_at_two_seconds_is_not_flagged_even_with_one_long_break(self, clock: Clock) -> None:
        """A slow voter stays unflagged."""
        before_break = times_every(clock, timedelta(seconds=2), 10)
        after_break = [before_break[-1] + timedelta(minutes=30) + timedelta(seconds=2) * index for index in range(10)]
        times = [*before_break, *after_break]

        assert len(times) == 20
        assert speed_flag(times) is None

    def test_a_median_of_exactly_one_second_is_not_flagged(self, clock: Clock) -> None:
        """The rule is strictly under one second."""
        times = times_every(clock, timedelta(seconds=1), 20)

        assert speed_flag(times) is None

    def test_a_median_just_under_one_second_is_flagged(self, clock: Clock) -> None:
        """The edge on the other side."""
        times = times_every(clock, timedelta(seconds=0.999), 20)

        assert speed_flag(times) is FlagReason.SPEED

    def test_a_long_break_does_not_hide_fast_voting(self, clock: Clock) -> None:
        """The median ignores a handful of long gaps, which the mean would not."""
        fast = times_every(clock, timedelta(seconds=0.2), 20)
        times = [*fast[:5], *[moment + timedelta(hours=2) for moment in fast[5:]]]

        assert speed_flag(times) is FlagReason.SPEED

    def test_more_than_twenty_cards_all_count(self, clock: Clock) -> None:
        """A voter past 20 cards is still checked."""
        times = times_every(clock, timedelta(seconds=0.5), 40)

        assert speed_flag(times) is FlagReason.SPEED

    def test_no_times_is_not_flagged(self) -> None:
        """An empty ballot is not fast."""
        assert speed_flag([]) is None
