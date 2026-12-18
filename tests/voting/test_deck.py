"""Tests for choosing the next card, the deck state, and public card IDs."""

import random
from typing import TYPE_CHECKING

from cfp_voting.content.models import Question
from cfp_voting.voting.cards import CardLookup, public_card_id
from cfp_voting.voting.models import CardKind, Vote, Voter, VoteValue
from cfp_voting.voting.service import DeckState, deck_state, find_voter, start_voter

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from sqlalchemy.ext.asyncio import AsyncSession

    from cfp_voting.content.models import Content
    from tests.conftest import Clock

KEY = "k" * 32


async def ordered_voter(session: AsyncSession, make_voter: Callable[..., Awaitable[Voter]], content: Content) -> Voter:
    """Save a voter whose order is every talk in file order, withdrawn ones included.

    Args:
        session: The session to save the voter in.
        make_voter: The voter factory.
        content: The content whose talk codes become the order.

    Returns:
        The saved voter at position zero.
    """
    return await make_voter(session, card_order=[talk.code for talk in content.talks])


async def state_of(
    session: AsyncSession, content: Content, voter: Voter, just_voted: CardKind | None = None
) -> DeckState:
    """Read the deck state with a lookup built from the content.

    Args:
        session: The database session.
        content: The loaded talks and config.
        voter: The voter to read.
        just_voted: The kind of card the voter just voted on, if any.

    Returns:
        The voter's deck state.
    """
    return await deck_state(session, content, CardLookup(content, KEY), voter, just_voted)


class TestNextTalk:
    """Which talk comes next, and how withdrawn talks are passed over."""

    async def test_first_card_of_a_new_voter_is_the_first_talk_in_their_order(
        self, session: AsyncSession, make_content: Callable[..., Content], make_voter: Callable[..., Awaitable[Voter]]
    ) -> None:
        """A voter with no votes sees the talk at the front of their order."""
        content = make_content()
        voter = await make_voter(session, card_order=["T-003", "T-001", "T-002"])

        state = await state_of(session, content, voter)

        assert state.card is not None
        assert state.card.kind is CardKind.TALK
        assert state.card.card_id == "T-003"
        assert state.card.title == "Invented Talk 3"
        assert state.seen_count == 0
        assert not state.finished

    async def test_withdrawn_talks_are_skipped_without_changing_the_position(
        self, session: AsyncSession, make_content: Callable[..., Content], make_voter: Callable[..., Awaitable[Voter]]
    ) -> None:
        """The deck steps over a withdrawn talk when reading, and the saved position stays put."""
        content = make_content(talk_count=3, withdrawn_positions=(1,))
        voter = await make_voter(session, card_order=["T-001", "T-002", "T-003"], position=1)

        state = await state_of(session, content, voter)

        assert state.card is not None
        assert state.card.card_id == "T-003"
        assert voter.position == 1

    async def test_codes_no_longer_in_talks_json_are_skipped(
        self, session: AsyncSession, make_content: Callable[..., Content], make_voter: Callable[..., Awaitable[Voter]]
    ) -> None:
        """A code that was removed from the file is stepped over like a withdrawn talk."""
        content = make_content(talk_count=2)
        voter = await make_voter(session, card_order=["T-099", "T-001", "T-002"])

        state = await state_of(session, content, voter)

        assert state.card is not None
        assert state.card.card_id == "T-001"
        assert voter.position == 0

    async def test_deck_with_every_talk_done_has_no_card(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        make_voter: Callable[..., Awaitable[Voter]],
        pass_talks: Callable[..., Awaitable[None]],
    ) -> None:
        """Nothing left means no card and a finished deck."""
        content = make_content(talk_count=3)
        voter = await ordered_voter(session, make_voter, content)
        await pass_talks(session, voter, 3)

        state = await state_of(session, content, voter)

        assert state.card is None
        assert state.finished

    async def test_finished_voter_gets_a_late_addition_as_their_next_card(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        pass_talks: Callable[..., Awaitable[None]],
        clock: Clock,
    ) -> None:
        """A talk added after the voter finished is their next card on their next visit."""
        voter, token = await start_voter(session, make_content(talk_count=3), clock.now(), random.Random(1), ip_hash="")
        await pass_talks(session, voter, 3)
        later_content = make_content(talk_count=4)

        found = await find_voter(session, later_content, token, clock.now())
        assert found is not None
        state = await state_of(session, later_content, found)

        assert state.card is not None
        assert state.card.card_id == "T-004"
        assert not state.finished


class TestQuestions:
    """When a question is due, and where it goes."""

    async def test_question_appears_after_the_tenth_talk_is_voted_on_or_skipped_and_not_before(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        make_voter: Callable[..., Awaitable[Voter]],
        pass_talks: Callable[..., Awaitable[None]],
    ) -> None:
        """Skips count as passed, and the question waits for exactly ten."""
        content = make_content(talk_count=12, questions=[Question(id="q1", text="Ready?", after=10)])
        voter = await ordered_voter(session, make_voter, content)

        await pass_talks(session, voter, 9)
        before = await state_of(session, content, voter)
        await pass_talks(session, voter, 1, VoteValue.SKIP)
        after = await state_of(session, content, voter)

        assert before.card is not None
        assert before.card.kind is CardKind.TALK
        assert before.seen_count == 9
        assert after.card is not None
        assert after.card.kind is CardKind.QUESTION
        assert after.card.card_id == "q1"
        assert after.seen_count == 10

    async def test_votes_on_withdrawn_talks_and_on_questions_do_not_count_as_passed(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        make_voter: Callable[..., Awaitable[Voter]],
        cast_vote: Callable[..., Awaitable[Vote]],
    ) -> None:
        """Only votes and skips on active talks move a question closer."""
        questions = [Question(id="q1", text="First?", after=0), Question(id="q2", text="Second?", after=1)]
        content = make_content(talk_count=3, withdrawn_positions=(2,), questions=questions)
        voter = await ordered_voter(session, make_voter, content)
        await cast_vote(session, voter, CardKind.QUESTION, "q1")
        await cast_vote(session, voter, CardKind.TALK, "T-003")

        state = await state_of(session, content, voter)

        assert state.card is not None
        assert state.card.card_id == "T-001"
        assert state.seen_count == 0

    async def test_two_questions_due_together_appear_in_file_order(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        make_voter: Callable[..., Awaitable[Voter]],
        cast_vote: Callable[..., Awaitable[Vote]],
        pass_talks: Callable[..., Awaitable[None]],
    ) -> None:
        """File order decides, not the size of after."""
        questions = [Question(id="late", text="Late?", after=3), Question(id="early", text="Early?", after=1)]
        content = make_content(talk_count=6, questions=questions)
        voter = await ordered_voter(session, make_voter, content)
        await pass_talks(session, voter, 3)

        first = await state_of(session, content, voter)
        assert first.card is not None
        await cast_vote(session, voter, CardKind.QUESTION, first.card.card_id)
        second = await state_of(session, content, voter)

        assert first.card.card_id == "late"
        assert second.card is not None
        assert second.card.card_id == "early"

    async def test_question_with_after_zero_comes_first(
        self, session: AsyncSession, make_content: Callable[..., Content], make_voter: Callable[..., Awaitable[Voter]]
    ) -> None:
        """A new voter sees the question before any talk."""
        content = make_content(questions=[Question(id="q1", text="Welcome?", after=0)])
        voter = await ordered_voter(session, make_voter, content)

        state = await state_of(session, content, voter)

        assert state.card is not None
        assert state.card.card_id == "q1"
        assert state.card.kind is CardKind.QUESTION

    async def test_question_added_later_appears_next_for_a_voter_already_past_it(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        make_voter: Callable[..., Awaitable[Voter]],
        pass_talks: Callable[..., Awaitable[None]],
    ) -> None:
        """A voter who passed 12 talks sees a new after=5 question before their next talk."""
        content = make_content(talk_count=20, questions=[Question(id="added", text="New?", after=5)])
        voter = await ordered_voter(session, make_voter, content)
        await pass_talks(session, voter, 12)

        state = await state_of(session, content, voter)

        assert state.card is not None
        assert state.card.card_id == "added"

    async def test_question_with_after_beyond_the_talk_count_appears_after_the_last_talk(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        make_voter: Callable[..., Awaitable[Voter]],
        pass_talks: Callable[..., Awaitable[None]],
    ) -> None:
        """A question that can never be due is shown once no talk is left."""
        content = make_content(talk_count=3, questions=[Question(id="far", text="Far?", after=10)])
        voter = await ordered_voter(session, make_voter, content)

        await pass_talks(session, voter, 2)
        before = await state_of(session, content, voter)
        await pass_talks(session, voter, 1)
        after = await state_of(session, content, voter)

        assert before.card is not None
        assert before.card.kind is CardKind.TALK
        assert after.card is not None
        assert after.card.card_id == "far"
        assert not after.finished

    async def test_deck_with_every_talk_and_question_done_has_no_card(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        make_voter: Callable[..., Awaitable[Voter]],
        cast_vote: Callable[..., Awaitable[Vote]],
        pass_talks: Callable[..., Awaitable[None]],
    ) -> None:
        """A voter who answered the leftover question is finished."""
        content = make_content(talk_count=2, questions=[Question(id="far", text="Far?", after=10)])
        voter = await ordered_voter(session, make_voter, content)
        await pass_talks(session, voter, 2)
        await cast_vote(session, voter, CardKind.QUESTION, "far", VoteValue.SUPER)

        state = await state_of(session, content, voter)

        assert state.card is None
        assert state.finished


class TestDeckCounts:
    """The counts and flags that come with the card."""

    async def test_super_votes_left_counts_only_super_votes_on_active_talks(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        make_voter: Callable[..., Awaitable[Voter]],
        cast_vote: Callable[..., Awaitable[Vote]],
    ) -> None:
        """Withdrawn talks return their super votes, and questions never use one up."""
        questions = [Question(id="q1", text="Sure?", after=0)]
        content = make_content(talk_count=5, withdrawn_positions=(2,), questions=questions)
        voter = await ordered_voter(session, make_voter, content)
        await cast_vote(session, voter, CardKind.TALK, "T-001", VoteValue.SUPER)
        await cast_vote(session, voter, CardKind.TALK, "T-002", VoteValue.SUPER)
        await cast_vote(session, voter, CardKind.TALK, "T-003", VoteValue.SUPER)
        await cast_vote(session, voter, CardKind.TALK, "T-004", VoteValue.YES)
        await cast_vote(session, voter, CardKind.QUESTION, "q1", VoteValue.SUPER)

        state = await state_of(session, content, voter)

        assert state.super_votes_left == 3

    async def test_can_undo_is_true_only_when_a_vote_on_a_card_in_the_deck_exists(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        make_voter: Callable[..., Awaitable[Voter]],
        cast_vote: Callable[..., Awaitable[Vote]],
    ) -> None:
        """A vote on a withdrawn talk cannot be undone, so it does not enable undo."""
        content = make_content(talk_count=3, withdrawn_positions=(2,))
        voter = await ordered_voter(session, make_voter, content)
        assert not (await state_of(session, content, voter)).can_undo

        await cast_vote(session, voter, CardKind.TALK, "T-003")
        assert not (await state_of(session, content, voter)).can_undo

        await cast_vote(session, voter, CardKind.TALK, "T-001", VoteValue.SKIP)
        assert (await state_of(session, content, voter)).can_undo


class TestStoppingPoint:
    """at_stop is true right after every stop_every-th talk."""

    async def test_true_right_after_the_20th_and_40th_talk(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        make_voter: Callable[..., Awaitable[Voter]],
        pass_talks: Callable[..., Awaitable[None]],
    ) -> None:
        """Both stopping points show, and the talks between them do not."""
        content = make_content(talk_count=45)
        voter = await ordered_voter(session, make_voter, content)

        await pass_talks(session, voter, 19)
        at_19 = await state_of(session, content, voter, CardKind.TALK)
        await pass_talks(session, voter, 1)
        at_20 = await state_of(session, content, voter, CardKind.TALK)
        await pass_talks(session, voter, 1)
        at_21 = await state_of(session, content, voter, CardKind.TALK)
        await pass_talks(session, voter, 19)
        at_40 = await state_of(session, content, voter, CardKind.TALK)

        assert [at_19.at_stop, at_20.at_stop, at_21.at_stop, at_40.at_stop] == [False, True, False, True]

    async def test_false_after_a_question_even_at_a_multiple_of_twenty(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        make_voter: Callable[..., Awaitable[Voter]],
        pass_talks: Callable[..., Awaitable[None]],
    ) -> None:
        """Questions do not count toward stopping points."""
        questions = [Question(id="q1", text="Sure?", after=5)]
        content = make_content(talk_count=45, questions=questions)
        voter = await ordered_voter(session, make_voter, content)
        await pass_talks(session, voter, 20)

        state = await state_of(session, content, voter, CardKind.QUESTION)

        assert not state.at_stop

    async def test_false_when_the_card_just_voted_on_is_not_given(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        make_voter: Callable[..., Awaitable[Voter]],
        pass_talks: Callable[..., Awaitable[None]],
    ) -> None:
        """A plain page load is not a stopping point."""
        content = make_content(talk_count=45)
        voter = await ordered_voter(session, make_voter, content)
        await pass_talks(session, voter, 20)

        assert not (await state_of(session, content, voter)).at_stop

    async def test_false_when_the_deck_is_finished(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        make_voter: Callable[..., Awaitable[Voter]],
        pass_talks: Callable[..., Awaitable[None]],
    ) -> None:
        """The last talk ends the deck, so the thank-you page replaces the stopping point."""
        content = make_content(talk_count=20)
        voter = await ordered_voter(session, make_voter, content)
        await pass_talks(session, voter, 20)

        state = await state_of(session, content, voter, CardKind.TALK)

        assert state.finished
        assert not state.at_stop


class TestPublicCardIds:
    """What a voter's browser sees in place of a talk code."""

    def test_talk_id_does_not_contain_its_code_and_is_stable(self) -> None:
        """The ID is t- plus 16 hex characters, the same on every call."""
        first = public_card_id(CardKind.TALK, "T-001", KEY)

        assert first == public_card_id(CardKind.TALK, "T-001", KEY)
        assert first.startswith("t-")
        assert len(first) == 18
        assert "T-001" not in first

    def test_talk_ids_depend_on_the_key_and_the_code(self) -> None:
        """Without the key, a code cannot be turned into its ID, so guessing codes finds nothing."""
        assert public_card_id(CardKind.TALK, "T-001", KEY) != public_card_id(CardKind.TALK, "T-001", "j" * 32)
        assert public_card_id(CardKind.TALK, "T-001", KEY) != public_card_id(CardKind.TALK, "T-002", KEY)

    def test_question_id_is_q_plus_its_id(self) -> None:
        """Questions are not secret, so their ID is shown as it is."""
        assert public_card_id(CardKind.QUESTION, "first-timer", KEY) == "q-first-timer"

    def test_every_public_id_maps_back_to_its_card(self, make_content: Callable[..., Content]) -> None:
        """The lookup resolves talks, withdrawn ones included, and questions."""
        content = make_content(
            talk_count=30, withdrawn_positions=(4,), questions=[Question(id="q1", text="Sure?", after=0)]
        )
        lookup = CardLookup(content, KEY)

        assert len(lookup.by_public_id) == 31
        for talk in content.talks:
            card = lookup.by_public_id[public_card_id(CardKind.TALK, talk.code, KEY)]
            assert card.kind is CardKind.TALK
            assert card.card_id == talk.code
            assert card.public_id == public_card_id(CardKind.TALK, talk.code, KEY)
        assert lookup.by_public_id["q-q1"].card_id == "q1"
