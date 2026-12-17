"""Fixtures for the voting tests that cast votes directly, without the vote service."""

from typing import TYPE_CHECKING

import pytest

from cfp_voting.voting.cards import CardLookup
from cfp_voting.voting.models import CardKind, Vote, VoteValue
from cfp_voting.voting.service import record_vote
from tests.voting.web import KEY

if TYPE_CHECKING:
    from collections.abc import Callable

    from sqlalchemy.orm import Session

    from cfp_voting.content.models import Content
    from cfp_voting.voting.models import Voter
    from cfp_voting.voting.service import DeckState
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
def ordered_voter(make_voter: Callable[..., Voter]) -> Callable[[Session, Content], Voter]:
    """Provide a function that saves a voter whose order is every talk in file order.

    Args:
        make_voter: The voter factory.

    Returns:
        A function taking a session and content, and returning the voter at position zero.
    """

    def build(session: Session, content: Content) -> Voter:
        """Save the voter.

        Args:
            session: The session to save the voter in.
            content: The content whose talk codes, withdrawn ones included, become the order.

        Returns:
            The saved voter.
        """
        return make_voter(session, card_order=[talk.code for talk in content.talks])

    return build


@pytest.fixture
def send_vote(clock: Clock, make_lookup: Callable[[Content], CardLookup]) -> Callable[..., DeckState]:
    """Provide a function that votes through the vote service, as the API will.

    Args:
        clock: The test clock, passed to the service as the current time.
        make_lookup: The lookup factory.

    Returns:
        A function taking a session, content, voter, card code, and value, and returning the deck state.
    """

    def run(session: Session, content: Content, voter: Voter, code: str, value: VoteValue = VoteValue.YES) -> DeckState:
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
        return record_vote(session, content, lookup, voter, card.public_id, value, clock.now())

    return run
