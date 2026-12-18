"""Tests for creating voters, finding them again, and ordering their cards."""

import hashlib
import random
from datetime import timedelta
from typing import TYPE_CHECKING

from sqlalchemy import func, select

from cfp_voting.voting.models import CardKind, FlagReason, Vote, Voter, VoteValue
from cfp_voting.voting.service import find_voter, start_voter

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from sqlalchemy.ext.asyncio import AsyncSession

    from cfp_voting.content.models import Content
    from cfp_voting.database import Database
    from tests.conftest import Clock

SEED = 7


class TestStartVoter:
    """Creating a voter and the token that proves who they are."""

    async def test_order_holds_every_active_talk_once_and_no_withdrawn_talk(
        self, session: AsyncSession, make_content: Callable[..., Content], clock: Clock
    ) -> None:
        """A new voter's order is a permutation of the active talk codes."""
        content = make_content(talk_count=8, withdrawn_positions=(2, 5))

        voter, _token = await start_voter(session, content, clock.now(), random.Random(SEED), ip_hash="")

        active_codes = [talk.code for talk in content.talks if not talk.withdrawn]
        assert sorted(voter.card_order) == active_codes
        assert "T-003" not in voter.card_order
        assert "T-006" not in voter.card_order

    async def test_new_voter_starts_at_the_first_card_with_the_current_time(
        self, session: AsyncSession, make_content: Callable[..., Content], clock: Clock
    ) -> None:
        """Position is zero, and both times are the time Start happened."""
        voter, _token = await start_voter(session, make_content(), clock.now(), random.Random(SEED), ip_hash="")

        assert voter.position == 0
        assert voter.created_at == clock.now()
        assert voter.last_seen_at == clock.now()

    async def test_database_holds_the_token_hash_and_never_the_token(
        self, session: AsyncSession, make_content: Callable[..., Content], clock: Clock
    ) -> None:
        """Only the SHA-256 of the token is stored, in the one column meant for it."""
        voter, token = await start_voter(session, make_content(), clock.now(), random.Random(SEED), ip_hash="")
        await session.commit()

        assert voter.token_hash == hashlib.sha256(token.encode()).hexdigest()
        stored_values = [str(getattr(voter, column.key)) for column in Voter.__table__.columns]
        assert not any(token in stored_value for stored_value in stored_values)

    async def test_each_voter_gets_a_different_token(
        self, session: AsyncSession, make_content: Callable[..., Content], clock: Clock
    ) -> None:
        """Tokens are random, and long enough that a guess is hopeless."""
        content = make_content()
        rng = random.Random(SEED)

        _first_voter, first_token = await start_voter(session, content, clock.now(), rng, ip_hash="")
        _second_voter, second_token = await start_voter(session, content, clock.now(), rng, ip_hash="")

        assert first_token != second_token
        assert len(first_token) >= 43


class TestCardOrder:
    """How a new voter's talks are ordered: fewest votes first, ties shuffled."""

    async def test_talks_with_fewer_votes_come_before_talks_with_more(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        make_voter: Callable[..., Awaitable[Voter]],
        cast_vote: Callable[..., Awaitable[Vote]],
        clock: Clock,
    ) -> None:
        """Votes from other voters push a talk toward the end of the new order."""
        content = make_content(talk_count=5)
        first_other = await make_voter(session)
        second_other = await make_voter(session)
        await cast_vote(session, first_other, CardKind.TALK, "T-001", VoteValue.YES)
        await cast_vote(session, second_other, CardKind.TALK, "T-001", VoteValue.NO)
        await cast_vote(session, first_other, CardKind.TALK, "T-002", VoteValue.SUPER)

        voter, _token = await start_voter(session, content, clock.now(), random.Random(SEED), ip_hash="")

        assert set(voter.card_order[:3]) == {"T-003", "T-004", "T-005"}
        assert voter.card_order[3:] == ["T-002", "T-001"]

    async def test_talks_with_equal_votes_come_out_in_a_different_order_for_different_seeds(
        self, session: AsyncSession, make_content: Callable[..., Content], clock: Clock
    ) -> None:
        """With no votes at all, the seed alone decides the order."""
        content = make_content(talk_count=20)

        first_voter, _first_token = await start_voter(session, content, clock.now(), random.Random(1), ip_hash="")
        second_voter, _second_token = await start_voter(session, content, clock.now(), random.Random(2), ip_hash="")

        assert first_voter.card_order != second_voter.card_order
        assert sorted(first_voter.card_order) == sorted(second_voter.card_order)

    async def test_the_same_seed_gives_the_same_order(
        self, session: AsyncSession, make_content: Callable[..., Content], clock: Clock
    ) -> None:
        """A fixed seed makes the order repeatable, which the balance test depends on."""
        content = make_content(talk_count=20)

        first_voter, _first_token = await start_voter(session, content, clock.now(), random.Random(SEED), ip_hash="")
        second_voter, _second_token = await start_voter(session, content, clock.now(), random.Random(SEED), ip_hash="")

        assert first_voter.card_order == second_voter.card_order

    async def test_skips_do_not_count_as_votes(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        make_voter: Callable[..., Awaitable[Voter]],
        cast_vote: Callable[..., Awaitable[Vote]],
        clock: Clock,
    ) -> None:
        """A talk that others only skipped is still as good as unvoted."""
        content = make_content(talk_count=3)
        other = await make_voter(session)
        for _ in range(3):
            skipper = await make_voter(session)
            await cast_vote(session, skipper, CardKind.TALK, "T-001", VoteValue.SKIP)
        await cast_vote(session, other, CardKind.TALK, "T-002", VoteValue.YES)

        voter, _token = await start_voter(session, content, clock.now(), random.Random(SEED), ip_hash="")

        assert voter.card_order[-1] == "T-002"

    async def test_votes_on_questions_do_not_count_toward_a_talk(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        make_voter: Callable[..., Awaitable[Voter]],
        cast_vote: Callable[..., Awaitable[Vote]],
        clock: Clock,
    ) -> None:
        """Two questions answered under T-001 would put it last if they counted, and they do not."""
        content = make_content(talk_count=3)
        first_other = await make_voter(session)
        second_other = await make_voter(session)
        await cast_vote(session, first_other, CardKind.QUESTION, "T-001", VoteValue.YES)
        await cast_vote(session, second_other, CardKind.QUESTION, "T-001", VoteValue.YES)
        await cast_vote(session, first_other, CardKind.TALK, "T-002", VoteValue.YES)

        voter, _token = await start_voter(session, content, clock.now(), random.Random(SEED), ip_hash="")

        assert voter.card_order[-1] == "T-002"


class TestFindVoter:
    """Looking a voter up by token, and keeping their order current."""

    async def test_known_token_returns_the_voter(
        self, session: AsyncSession, make_content: Callable[..., Content], clock: Clock
    ) -> None:
        """The raw token finds the voter it was issued to."""
        content = make_content()
        voter, token = await start_voter(session, content, clock.now(), random.Random(SEED), ip_hash="")

        found = await find_voter(session, content, token, clock.now())

        assert found is voter

    async def test_unknown_token_returns_none(
        self, session: AsyncSession, make_content: Callable[..., Content], clock: Clock
    ) -> None:
        """A token nobody was issued finds no one."""
        content = make_content()
        await start_voter(session, content, clock.now(), random.Random(SEED), ip_hash="")

        assert await find_voter(session, content, "not-a-real-token", clock.now()) is None

    async def test_lookup_updates_last_seen_at(
        self, session: AsyncSession, make_content: Callable[..., Content], clock: Clock
    ) -> None:
        """Each lookup stamps the voter with the time it happened."""
        content = make_content()
        voter, token = await start_voter(session, content, clock.now(), random.Random(SEED), ip_hash="")
        clock.advance(timedelta(hours=2))

        await find_voter(session, content, token, clock.now())

        assert voter.last_seen_at == clock.now()
        assert voter.created_at != clock.now()

    async def test_talk_added_after_the_voter_started_goes_to_the_end_and_is_saved(
        self,
        session: AsyncSession,
        database: Database,
        make_content: Callable[..., Content],
        clock: Clock,
    ) -> None:
        """A new talk is appended to the order, the position stays, and a fresh session sees both."""
        voter, token = await start_voter(
            session, make_content(talk_count=5), clock.now(), random.Random(SEED), ip_hash=""
        )
        voter.position = 2
        original_order = list(voter.card_order)
        await session.commit()

        async with database.write_session() as returning_session:
            found = await find_voter(returning_session, make_content(talk_count=6), token, clock.now())
            assert found is not None
            await returning_session.commit()

        async with database.read_session() as fresh_session:
            saved = (await fresh_session.scalars(select(Voter))).one()
            assert saved.card_order == [*original_order, "T-006"]
            assert saved.position == 2

    async def test_talk_that_returns_from_withdrawn_keeps_its_original_place(
        self, session: AsyncSession, make_content: Callable[..., Content], clock: Clock
    ) -> None:
        """A talk already in the order is never moved, withdrawn or not."""
        voter, token = await start_voter(
            session, make_content(talk_count=5), clock.now(), random.Random(SEED), ip_hash=""
        )
        original_order = list(voter.card_order)

        await find_voter(session, make_content(talk_count=5, withdrawn_positions=(1,)), token, clock.now())
        assert voter.card_order == original_order

        await find_voter(session, make_content(talk_count=5), token, clock.now())
        assert voter.card_order == original_order

    async def test_talk_withdrawn_before_the_voter_started_is_added_at_the_end_when_it_returns(
        self, session: AsyncSession, make_content: Callable[..., Content], clock: Clock
    ) -> None:
        """A talk that was never in the order has no original place, so it goes last."""
        voter, token = await start_voter(
            session, make_content(talk_count=5, withdrawn_positions=(1,)), clock.now(), random.Random(SEED), ip_hash=""
        )
        original_order = list(voter.card_order)
        assert "T-002" not in original_order

        await find_voter(session, make_content(talk_count=5), token, clock.now())

        assert voter.card_order == [*original_order, "T-002"]


class TestBalance:
    """The order spreads votes evenly across talks."""

    async def test_every_talk_gets_at_least_eight_votes(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        pass_talks: Callable[..., Awaitable[None]],
        clock: Clock,
    ) -> None:
        """100 voters doing 25 talks each, 10 at a time, over 171 talks."""
        content = make_content(talk_count=171)
        rng = random.Random(SEED)

        for _wave in range(10):
            wave = [(await start_voter(session, content, clock.now(), rng, ip_hash=""))[0] for _voter in range(10)]
            for voter in wave:
                await pass_talks(session, voter, 25)

        votes_per_talk = dict((await session.execute(select(Vote.card_id, func.count()).group_by(Vote.card_id))).all())
        assert min(votes_per_talk.get(talk.code, 0) for talk in content.talks) >= 8


class TestStartVoterAddress:
    """Start stores the address hash and the shared-address flag."""

    async def test_the_address_hash_is_stored_and_the_voter_is_not_flagged(
        self, session: AsyncSession, make_content: Callable[..., Content], clock: Clock
    ) -> None:
        """A first voter on an address is normal."""
        voter, _token = await start_voter(session, make_content(), clock.now(), random.Random(SEED), ip_hash="a" * 64)

        assert voter.ip_hash == "a" * 64
        assert voter.flag_reason is None

    async def test_the_eleventh_voter_on_one_address_is_flagged_shared_ip(
        self, session: AsyncSession, make_content: Callable[..., Content], clock: Clock
    ) -> None:
        """The first ten count normally, set by voters_per_ip in the config."""
        content = make_content()
        voters = [
            (await start_voter(session, content, clock.now(), random.Random(SEED), ip_hash="a" * 64))[0]
            for _voter in range(11)
        ]

        assert [voter.flag_reason for voter in voters[:10]] == [None] * 10
        assert voters[10].flag_reason is FlagReason.SHARED_IP

    async def test_the_limit_comes_from_the_config(
        self, session: AsyncSession, make_content: Callable[..., Content], clock: Clock
    ) -> None:
        """A voters_per_ip of 2 flags the third voter."""
        content = make_content()
        content.config.voters_per_ip = 2
        voters = [
            (await start_voter(session, content, clock.now(), random.Random(SEED), ip_hash="a" * 64))[0]
            for _voter in range(3)
        ]

        assert [voter.flag_reason for voter in voters] == [None, None, FlagReason.SHARED_IP]

    async def test_voters_on_another_address_are_not_flagged(
        self, session: AsyncSession, make_content: Callable[..., Content], clock: Clock
    ) -> None:
        """Only the same hash counts."""
        content = make_content()
        for _voter in range(11):
            await start_voter(session, content, clock.now(), random.Random(SEED), ip_hash="a" * 64)

        voter, _token = await start_voter(session, content, clock.now(), random.Random(SEED), ip_hash="b" * 64)

        assert voter.flag_reason is None

    async def test_voters_without_an_address_are_never_flagged_as_sharing_one(
        self, session: AsyncSession, make_content: Callable[..., Content], clock: Clock
    ) -> None:
        """An empty hash is stored as no hash, and no hash is not an address."""
        content = make_content()
        voters = [
            (await start_voter(session, content, clock.now(), random.Random(SEED), ip_hash=""))[0]
            for _voter in range(12)
        ]

        assert all(voter.flag_reason is None for voter in voters)
        assert all(voter.ip_hash is None for voter in voters)
