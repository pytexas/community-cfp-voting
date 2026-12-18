"""Fixtures for the voting tests that cast votes directly, without the vote service."""

from typing import TYPE_CHECKING

import pytest

from cfp_voting.voting.cards import CardLookup
from cfp_voting.voting.models import CardKind, VoteValue
from cfp_voting.voting.service import record_vote
from tests.voting.web import KEY

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from sqlalchemy.ext.asyncio import AsyncSession

    from cfp_voting.content.models import Content
    from cfp_voting.voting.models import Vote, Voter
    from cfp_voting.voting.service import DeckState
    from tests.conftest import Clock


@pytest.fixture
def pass_talks(cast_vote: Callable[..., Awaitable[Vote]]) -> Callable[..., Awaitable[None]]:
    """Provide a function that votes on a voter's next talks and moves the position past them.

    Args:
        cast_vote: The function that saves one vote row.

    Returns:
        A function taking a session, voter, count, and value.
    """

    async def run(session: AsyncSession, voter: Voter, count: int, value: VoteValue = VoteValue.YES) -> None:
        """Vote on the next talks in the voter's order, as the vote service will do.

        Args:
            session: The session to save the votes in.
            voter: The voter, whose card_order must hold only talks to vote on.
            count: How many talks to vote on.
            value: The vote value for each.
        """
        for code in voter.card_order[voter.position : voter.position + count]:
            await cast_vote(session, voter, CardKind.TALK, code, value)
        voter.position += count

    return run


@pytest.fixture
def make_lookup() -> Callable[[Content], CardLookup]:
    """Provide a function that builds a card lookup with the tests' secret key.

    Returns:
        A function taking content and returning its CardLookup.
    """

    def build(content: Content) -> CardLookup:
        """Build the lookup.

        Args:
            content: The loaded talks and config.

        Returns:
            The cards in the content.
        """
        return CardLookup(content, KEY)

    return build


@pytest.fixture
def ordered_voter(make_voter: Callable[..., Awaitable[Voter]]) -> Callable[[AsyncSession, Content], Awaitable[Voter]]:
    """Provide a function that saves a voter whose order is every talk in file order.

    Args:
        make_voter: The voter factory.

    Returns:
        A function taking a session and content, and returning the voter at position zero.
    """

    async def build(session: AsyncSession, content: Content) -> Voter:
        """Save the voter.

        Args:
            session: The session to save the voter in.
            content: The content whose talk codes, withdrawn ones included, become the order.

        Returns:
            The saved voter.
        """
        return await make_voter(session, card_order=[talk.code for talk in content.talks])

    return build


@pytest.fixture
def send_vote(clock: Clock, make_lookup: Callable[[Content], CardLookup]) -> Callable[..., Awaitable[DeckState]]:
    """Provide a function that votes through the vote service, as the API will.

    Args:
        clock: The test clock, passed to the service as the current time.
        make_lookup: The lookup factory.

    Returns:
        A function taking a session, content, voter, card code, and value, and returning the deck state.
    """

    async def run(
        session: AsyncSession, content: Content, voter: Voter, code: str, value: VoteValue = VoteValue.YES
    ) -> DeckState:
        """Vote on a card named by its talk code or question ID, sending the public ID the service expects.

        Args:
            session: The database session.
            content: The loaded talks and config.
            voter: The voter casting the vote.
            code: The talk code or question ID of the card.
            value: The vote value.

        Returns:
            The deck state the service returned.
        """
        lookup = make_lookup(content)
        card = lookup.talks[code] if code in lookup.talks else lookup.questions[code]
        return await record_vote(session, content, lookup, voter, card.public_id, value, clock.now())

    return run
