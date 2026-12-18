"""Shared fixtures: a temporary database, content, voters, and a settable clock."""

import asyncio
import hashlib
import inspect
import threading
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from itertools import count
from typing import TYPE_CHECKING

import pytest
from pydantic import SecretStr
from sqlalchemy.orm import Session, sessionmaker
from starlette.testclient import TestClient

from cfp_voting.app import create_app
from cfp_voting.content.models import Content, Question, Talk, VotingConfig
from cfp_voting.database import Base, Database, create_database_engine
from cfp_voting.settings import Settings
from cfp_voting.voting.models import CardKind, FlagReason, Vote, Voter, VoteValue
from tests.voting.web import CLIENT_ADDRESS, DASHBOARD_PASSWORD, KEY, write_data_files

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Coroutine, Iterator, Mapping, Sequence
    from pathlib import Path

    from sqlalchemy import Engine
    from sqlalchemy.ext.asyncio import AsyncSession

START_TIME = datetime(2027, 3, 1, 15, 0, tzinfo=UTC)


class Clock:
    """A clock that tests set and advance by hand.

    Attributes:
        current: The time returned by now().
    """

    def __init__(self, start: datetime) -> None:
        """Start the clock.

        Args:
            start: The first time the clock reports, with a UTC offset.
        """
        self.current = start

    def now(self) -> datetime:
        """Read the clock.

        Returns:
            The current test time.
        """
        return self.current

    def advance(self, amount: timedelta) -> None:
        """Move the clock forward.

        Args:
            amount: How far to move it.
        """
        self.current += amount


@pytest.fixture
def clock() -> Clock:
    """Provide a clock that starts at a fixed moment.

    Returns:
        A clock set to START_TIME.
    """
    return Clock(START_TIME)


@pytest.fixture
def database_path(tmp_path: Path) -> Path:
    """Provide the path of a database file for one test.

    A file is needed because an in-memory database does not show lock errors.

    Args:
        tmp_path: Pytest's temporary directory for this test.

    Returns:
        A path inside the temporary directory.
    """
    return tmp_path / "votes.sqlite3"


@pytest.fixture
def engine(database_path: Path) -> Iterator[Engine]:
    """Provide an engine on a temporary file database with every table created.

    Args:
        database_path: Where the database file goes.

    Yields:
        The engine, which is disposed when the test ends.
    """
    database_engine = create_database_engine(database_path)
    Base.metadata.create_all(database_engine)
    yield database_engine
    database_engine.dispose()


@pytest.fixture
def session_factory(engine: Engine) -> sessionmaker[Session]:
    """Provide a factory for sessions on the temporary database.

    Args:
        engine: The temporary database's engine.

    Returns:
        A session factory bound to the engine.
    """
    return sessionmaker(bind=engine)


class LoopThread:
    """An event loop in its own thread for the whole test run, so async tests never share a thread with Playwright.

    Playwright's sync API keeps an event loop running in the thread of the test that used it, and a second
    loop cannot run there. Each async test, and the async work of its fixtures, runs on this loop instead.
    """

    def __init__(self) -> None:
        """Start the thread and wait until its loop is running."""
        self.loop = asyncio.new_event_loop()
        started = threading.Event()
        self.loop.call_soon(started.set)
        self.thread = threading.Thread(target=self.loop.run_forever, name="async-tests", daemon=True)
        self.thread.start()
        started.wait()

    def run[T](self, work: Coroutine[object, object, T]) -> T:
        """Run a coroutine on the loop and wait for its result.

        Args:
            work: The coroutine.

        Returns:
            What the coroutine returned.
        """
        return asyncio.run_coroutine_threadsafe(work, self.loop).result()

    def stop(self) -> None:
        """Stop the loop and end the thread."""
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join()
        self.loop.close()


@pytest.fixture(scope="session", autouse=True)
def loop_thread() -> Iterator[LoopThread]:
    """Provide the event loop thread that async tests run on.

    Yields:
        The loop thread, which stops when the test run ends.
    """
    thread = LoopThread()
    yield thread
    thread.stop()


@pytest.hookimpl(tryfirst=True)
def pytest_pyfunc_call(pyfuncitem: pytest.Function) -> bool | None:
    """Run a test that is an async function on the loop thread.

    Args:
        pyfuncitem: The test.

    Returns:
        True when the test was an async function and has run, else None so pytest calls it as usual.
    """
    if not inspect.iscoroutinefunction(pyfuncitem.obj):
        return None
    loop_thread = pyfuncitem.funcargs["loop_thread"]
    assert isinstance(loop_thread, LoopThread)
    arguments = {name: pyfuncitem.funcargs[name] for name in pyfuncitem._fixtureinfo.argnames}  # noqa: SLF001  (pytest's own list of the test's arguments)
    loop_thread.run(pyfuncitem.obj(**arguments))
    return True


@pytest.fixture
def database(engine: Engine, database_path: Path, loop_thread: LoopThread) -> Iterator[Database]:
    """Provide the app's async database on the temporary file.

    Args:
        engine: Held so the tables exist before the first query.
        database_path: Where the database file is.
        loop_thread: The loop the async tests run on.

    Yields:
        The database, whose connections close when the test ends.
    """
    app_database = Database(database_path)
    yield app_database
    loop_thread.run(app_database.dispose())


@pytest.fixture
def session(database: Database, loop_thread: LoopThread) -> Iterator[AsyncSession]:
    """Provide one open write session on the temporary database, for tests that call the services.

    Args:
        database: The async database.
        loop_thread: The loop the async tests run on.

    Yields:
        The session, which is closed when the test ends. It is never committed unless the test does it.
    """
    open_session = database.write_session()
    yield open_session
    loop_thread.run(open_session.close())


@pytest.fixture
def make_content() -> Callable[..., Content]:
    """Provide a function that builds content without files.

    Returns:
        A function taking talk_count, withdrawn_positions, and questions, and returning Content.
    """

    def build(
        talk_count: int = 5,
        withdrawn_positions: Sequence[int] = (),
        questions: Sequence[Question] = (),
    ) -> Content:
        """Build content of invented talks.

        Args:
            talk_count: How many talks to create, coded T-001 and up.
            withdrawn_positions: Zero-based positions of the talks to mark withdrawn.
            questions: The questions to include, in order.

        Returns:
            The content, with the default limits and a blank voting window.
        """
        talks = [
            Talk(
                code=f"T-{number:03d}",
                title=f"Invented Talk {number}",
                description=f"About topic {number}.",
                withdrawn=position in withdrawn_positions,
            )
            for position, number in enumerate(range(1, talk_count + 1))
        ]
        return Content(talks=talks, config=VotingConfig(questions=list(questions)))

    return build


def new_voter(clock: Clock, token_number: int, card_order: Sequence[str], position: int, ip_hash: str | None) -> Voter:
    """Build a voter with a unique token hash, not yet saved.

    Args:
        clock: The test clock, used for the voter's times.
        token_number: A number that makes the token hash unique.
        card_order: The talk codes in the voter's order.
        position: The voter's saved position.
        ip_hash: The voter's address hash, or None for a voter whose hash is gone.

    Returns:
        The voter.
    """
    return Voter(
        token_hash=hashlib.sha256(f"token-{token_number}".encode()).hexdigest(),
        card_order=list(card_order),
        position=position,
        ip_hash=ip_hash,
        created_at=clock.now(),
        last_seen_at=clock.now(),
    )


def new_vote(clock: Clock, voter: Voter, card_kind: CardKind, card_id: str, value: VoteValue) -> Vote:
    """Build a vote row stamped with the test clock, not yet saved.

    Args:
        clock: The test clock, used for the vote's times.
        voter: The voter casting the vote.
        card_kind: Whether the card is a talk or a question.
        card_id: The talk code or question ID.
        value: The vote value.

    Returns:
        The vote.
    """
    return Vote(
        voter_id=voter.id,
        card_kind=card_kind,
        card_id=card_id,
        value=value,
        created_at=clock.now(),
        updated_at=clock.now(),
    )


@pytest.fixture
def make_voter(clock: Clock) -> Callable[..., Awaitable[Voter]]:
    """Provide a function that saves a voter through an async session.

    Args:
        clock: The test clock, used for the voter's times.

    Returns:
        An async function taking a session, card_order, position, and ip_hash, and returning the saved voter.
    """
    token_numbers = count(1)

    async def build(
        session: AsyncSession, card_order: Sequence[str] = (), position: int = 0, ip_hash: str | None = None
    ) -> Voter:
        """Add a voter with a unique token hash and flush it.

        Args:
            session: The session to add the voter to.
            card_order: The talk codes in the voter's order.
            position: The voter's saved position.
            ip_hash: The voter's address hash, or None for a voter whose hash is gone.

        Returns:
            The voter, with its ID filled in.
        """
        voter = new_voter(clock, next(token_numbers), card_order, position, ip_hash)
        session.add(voter)
        await session.flush()
        return voter

    return build


@pytest.fixture
def cast_vote(clock: Clock) -> Callable[..., Awaitable[Vote]]:
    """Provide a function that saves one vote row, so tests do not depend on the vote service.

    Args:
        clock: The test clock, used for the vote's times.

    Returns:
        An async function taking a session, voter, card_kind, card_id, and value, and returning the saved vote.
    """

    async def build(
        session: AsyncSession, voter: Voter, card_kind: CardKind, card_id: str, value: VoteValue = VoteValue.YES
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
        vote = new_vote(clock, voter, card_kind, card_id, value)
        session.add(vote)
        await session.flush()
        return vote

    return build


@pytest.fixture
def cast_many(
    make_voter: Callable[..., Awaitable[Voter]], cast_vote: Callable[..., Awaitable[Vote]]
) -> Callable[..., Awaitable[None]]:
    """Provide a function that answers one card with many new voters, one answer each.

    Args:
        make_voter: The voter factory.
        cast_vote: The function that saves one vote row.

    Returns:
        An async function taking a session, a card ID, and a count for each value.
    """

    async def run(
        session: AsyncSession,
        card_id: str,
        answers: Mapping[VoteValue, int],
        kind: CardKind = CardKind.TALK,
        flag: FlagReason | None = None,
    ) -> None:
        """Make a voter for every answer and save it.

        Args:
            session: The session to save in.
            card_id: The talk code or question ID that is answered.
            answers: How many voters give each value.
            kind: Whether the card is a talk or a question.
            flag: The flag reason every one of these voters gets, or None.
        """
        for value, number in answers.items():
            for _voter_number in range(number):
                voter = await make_voter(session)
                voter.flag_reason = flag
                await cast_vote(session, voter, kind, card_id, value)

    return run


@pytest.fixture
def seed_many(clock: Clock) -> Callable[..., None]:
    """Provide a function that answers one card with many new voters, for tests that use the web app.

    The web tests are plain functions with a sync session, so this saves rows the way make_voter and
    cast_vote do, without awaiting.

    Args:
        clock: The test clock, used for the rows' times.

    Returns:
        A function taking a session, a card ID, and a count for each value.
    """
    token_numbers = count(1)

    def run(
        session: Session,
        card_id: str,
        answers: Mapping[VoteValue, int],
        kind: CardKind = CardKind.TALK,
        flag: FlagReason | None = None,
    ) -> None:
        """Make a voter for every answer and save it.

        Args:
            session: The session to save in.
            card_id: The talk code or question ID that is answered.
            answers: How many voters give each value.
            kind: Whether the card is a talk or a question.
            flag: The flag reason every one of these voters gets, or None.
        """
        for value, number in answers.items():
            for _voter_number in range(number):
                voter = new_voter(clock, next(token_numbers), (), 0, None)
                voter.flag_reason = flag
                session.add(voter)
                session.flush()
                session.add(new_vote(clock, voter, kind, card_id, value))
                session.flush()

    return run


@pytest.fixture
def seed_voter(clock: Clock) -> Callable[..., Voter]:
    """Provide a function that saves a voter, for tests that use the web app.

    Args:
        clock: The test clock, used for the voter's times.

    Returns:
        A function taking a session, card_order, position, and ip_hash, and returning the saved voter.
    """
    token_numbers = count(1_000_000)

    def build(session: Session, card_order: Sequence[str] = (), position: int = 0, ip_hash: str | None = None) -> Voter:
        """Add a voter with a unique token hash and flush it.

        Args:
            session: The session to add the voter to.
            card_order: The talk codes in the voter's order.
            position: The voter's saved position.
            ip_hash: The voter's address hash, or None for a voter whose hash is gone.

        Returns:
            The voter, with its ID filled in.
        """
        voter = new_voter(clock, next(token_numbers), card_order, position, ip_hash)
        session.add(voter)
        session.flush()
        return voter

    return build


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
        numbers: dict[str, int] | None = None,
        trusted_proxies: list[str] | None = None,
        client_address: tuple[str, int] = CLIENT_ADDRESS,
        base_url: str = "https://testserver",
        dashboard_password: str = DASHBOARD_PASSWORD,
    ) -> TestClient:
        """Write the data files, build the app, and start a client on it.

        Args:
            opens_at: The opening time as text, or an empty string for blank.
            closes_at: The closing time as text, or an empty string for blank.
            talks: The talk entries, or None for eight invented talks coded ZQ-001 and up.
            questions_toml: Extra TOML, normally [[questions]] tables, added to the config.
            raise_server_exceptions: Whether an unhandled error in the app fails the test.
            numbers: Config keys with whole-number values, such as requests_per_minute. The three
                rate limits default to KEEP_UNDER_LIMITS, so tests that make many requests from
                one address are never refused. Pass a small number to test a limit.
            trusted_proxies: Addresses or networks whose X-Forwarded headers the app believes.
            client_address: The address and port the app sees as the connecting peer.
            base_url: The URL the client sends requests to, whose scheme the app sees.
            dashboard_password: The shared password for /dashboard.

        Returns:
            A started client for the app.
        """
        talks_path, config_path = write_data_files(tmp_path, opens_at, closes_at, talks, questions_toml, numbers)

        settings = Settings(
            ip_hash_key=SecretStr(KEY),
            dashboard_password=SecretStr(dashboard_password),
            database_path=database_path,
            talks_path=talks_path,
            config_path=config_path,
            trusted_proxies=trusted_proxies or [],
        )
        client = TestClient(
            create_app(settings, clock.now),
            base_url=base_url,
            client=client_address,
            raise_server_exceptions=raise_server_exceptions,
            follow_redirects=False,
        )
        return stack.enter_context(client)

    yield build
    stack.close()
