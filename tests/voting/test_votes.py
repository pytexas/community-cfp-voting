"""Tests for recording and changing votes."""

from datetime import timedelta
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import event, func, select

from cfp_voting.content.models import Question
from cfp_voting.voting.exceptions import (
    CardNotCurrentError,
    SuperVotesSpentError,
    UnknownCardError,
    ValueNotAllowedError,
)
from cfp_voting.voting.models import CardKind, FlagReason, Vote, Voter, VoteValue
from cfp_voting.voting.service import deck_state, record_vote
from tests.conftest import START_TIME

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from typing import Any

    from sqlalchemy import Connection
    from sqlalchemy.ext.asyncio import AsyncSession
    from sqlalchemy.orm import Mapper

    from cfp_voting.content.models import Content
    from cfp_voting.voting.cards import CardLookup
    from cfp_voting.voting.service import DeckState
    from tests.conftest import Clock


async def count_votes(session: AsyncSession, voter: Voter) -> int:
    """Count the voter's saved votes.

    Args:
        session: The database session.
        voter: The voter.

    Returns:
        The number of vote rows for the voter.
    """
    return await session.scalar(select(func.count()).select_from(Vote).where(Vote.voter_id == voter.id)) or 0


async def find_vote(session: AsyncSession, voter: Voter, code: str) -> Vote:
    """Load the voter's vote on one card.

    Args:
        session: The database session.
        voter: The voter.
        code: The talk code or question ID.

    Returns:
        The vote row.
    """
    return (await session.scalars(select(Vote).where(Vote.voter_id == voter.id, Vote.card_id == code))).one()


class TestRecordVote:
    """Votes on the current card."""

    async def test_vote_on_the_current_talk_is_saved_and_moves_the_position_past_it(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        ordered_voter: Callable[..., Awaitable[Voter]],
        send_vote: Callable[..., Awaitable[DeckState]],
    ) -> None:
        """The vote is saved and the next talk becomes current."""
        content = make_content()
        voter = await ordered_voter(session, content)

        state = await send_vote(session, content, voter, "T-001", VoteValue.NO)

        assert (await find_vote(session, voter, "T-001")).value is VoteValue.NO
        assert voter.position == 1
        assert state.card is not None
        assert state.card.card_id == "T-002"
        assert state.seen_count == 1

    async def test_position_lands_after_the_voted_talk_when_withdrawn_talks_were_passed_over(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        ordered_voter: Callable[..., Awaitable[Voter]],
        send_vote: Callable[..., Awaitable[DeckState]],
    ) -> None:
        """Voting on T-003 with T-002 withdrawn puts the position at index 3, not 2."""
        content = make_content(talk_count=4, withdrawn_positions=(1,))
        voter = await ordered_voter(session, content)
        await send_vote(session, content, voter, "T-001")

        await send_vote(session, content, voter, "T-003")

        assert voter.position == 3

    async def test_vote_on_a_question_is_saved_and_leaves_the_position_alone(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        ordered_voter: Callable[..., Awaitable[Voter]],
        send_vote: Callable[..., Awaitable[DeckState]],
    ) -> None:
        """A question has no place in the talk order."""
        content = make_content(questions=[Question(id="q1", text="Stay for the keynote?")])
        voter = await ordered_voter(session, content)

        state = await send_vote(session, content, voter, "q1", VoteValue.YES)

        assert (await find_vote(session, voter, "q1")).card_kind is CardKind.QUESTION
        assert voter.position == 0
        assert state.card is not None
        assert state.card.card_id == "T-001"

    async def test_skip_is_not_allowed_on_a_question(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        ordered_voter: Callable[..., Awaitable[Voter]],
        send_vote: Callable[..., Awaitable[DeckState]],
    ) -> None:
        """Questions take yes, no, and super only, and nothing is saved for a skip."""
        content = make_content(questions=[Question(id="q1", text="Stay for the keynote?")])
        voter = await ordered_voter(session, content)

        with pytest.raises(ValueNotAllowedError):
            await send_vote(session, content, voter, "q1", VoteValue.SKIP)

        assert await count_votes(session, voter) == 0

    async def test_sending_the_same_vote_twice_gives_one_row_and_the_same_state(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        ordered_voter: Callable[..., Awaitable[Voter]],
        send_vote: Callable[..., Awaitable[DeckState]],
    ) -> None:
        """A retry after a lost answer changes nothing."""
        content = make_content()
        voter = await ordered_voter(session, content)
        first = await send_vote(session, content, voter, "T-001")

        second = await send_vote(session, content, voter, "T-001")

        assert second == first
        assert await count_votes(session, voter) == 1
        assert voter.position == 1


class TestChangeVote:
    """Changing a vote that was already cast."""

    async def test_changing_an_earlier_vote_keeps_the_position_and_created_time(
        self,
        session: AsyncSession,
        clock: Clock,
        make_content: Callable[..., Content],
        ordered_voter: Callable[..., Awaitable[Voter]],
        send_vote: Callable[..., Awaitable[DeckState]],
    ) -> None:
        """Only the value and the updated time change."""
        content = make_content()
        voter = await ordered_voter(session, content)
        await send_vote(session, content, voter, "T-001", VoteValue.YES)
        await send_vote(session, content, voter, "T-002", VoteValue.YES)
        clock.advance(timedelta(minutes=5))

        await send_vote(session, content, voter, "T-001", VoteValue.NO)

        changed = await find_vote(session, voter, "T-001")
        assert changed.value is VoteValue.NO
        assert changed.created_at == START_TIME
        assert changed.updated_at == START_TIME + timedelta(minutes=5)
        assert voter.position == 2

    async def test_a_skip_can_be_changed_to_a_vote(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        ordered_voter: Callable[..., Awaitable[Voter]],
        send_vote: Callable[..., Awaitable[DeckState]],
    ) -> None:
        """Skips are votes that can be changed like any other."""
        content = make_content()
        voter = await ordered_voter(session, content)
        await send_vote(session, content, voter, "T-001", VoteValue.SKIP)

        await send_vote(session, content, voter, "T-001", VoteValue.YES)

        assert (await find_vote(session, voter, "T-001")).value is VoteValue.YES
        assert await count_votes(session, voter) == 1


class TestCardErrors:
    """Cards that cannot be voted on."""

    async def test_a_card_that_is_neither_current_nor_voted_on_raises_and_saves_nothing(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        ordered_voter: Callable[..., Awaitable[Voter]],
        send_vote: Callable[..., Awaitable[DeckState]],
    ) -> None:
        """T-003 is not the card the voter is on."""
        content = make_content()
        voter = await ordered_voter(session, content)

        with pytest.raises(CardNotCurrentError):
            await send_vote(session, content, voter, "T-003")

        await session.refresh(voter)
        assert await count_votes(session, voter) == 0
        assert voter.position == 0

    async def test_a_talk_is_not_current_while_a_question_is_unanswered(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        ordered_voter: Callable[..., Awaitable[Voter]],
        send_vote: Callable[..., Awaitable[DeckState]],
    ) -> None:
        """Questions come first, so the first talk waits for the answer and nothing is saved for it."""
        content = make_content(questions=[Question(id="q1", text="Stay for the keynote?")])
        voter = await ordered_voter(session, content)

        with pytest.raises(CardNotCurrentError):
            await send_vote(session, content, voter, "T-001")

        assert await count_votes(session, voter) == 0
        assert voter.position == 0

    async def test_a_later_question_is_not_current_while_an_earlier_one_is_unanswered(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        ordered_voter: Callable[..., Awaitable[Voter]],
        send_vote: Callable[..., Awaitable[DeckState]],
    ) -> None:
        """Questions are answered in file order."""
        questions = [Question(id="q1", text="Stay for the keynote?"), Question(id="q2", text="Join the sprints?")]
        content = make_content(questions=questions)
        voter = await ordered_voter(session, content)

        with pytest.raises(CardNotCurrentError):
            await send_vote(session, content, voter, "q2")

    @pytest.mark.parametrize("sent_id", ["T-001", "t-0000000000000000", "q-missing", ""])
    async def test_an_id_that_matches_no_card_raises_unknown_card(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        make_lookup: Callable[..., CardLookup],
        ordered_voter: Callable[..., Awaitable[Voter]],
        clock: Clock,
        sent_id: str,
    ) -> None:
        """A talk code is not a public ID, so sending one finds no card."""
        content = make_content()
        voter = await ordered_voter(session, content)

        with pytest.raises(UnknownCardError):
            await record_vote(session, content, make_lookup(content), voter, sent_id, VoteValue.YES, clock.now())

        assert await count_votes(session, voter) == 0

    async def test_a_withdrawn_talk_matches_no_active_card(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        make_lookup: Callable[..., CardLookup],
        ordered_voter: Callable[..., Awaitable[Voter]],
        clock: Clock,
    ) -> None:
        """The lookup knows withdrawn talks, but a vote on one is an unknown card, not a stale one."""
        content = make_content(withdrawn_positions=(0,))
        lookup = make_lookup(content)
        voter = await ordered_voter(session, content)

        with pytest.raises(UnknownCardError):
            await record_vote(
                session, content, lookup, voter, lookup.talks["T-001"].public_id, VoteValue.YES, clock.now()
            )


class TestSuperVotes:
    """The limit on "Can't miss it" votes for talks."""

    async def test_a_sixth_super_vote_raises_with_the_five_picks_and_saves_nothing(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        ordered_voter: Callable[..., Awaitable[Voter]],
        send_vote: Callable[..., Awaitable[DeckState]],
    ) -> None:
        """The error carries the picks so the voter can replace one."""
        content = make_content(talk_count=10)
        voter = await ordered_voter(session, content)
        for number in range(1, 6):
            await send_vote(session, content, voter, f"T-{number:03d}", VoteValue.SUPER)

        with pytest.raises(SuperVotesSpentError) as raised:
            await send_vote(session, content, voter, "T-006", VoteValue.SUPER)

        assert [card.card_id for card in raised.value.picks] == [f"T-{number:03d}" for number in range(1, 6)]
        assert await count_votes(session, voter) == 5
        assert voter.position == 5

    async def test_changing_a_pick_from_super_to_yes_frees_one(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        ordered_voter: Callable[..., Awaitable[Voter]],
        send_vote: Callable[..., Awaitable[DeckState]],
    ) -> None:
        """A freed vote can be spent on the next talk."""
        content = make_content(talk_count=10)
        voter = await ordered_voter(session, content)
        for number in range(1, 6):
            await send_vote(session, content, voter, f"T-{number:03d}", VoteValue.SUPER)
        await send_vote(session, content, voter, "T-001", VoteValue.YES)

        state = await send_vote(session, content, voter, "T-006", VoteValue.SUPER)

        assert state.super_votes_left == 0

    async def test_resending_an_existing_super_vote_at_the_limit_is_accepted(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        ordered_voter: Callable[..., Awaitable[Voter]],
        send_vote: Callable[..., Awaitable[DeckState]],
    ) -> None:
        """A retry of a super vote is not a new one, so it is not refused."""
        content = make_content(talk_count=10)
        voter = await ordered_voter(session, content)
        for number in range(1, 6):
            await send_vote(session, content, voter, f"T-{number:03d}", VoteValue.SUPER)

        state = await send_vote(session, content, voter, "T-005", VoteValue.SUPER)

        assert state.super_votes_left == 0
        assert await count_votes(session, voter) == 5

    async def test_super_on_a_question_never_counts_toward_the_limit(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        ordered_voter: Callable[..., Awaitable[Voter]],
        send_vote: Callable[..., Awaitable[DeckState]],
    ) -> None:
        """A voter with a super yes on a question can still spend all five on talks."""
        content = make_content(talk_count=10, questions=[Question(id="q1", text="Stay for the keynote?")])
        voter = await ordered_voter(session, content)
        await send_vote(session, content, voter, "q1", VoteValue.SUPER)
        for number in range(1, 6):
            state = await send_vote(session, content, voter, f"T-{number:03d}", VoteValue.SUPER)

        assert state.super_votes_left == 0
        with pytest.raises(SuperVotesSpentError):
            await send_vote(session, content, voter, "T-006", VoteValue.SUPER)

    async def test_a_question_super_is_accepted_after_the_five_talk_supers_are_spent(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        ordered_voter: Callable[..., Awaitable[Voter]],
        send_vote: Callable[..., Awaitable[DeckState]],
    ) -> None:
        """The limit is for talks, so a question added during voting can still get a super yes."""
        content = make_content(talk_count=10)
        voter = await ordered_voter(session, content)
        for number in range(1, 6):
            await send_vote(session, content, voter, f"T-{number:03d}", VoteValue.SUPER)
        with_question = make_content(talk_count=10, questions=[Question(id="q1", text="Stay for the keynote?")])

        state = await send_vote(session, with_question, voter, "q1", VoteValue.SUPER)

        assert (await find_vote(session, voter, "q1")).value is VoteValue.SUPER
        assert state.super_votes_left == 0

    async def test_a_super_vote_on_a_withdrawn_talk_is_returned(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        ordered_voter: Callable[..., Awaitable[Voter]],
        send_vote: Callable[..., Awaitable[DeckState]],
    ) -> None:
        """After T-001 is withdrawn, the voter can spend a fifth super vote elsewhere."""
        content = make_content(talk_count=10)
        voter = await ordered_voter(session, content)
        for number in range(1, 6):
            await send_vote(session, content, voter, f"T-{number:03d}", VoteValue.SUPER)
        withdrawn_content = make_content(talk_count=10, withdrawn_positions=(0,))

        state = await send_vote(session, withdrawn_content, voter, "T-006", VoteValue.SUPER)

        assert state.super_votes_left == 0
        assert await count_votes(session, voter) == 6

    async def test_a_voter_back_over_the_limit_gets_no_new_super_vote_and_no_negative_count(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        make_lookup: Callable[..., CardLookup],
        ordered_voter: Callable[..., Awaitable[Voter]],
        send_vote: Callable[..., Awaitable[DeckState]],
        cast_vote: Callable[..., Awaitable[Vote]],
    ) -> None:
        """Six super votes can exist after a withdrawn talk returns. Nothing breaks."""
        content = make_content(talk_count=10)
        voter = await ordered_voter(session, content)
        for number in range(1, 7):
            await cast_vote(session, voter, CardKind.TALK, f"T-{number:03d}", VoteValue.SUPER)
        voter.position = 6

        state = await deck_state(session, content, make_lookup(content), voter)
        with pytest.raises(SuperVotesSpentError) as raised:
            await send_vote(session, content, voter, "T-007", VoteValue.SUPER)
        kept = await send_vote(session, content, voter, "T-003", VoteValue.SUPER)

        assert state.super_votes_left == 0
        assert len(raised.value.picks) == 6
        assert kept.super_votes_left == 0


class TestStoppingPoint:
    """at_stop after a vote."""

    async def test_at_stop_is_true_right_after_the_20th_and_40th_talk_only(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        ordered_voter: Callable[..., Awaitable[Voter]],
        send_vote: Callable[..., Awaitable[DeckState]],
    ) -> None:
        """Every other talk vote returns False."""
        content = make_content(talk_count=45)
        voter = await ordered_voter(session, content)

        stops = [
            number for number in range(1, 41) if (await send_vote(session, content, voter, f"T-{number:03d}")).at_stop
        ]

        assert stops == [20, 40]

    async def test_at_stop_is_false_after_a_question(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        ordered_voter: Callable[..., Awaitable[Voter]],
        send_vote: Callable[..., Awaitable[DeckState]],
    ) -> None:
        """A question added during voting and answered at the 20-talk mark is not a stopping point."""
        content = make_content(talk_count=25)
        voter = await ordered_voter(session, content)
        for number in range(1, 21):
            await send_vote(session, content, voter, f"T-{number:03d}")
        with_question = make_content(talk_count=25, questions=[Question(id="q1", text="Stay for the keynote?")])

        state = await send_vote(session, with_question, voter, "q1")

        assert not state.at_stop

    async def test_at_stop_is_false_when_the_deck_is_finished(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        ordered_voter: Callable[..., Awaitable[Voter]],
        send_vote: Callable[..., Awaitable[DeckState]],
    ) -> None:
        """The 20th talk is the last card, so there is nowhere to stop."""
        content = make_content(talk_count=20)
        voter = await ordered_voter(session, content)
        for number in range(1, 20):
            await send_vote(session, content, voter, f"T-{number:03d}")

        state = await send_vote(session, content, voter, "T-020")

        assert state.finished
        assert not state.at_stop

    async def test_a_retry_of_the_stopping_vote_returns_the_same_state(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        ordered_voter: Callable[..., Awaitable[Voter]],
        send_vote: Callable[..., Awaitable[DeckState]],
    ) -> None:
        """A browser that never saw the answer to the 20th vote still gets the stop."""
        content = make_content(talk_count=25)
        voter = await ordered_voter(session, content)
        for number in range(1, 20):
            await send_vote(session, content, voter, f"T-{number:03d}")
        first = await send_vote(session, content, voter, "T-020")

        retry = await send_vote(session, content, voter, "T-020")

        assert first.at_stop
        assert retry == first

    async def test_changing_an_older_vote_at_the_stopping_count_is_not_a_stop(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        ordered_voter: Callable[..., Awaitable[Voter]],
        send_vote: Callable[..., Awaitable[DeckState]],
    ) -> None:
        """Changing T-005 after the 20th talk is a review edit, not a new stopping point."""
        content = make_content(talk_count=25)
        voter = await ordered_voter(session, content)
        for number in range(1, 21):
            await send_vote(session, content, voter, f"T-{number:03d}")

        state = await send_vote(session, content, voter, "T-005", VoteValue.NO)

        assert not state.at_stop

    async def test_changing_the_newest_vote_to_a_new_value_is_not_a_stop(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        ordered_voter: Callable[..., Awaitable[Voter]],
        send_vote: Callable[..., Awaitable[DeckState]],
    ) -> None:
        """A new value is an edit, not a retry, even on the newest vote."""
        content = make_content(talk_count=25)
        voter = await ordered_voter(session, content)
        for number in range(1, 21):
            await send_vote(session, content, voter, f"T-{number:03d}")

        state = await send_vote(session, content, voter, "T-020", VoteValue.NO)

        assert not state.at_stop

    async def test_resending_an_older_vote_unchanged_is_not_a_stop(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        ordered_voter: Callable[..., Awaitable[Voter]],
        send_vote: Callable[..., Awaitable[DeckState]],
    ) -> None:
        """Only the voter's newest vote can be the retry of a stopping vote."""
        content = make_content(talk_count=25)
        voter = await ordered_voter(session, content)
        for number in range(1, 21):
            await send_vote(session, content, voter, f"T-{number:03d}")

        state = await send_vote(session, content, voter, "T-005", VoteValue.YES)

        assert not state.at_stop


class TestSaveFailure:
    """A failed save leaves the vote and the position as they were."""

    async def test_neither_the_vote_nor_the_position_changes_when_saving_fails(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        ordered_voter: Callable[..., Awaitable[Voter]],
        send_vote: Callable[..., Awaitable[DeckState]],
    ) -> None:
        """The error comes from the insert, after the position was set in memory."""
        content = make_content()
        voter = await ordered_voter(session, content)

        def fail_insert(mapper: Mapper[Any], connection: Connection, target: object) -> None:
            """Fail the way a full disk or a lock timeout would.

            Args:
                mapper: The mapper of the row being inserted.
                connection: The connection the insert would use.
                target: The vote being inserted.

            Raises:
                RuntimeError: Always.
            """
            raise RuntimeError("disk full")

        event.listen(Vote, "before_insert", fail_insert)
        try:
            with pytest.raises(RuntimeError):
                await send_vote(session, content, voter, "T-001")
        finally:
            event.remove(Vote, "before_insert", fail_insert)

        await session.refresh(voter)
        assert await count_votes(session, voter) == 0
        assert voter.position == 0


async def cast_current_cards(
    session: AsyncSession,
    clock: Clock,
    content: Content,
    lookup: CardLookup,
    voter: Voter,
    count: int,
    gap: timedelta,
    value: VoteValue = VoteValue.YES,
) -> None:
    """Vote on the voter's current card again and again, moving the clock between votes.

    Args:
        session: The database session.
        clock: The test clock, advanced by the gap after each vote.
        content: The loaded talks and config.
        lookup: The cards, built once from the content.
        voter: The voter.
        count: How many cards to answer.
        gap: How far to move the clock after each vote.
        value: The vote to cast on each card.
    """
    for _card in range(count):
        card = (await deck_state(session, content, lookup, voter)).card
        assert card is not None
        await record_vote(session, content, lookup, voter, card.public_id, value, clock.now())
        clock.advance(gap)


class TestSpeedFlag:
    """A voter who answers too fast is flagged, and the flag never changes once set."""

    async def test_twenty_fast_votes_flag_the_voter_for_speed(
        self,
        session: AsyncSession,
        clock: Clock,
        make_content: Callable[..., Content],
        make_lookup: Callable[[Content], CardLookup],
        ordered_voter: Callable[..., Awaitable[Voter]],
    ) -> None:
        """Twenty votes half a second apart are too fast to have been read."""
        content = make_content(talk_count=25)
        voter = await ordered_voter(session, content)

        await cast_current_cards(session, clock, content, make_lookup(content), voter, 20, timedelta(seconds=0.5))

        assert voter.flag_reason is FlagReason.SPEED

    async def test_nineteen_fast_votes_do_not_flag_the_voter(
        self,
        session: AsyncSession,
        clock: Clock,
        make_content: Callable[..., Content],
        make_lookup: Callable[[Content], CardLookup],
        ordered_voter: Callable[..., Awaitable[Voter]],
    ) -> None:
        """One card short of the rule."""
        content = make_content(talk_count=25)
        voter = await ordered_voter(session, content)

        await cast_current_cards(session, clock, content, make_lookup(content), voter, 19, timedelta(seconds=0.5))

        assert voter.flag_reason is None

    async def test_exactly_one_second_apart_is_not_flagged(
        self,
        session: AsyncSession,
        clock: Clock,
        make_content: Callable[..., Content],
        make_lookup: Callable[[Content], CardLookup],
        ordered_voter: Callable[..., Awaitable[Voter]],
    ) -> None:
        """The rule is a median under one second."""
        content = make_content(talk_count=25)
        voter = await ordered_voter(session, content)

        await cast_current_cards(session, clock, content, make_lookup(content), voter, 25, timedelta(seconds=1))

        assert voter.flag_reason is None

    async def test_skips_count_as_cards(
        self,
        session: AsyncSession,
        clock: Clock,
        make_content: Callable[..., Content],
        make_lookup: Callable[[Content], CardLookup],
        ordered_voter: Callable[..., Awaitable[Voter]],
    ) -> None:
        """Skipping through the deck is as fast as voting through it."""
        content = make_content(talk_count=25)
        voter = await ordered_voter(session, content)

        await cast_current_cards(
            session, clock, content, make_lookup(content), voter, 20, timedelta(seconds=0.5), VoteValue.SKIP
        )

        assert voter.flag_reason is FlagReason.SPEED

    async def test_questions_count_as_cards(
        self,
        session: AsyncSession,
        clock: Clock,
        make_content: Callable[..., Content],
        make_lookup: Callable[[Content], CardLookup],
        ordered_voter: Callable[..., Awaitable[Voter]],
    ) -> None:
        """Ten talks and ten questions are 20 cards."""
        questions = [Question(id=f"q{number}", text=f"Question {number}?") for number in range(10)]
        content = make_content(talk_count=10, questions=questions)
        voter = await ordered_voter(session, content)

        await cast_current_cards(session, clock, content, make_lookup(content), voter, 20, timedelta(seconds=0.5))

        assert voter.flag_reason is FlagReason.SPEED

    async def test_changing_old_votes_quickly_does_not_flag_the_voter(
        self,
        session: AsyncSession,
        clock: Clock,
        make_content: Callable[..., Content],
        make_lookup: Callable[[Content], CardLookup],
        ordered_voter: Callable[..., Awaitable[Voter]],
        send_vote: Callable[..., Awaitable[DeckState]],
    ) -> None:
        """The gaps are between first votes, so a burst of changes adds none."""
        content = make_content(talk_count=25)
        lookup = make_lookup(content)
        voter = await ordered_voter(session, content)
        await cast_current_cards(session, clock, content, lookup, voter, 19, timedelta(seconds=2))

        for number in range(1, 20):
            clock.advance(timedelta(seconds=0.1))
            await send_vote(session, content, voter, f"T-{number:03d}", VoteValue.NO)
        clock.advance(timedelta(seconds=2))
        await cast_current_cards(session, clock, content, lookup, voter, 1, timedelta(seconds=2))

        assert voter.flag_reason is None

    async def test_an_existing_flag_is_never_replaced(
        self,
        session: AsyncSession,
        clock: Clock,
        make_content: Callable[..., Content],
        make_lookup: Callable[[Content], CardLookup],
        ordered_voter: Callable[..., Awaitable[Voter]],
    ) -> None:
        """A voter flagged shared_ip who later votes too fast keeps shared_ip."""
        content = make_content(talk_count=25)
        voter = await ordered_voter(session, content)
        voter.flag_reason = FlagReason.SHARED_IP

        await cast_current_cards(session, clock, content, make_lookup(content), voter, 20, timedelta(seconds=0.5))

        assert voter.flag_reason is FlagReason.SHARED_IP

    async def test_a_flagged_voter_can_keep_voting(
        self,
        session: AsyncSession,
        clock: Clock,
        make_content: Callable[..., Content],
        make_lookup: Callable[[Content], CardLookup],
        ordered_voter: Callable[..., Awaitable[Voter]],
    ) -> None:
        """Flags change nothing the voter sees."""
        content = make_content(talk_count=25)
        voter = await ordered_voter(session, content)
        lookup = make_lookup(content)
        await cast_current_cards(session, clock, content, lookup, voter, 20, timedelta(seconds=0.5))

        await cast_current_cards(session, clock, content, lookup, voter, 3, timedelta(seconds=0.5))

        assert voter.flag_reason is FlagReason.SPEED
        assert await count_votes(session, voter) == 23
