"""Fixtures for the voting tests that cast votes directly, without the vote service."""

import json
from contextlib import ExitStack
from typing import TYPE_CHECKING

import pytest
from pydantic import SecretStr
from starlette.testclient import TestClient

from cfp_voting.app import create_app
from cfp_voting.settings import Settings
from cfp_voting.voting.cards import CardLookup
from cfp_voting.voting.models import CardKind, Vote, VoteValue
from cfp_voting.voting.service import record_vote
from tests.voting.web import CLIENT_ADDRESS, KEY, TALK_CODES

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from sqlalchemy import Engine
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


@pytest.fixture
def make_client(
    tmp_path: Path, database_path: Path, engine: Engine, clock: Clock
) -> Iterator[Callable[..., TestClient]]:
    """Provide a function that starts the real app on invented files and returns a test client.

    The client sends requests from a documentation address over HTTPS, so Secure cookies come
    back, and it shares the test clock and the test database.

    Args:
        tmp_path: Pytest's temporary directory, where the data files go.
        database_path: The database file, whose tables the engine fixture already created.
        engine: Held so the tables exist before the app starts.
        clock: The test clock the app reads.

    Yields:
        The factory. Every client it made is closed when the test ends.
    """
    stack = ExitStack()

    def build(
        opens_at: str = "2027-03-01T00:00:00Z",
        closes_at: str = "2027-03-15T00:00:00Z",
        talks: list[dict[str, object]] | None = None,
        questions_toml: str = "",
        raise_server_exceptions: bool = True,
    ) -> TestClient:
        """Write the data files, build the app, and start a client on it.

        Args:
            opens_at: The opening time as text, or an empty string for blank.
            closes_at: The closing time as text, or an empty string for blank.
            talks: The talk entries, or None for eight invented talks coded ZQ-001 and up.
            questions_toml: Extra TOML, normally [[questions]] tables, added to the config.
            raise_server_exceptions: Whether an unhandled error in the app fails the test.

        Returns:
            A started client for the app.
        """
        entries = talks or [
            {"code": code, "title": f"Invented Talk {number}", "description": f"About topic {number}."}
            for number, code in enumerate(TALK_CODES, start=1)
        ]
        talks_path = tmp_path / "talks.json"
        talks_path.write_text(json.dumps(entries), encoding="utf-8")
        config_path = tmp_path / "config.toml"
        config_path.write_text(
            f'opens_at = "{opens_at}"\ncloses_at = "{closes_at}"\n{questions_toml}', encoding="utf-8"
        )

        settings = Settings(
            ip_hash_key=SecretStr(KEY),
            dashboard_password=SecretStr("not-a-real-password"),
            database_path=database_path,
            talks_path=talks_path,
            config_path=config_path,
        )
        client = TestClient(
            create_app(settings, clock.now),
            base_url="https://testserver",
            client=CLIENT_ADDRESS,
            raise_server_exceptions=raise_server_exceptions,
            follow_redirects=False,
        )
        return stack.enter_context(client)

    yield build
    stack.close()
