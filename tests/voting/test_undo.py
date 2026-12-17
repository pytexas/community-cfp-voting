"""Tests for undoing the newest vote."""

from datetime import timedelta
from typing import TYPE_CHECKING

from sqlalchemy import func, select

from cfp_voting.content.models import Question
from cfp_voting.voting.models import CardKind, Vote, Voter, VoteValue
from cfp_voting.voting.service import undo_last_vote

if TYPE_CHECKING:
    from collections.abc import Callable

    from sqlalchemy.orm import Session

    from cfp_voting.content.models import Content
    from cfp_voting.voting.cards import CardLookup
    from cfp_voting.voting.service import DeckState
    from tests.conftest import Clock


def undo(session: Session, content: Content, make_lookup: Callable[..., CardLookup], voter: Voter) -> DeckState:
    """Undo the voter's newest vote.

    Args:
        session: The database session.
        content: The loaded talks and config.
        make_lookup: The lookup factory.
        voter: The voter.

    Returns:
        The deck state after the undo.
    """
    return undo_last_vote(session, content, make_lookup(content), voter)


def count_votes(session: Session, voter: Voter) -> int:
    """Count the voter's saved votes.

    Args:
        session: The database session.
        voter: The voter.

    Returns:
        The number of vote rows for the voter.
    """
    return session.scalar(select(func.count()).select_from(Vote).where(Vote.voter_id == voter.id)) or 0


class TestUndoLastVote:
    """Undo removes the newest vote and brings its card back."""

    def test_undo_removes_the_newest_vote_and_brings_that_talk_back(
        self,
        session: Session,
        make_content: Callable[..., Content],
        make_lookup: Callable[..., CardLookup],
        ordered_voter: Callable[..., Voter],
        send_vote: Callable[..., DeckState],
    ) -> None:
        """The talk is the current card again, and the position points at it."""
        content = make_content()
        voter = ordered_voter(session, content)
        send_vote(session, content, voter, "T-001")
        send_vote(session, content, voter, "T-002")

        state = undo(session, content, make_lookup, voter)

        assert state.card is not None
        assert state.card.card_id == "T-002"
        assert state.seen_count == 1
        assert voter.position == 1
        assert count_votes(session, voter) == 1

    def test_undo_of_a_skip_works(
        self,
        session: Session,
        make_content: Callable[..., Content],
        make_lookup: Callable[..., CardLookup],
        ordered_voter: Callable[..., Voter],
        send_vote: Callable[..., DeckState],
    ) -> None:
        """A skip is a vote like the others."""
        content = make_content()
        voter = ordered_voter(session, content)
        send_vote(session, content, voter, "T-001", VoteValue.SKIP)

        state = undo(session, content, make_lookup, voter)

        assert state.card is not None
        assert state.card.card_id == "T-001"
        assert not state.can_undo

    def test_undo_of_a_question_works_and_leaves_the_position_alone(
        self,
        session: Session,
        make_content: Callable[..., Content],
        make_lookup: Callable[..., CardLookup],
        ordered_voter: Callable[..., Voter],
        send_vote: Callable[..., DeckState],
    ) -> None:
        """The question is the current card again, ahead of the next talk."""
        content = make_content(questions=[Question(id="q1", text="Stay for the keynote?", after=1)])
        voter = ordered_voter(session, content)
        send_vote(session, content, voter, "T-001")
        send_vote(session, content, voter, "q1")

        state = undo(session, content, make_lookup, voter)

        assert state.card is not None
        assert state.card.card_id == "q1"
        assert voter.position == 1

    def test_undo_can_be_repeated_back_to_the_first_card_and_then_changes_nothing(
        self,
        session: Session,
        make_content: Callable[..., Content],
        make_lookup: Callable[..., CardLookup],
        ordered_voter: Callable[..., Voter],
        send_vote: Callable[..., DeckState],
    ) -> None:
        """Undoing with no votes left is a no-op that still returns the state."""
        content = make_content()
        voter = ordered_voter(session, content)
        send_vote(session, content, voter, "T-001")
        send_vote(session, content, voter, "T-002")

        undo(session, content, make_lookup, voter)
        undo(session, content, make_lookup, voter)
        first_card = undo(session, content, make_lookup, voter)
        again = undo(session, content, make_lookup, voter)

        assert first_card.card is not None
        assert first_card.card.card_id == "T-001"
        assert again == first_card
        assert voter.position == 0
        assert count_votes(session, voter) == 0

    def test_a_vote_changed_later_does_not_become_the_newest(
        self,
        session: Session,
        clock: Clock,
        make_content: Callable[..., Content],
        make_lookup: Callable[..., CardLookup],
        ordered_voter: Callable[..., Voter],
        send_vote: Callable[..., DeckState],
    ) -> None:
        """Newest means first cast, so changing T-001 on the review page leaves T-002 newest."""
        content = make_content()
        voter = ordered_voter(session, content)
        send_vote(session, content, voter, "T-001", VoteValue.YES)
        clock.advance(timedelta(minutes=1))
        send_vote(session, content, voter, "T-002", VoteValue.YES)
        clock.advance(timedelta(minutes=1))
        send_vote(session, content, voter, "T-001", VoteValue.NO)

        state = undo(session, content, make_lookup, voter)

        assert state.card is not None
        assert state.card.card_id == "T-002"

    def test_undo_passes_over_votes_on_withdrawn_talks_and_points_at_the_talk(
        self,
        session: Session,
        make_content: Callable[..., Content],
        make_lookup: Callable[..., CardLookup],
        ordered_voter: Callable[..., Voter],
        send_vote: Callable[..., DeckState],
    ) -> None:
        """T-003 was voted on last, then withdrawn, so undo brings back T-002 and leaves T-003's vote alone."""
        content = make_content(talk_count=4)
        voter = ordered_voter(session, content)
        for number in range(1, 4):
            send_vote(session, content, voter, f"T-{number:03d}")
        withdrawn_content = make_content(talk_count=4, withdrawn_positions=(2,))

        state = undo(session, withdrawn_content, make_lookup, voter)

        assert state.card is not None
        assert state.card.card_id == "T-002"
        assert voter.position == 1
        assert count_votes(session, voter) == 2

    def test_a_returned_talk_with_a_vote_is_stepped_over_and_the_voter_moves_on(
        self,
        session: Session,
        make_content: Callable[..., Content],
        make_lookup: Callable[..., CardLookup],
        ordered_voter: Callable[..., Voter],
        send_vote: Callable[..., DeckState],
    ) -> None:
        """T-002 keeps its vote while withdrawn, undo goes past it, and it returns. The voter is not stuck."""
        content = make_content(talk_count=5)
        voter = ordered_voter(session, content)
        for number in range(1, 4):
            send_vote(session, content, voter, f"T-{number:03d}")
        withdrawn_content = make_content(talk_count=5, withdrawn_positions=(1,))
        undo(session, withdrawn_content, make_lookup, voter)
        undo(session, withdrawn_content, make_lookup, voter)

        after_first_vote = send_vote(session, content, voter, "T-001")
        after_third_vote = send_vote(session, content, voter, "T-003")

        assert after_first_vote.card is not None
        assert after_first_vote.card.card_id == "T-003"
        assert after_first_vote.seen_count == 2
        assert after_third_vote.card is not None
        assert after_third_vote.card.card_id == "T-004"
        assert voter.position == 3

    def test_undo_after_the_talk_returned_still_brings_its_own_vote_back(
        self,
        session: Session,
        make_content: Callable[..., Content],
        make_lookup: Callable[..., CardLookup],
        ordered_voter: Callable[..., Voter],
        send_vote: Callable[..., DeckState],
    ) -> None:
        """Undoing the returned talk's vote does not skip the unvoted talk before it, and the returned talk follows."""
        content = make_content(talk_count=5)
        voter = ordered_voter(session, content)
        for number in range(1, 4):
            send_vote(session, content, voter, f"T-{number:03d}")
        withdrawn_content = make_content(talk_count=5, withdrawn_positions=(1,))
        undo(session, withdrawn_content, make_lookup, voter)
        undo(session, withdrawn_content, make_lookup, voter)
        send_vote(session, content, voter, "T-001")
        send_vote(session, content, voter, "T-003")

        undo(session, content, make_lookup, voter)
        undo(session, content, make_lookup, voter)
        state = undo(session, content, make_lookup, voter)
        after_revote = send_vote(session, content, voter, "T-001")

        assert state.card is not None
        assert state.card.card_id == "T-001"
        assert voter.position == 1
        assert after_revote.card is not None
        assert after_revote.card.card_id == "T-002"
        assert count_votes(session, voter) == 1

    def test_undo_of_a_super_vote_returns_it(
        self,
        session: Session,
        make_content: Callable[..., Content],
        make_lookup: Callable[..., CardLookup],
        ordered_voter: Callable[..., Voter],
        send_vote: Callable[..., DeckState],
    ) -> None:
        """The voter has all five again."""
        content = make_content()
        voter = ordered_voter(session, content)
        send_vote(session, content, voter, "T-001", VoteValue.SUPER)

        state = undo(session, content, make_lookup, voter)

        assert state.super_votes_left == 5

    def test_can_undo_is_false_when_only_withdrawn_or_removed_votes_remain(
        self,
        session: Session,
        make_content: Callable[..., Content],
        make_lookup: Callable[..., CardLookup],
        ordered_voter: Callable[..., Voter],
        cast_vote: Callable[..., Vote],
    ) -> None:
        """Undo has nothing it could remove, and says so."""
        content = make_content(talk_count=3, withdrawn_positions=(0,))
        voter = ordered_voter(session, content)
        cast_vote(session, voter, CardKind.TALK, "T-001")
        cast_vote(session, voter, CardKind.QUESTION, "removed-question")

        state = undo(session, content, make_lookup, voter)

        assert not state.can_undo
        assert count_votes(session, voter) == 2
