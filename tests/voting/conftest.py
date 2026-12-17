"""Fixtures for the voting tests that cast votes directly, without the vote service."""

from typing import TYPE_CHECKING

import pytest

from cfp_voting.voting.models import CardKind, Vote, VoteValue

if TYPE_CHECKING:
    from collections.abc import Callable

    from sqlalchemy.orm import Session

    from cfp_voting.voting.models import Voter
    from tests.conftest import Clock


@pytest.fixture
def cast_vote(clock: Clock) -> Callable[..., Vote]:
    """Provide a function that saves one vote row, so tests do not depend on the vote service.

    Args:
        clock: The test clock, used for the vote's times.

    Returns:
        A function taking a session, voter, card_kind, card_id, and value, and returning the saved vote.
    """

    def build(
        session: Session, voter: Voter, card_kind: CardKind, card_id: str, value: VoteValue = VoteValue.YES
    ) -> Vote:
        """Add a vote and flush it.

        Args:
            session: The session to add the vote to.
            voter: The voter casting the vote.
            card_kind: Whether the card is a talk or a question.
            card_id: The talk code or question ID.
            value: The vote value.

        Returns:
            The vote, with its ID filled in.
        """
        vote = Vote(
            voter_id=voter.id,
            card_kind=card_kind,
            card_id=card_id,
            value=value,
            created_at=clock.now(),
            updated_at=clock.now(),
        )
        session.add(vote)
        session.flush()
        return vote

    return build


@pytest.fixture
def pass_talks(cast_vote: Callable[..., Vote]) -> Callable[..., None]:
    """Provide a function that votes on a voter's next talks and moves the position past them.

    Args:
        cast_vote: The function that saves one vote row.

    Returns:
        A function taking a session, voter, count, and value.
    """

    def run(session: Session, voter: Voter, count: int, value: VoteValue = VoteValue.YES) -> None:
        """Vote on the next talks in the voter's order, as the vote service will do.

        Args:
            session: The session to save the votes in.
            voter: The voter, whose card_order must hold only talks to vote on.
            count: How many talks to vote on.
            value: The vote value for each.
        """
        for code in voter.card_order[voter.position : voter.position + count]:
            cast_vote(session, voter, CardKind.TALK, code, value)
        voter.position += count

    return run
