"""Tests for the voter and vote tables."""

from typing import TYPE_CHECKING

import pytest
from sqlalchemy.exc import IntegrityError

from cfp_voting.voting.models import CardKind, Vote, Voter, VoteValue

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from sqlalchemy.ext.asyncio import AsyncSession

    from tests.conftest import Clock


def build_vote(voter: Voter, card_kind: CardKind, card_id: str, value: VoteValue, clock: Clock) -> Vote:
    """Build a vote row stamped with the test clock.

    Args:
        voter: The voter casting the vote.
        card_kind: Whether the card is a talk or a question.
        card_id: The talk code or question ID.
        value: The vote value.
        clock: The test clock.

    Returns:
        An unsaved vote.
    """
    return Vote(
        voter_id=voter.id,
        card_kind=card_kind,
        card_id=card_id,
        value=value,
        created_at=clock.now(),
        updated_at=clock.now(),
    )


class TestVoteConstraints:
    """Database rules on the votes table."""

    async def test_second_vote_for_the_same_voter_and_card_is_rejected(
        self, session: AsyncSession, make_voter: Callable[..., Awaitable[Voter]], clock: Clock
    ) -> None:
        """The database allows one vote per voter per card."""
        voter = await make_voter(session)
        session.add(build_vote(voter, CardKind.TALK, "T-001", VoteValue.YES, clock))
        await session.flush()

        session.add(build_vote(voter, CardKind.TALK, "T-001", VoteValue.NO, clock))

        with pytest.raises(IntegrityError):
            await session.flush()

    async def test_same_card_by_another_voter_or_another_card_by_the_same_voter_is_allowed(
        self, session: AsyncSession, make_voter: Callable[..., Awaitable[Voter]], clock: Clock
    ) -> None:
        """The unique constraint covers the voter, the card kind, and the card together."""
        first_voter = await make_voter(session)
        second_voter = await make_voter(session)

        session.add_all(
            [
                build_vote(first_voter, CardKind.TALK, "T-001", VoteValue.YES, clock),
                build_vote(second_voter, CardKind.TALK, "T-001", VoteValue.YES, clock),
                build_vote(first_voter, CardKind.TALK, "T-002", VoteValue.SKIP, clock),
                build_vote(first_voter, CardKind.QUESTION, "T-001", VoteValue.SUPER, clock),
            ]
        )

        await session.flush()

    async def test_vote_for_an_unknown_voter_is_rejected(self, session: AsyncSession, clock: Clock) -> None:
        """Foreign keys are on, so a vote cannot point at a voter that does not exist."""
        session.add(
            Vote(
                voter_id=999,
                card_kind=CardKind.TALK,
                card_id="T-001",
                value=VoteValue.YES,
                created_at=clock.now(),
                updated_at=clock.now(),
            )
        )

        with pytest.raises(IntegrityError):
            await session.flush()
