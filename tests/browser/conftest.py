"""Fixtures for the browser tests: the real app on localhost, fresh CSS, and a phone-sized touch screen."""

import fcntl
import os
import subprocess
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
import uvicorn
from pydantic import SecretStr
from sqlalchemy import select

from cfp_voting.app import create_app
from cfp_voting.settings import Settings
from cfp_voting.voting.models import Vote
from tests.voting.web import KEY, write_data_files

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from playwright.sync_api import ViewportSize
    from sqlalchemy.orm import Session, sessionmaker

REPOSITORY = Path(__file__).resolve().parents[2]
STATIC = REPOSITORY / "src" / "cfp_voting" / "static"
TAILWIND = REPOSITORY / ".tools" / "tailwindcss"
PHONE: ViewportSize = {"width": 390, "height": 844}
SERVER_START_SECONDS = 10


class ShiftedClock:
    """The real clock plus an offset a test can grow, so a test can close voting without waiting.

    Attributes:
        shift: How far the app's time is ahead of the real time.
    """

    def __init__(self) -> None:
        """Start with the app's time equal to the real time."""
        self.shift = timedelta()

    def now(self) -> datetime:
        """Read the app's time.

        Returns:
            The real time in UTC, plus the shift.
        """
        return datetime.now(UTC) + self.shift


@dataclass
class LiveApp:
    """A running copy of the app that a browser can visit.

    Attributes:
        url: The address to visit, on localhost so Chromium accepts the Secure cookie over plain HTTP.
        session_factory: Opens sessions on the app's database.
        titles: Every card's title by its talk code or question ID.
        clock: The app's clock, which a test moves forward to pass a closing time.
    """

    url: str
    session_factory: sessionmaker[Session]
    titles: dict[str, str]
    clock: ShiftedClock

    def recorded_votes(self) -> dict[str, str]:
        """Read what the database holds, so a test does not depend on the random card order.

        Returns:
            The vote value ("yes", "no", "super", or "skip") for each voted card, by the card's title.
        """
        with self.session_factory() as session:
            votes = session.scalars(select(Vote)).all()
            return {self.titles[vote.card_id]: vote.value.value for vote in votes}

    def vote_count(self) -> int:
        """Count the saved votes, so a test can check that a retried vote was saved once.

        Returns:
            The number of rows in the votes table.
        """
        with self.session_factory() as session:
            return len(session.scalars(select(Vote)).all())


@pytest.fixture(scope="session", autouse=True)
def compiled_css(tmp_path_factory: pytest.TempPathFactory) -> None:
    """Compile app.css once per test run, before any browser test, so a test never runs on stale styles.

    The compiled file holds only the classes found in the templates at build time, and it is not
    committed, so the tests build their own copy. Parallel workers share their run's parent folder, so the
    first worker to take the lock compiles and the others find its marker file and skip the build.

    Args:
        tmp_path_factory: Pytest's factory, whose parent folder all parallel workers share.

    Raises:
        FileNotFoundError: When the Tailwind binary is missing, which means `just assets` has not run.
    """
    if not TAILWIND.exists():
        raise FileNotFoundError("Run `just assets` first: .tools/tailwindcss is missing.")
    base = tmp_path_factory.getbasetemp()
    shared = base.parent if "PYTEST_XDIST_WORKER" in os.environ else base
    with (shared / "css.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        marker = shared / "css.done"
        if not marker.exists():
            output = STATIC / "generated" / "app.css"
            subprocess.run(
                [str(TAILWIND), "--input", str(STATIC / "app.css"), "--output", str(output), "--minify"],
                check=True,
                capture_output=True,
                cwd=REPOSITORY,
            )
            marker.touch()


@pytest.fixture(scope="session")
def browser_context_args(browser_context_args: dict[str, object]) -> dict[str, object]:
    """Give every page a 390 by 844 touch screen.

    Args:
        browser_context_args: The plugin's own options.

    Returns:
        The options with the phone settings added.
    """
    return {**browser_context_args, "viewport": PHONE, "has_touch": True, "is_mobile": True}


@pytest.fixture
def live_app(
    tmp_path: Path, database_path: Path, session_factory: sessionmaker[Session]
) -> Iterator[Callable[..., LiveApp]]:
    """Provide a function that starts the real app on invented files in a thread.

    Args:
        tmp_path: Pytest's temporary directory, where the data files go.
        database_path: The database file, whose tables the engine fixture created.
        session_factory: Held so the tables exist before the app starts.

    Yields:
        The factory. Every server it started is stopped when the test ends.
    """
    servers: list[tuple[uvicorn.Server, threading.Thread]] = []

    def start(
        talks: list[dict[str, object]] | None = None,
        questions_toml: str = "",
        numbers: dict[str, int] | None = None,
        opens_at: str = "2020-01-01T00:00:00Z",
        closes_at: str = "",
    ) -> LiveApp:
        """Write the data files, start the app, and wait until it answers.

        Args:
            talks: The talk entries, or None for eight invented talks coded ZQ-001 and up.
            questions_toml: Extra TOML, normally [[questions]] tables, added to the config.
            numbers: Config keys with whole-number values, such as stop_every or super_votes.
            opens_at: The opening time as text. The default is long past, so voting is open.
            closes_at: The closing time as text, or an empty string to keep voting open.

        Returns:
            The running app.

        Raises:
            TimeoutError: When the server does not start in time.
        """
        talks_path, config_path = write_data_files(tmp_path, opens_at, closes_at, talks, questions_toml, numbers)
        settings = Settings(
            ip_hash_key=SecretStr(KEY),
            dashboard_password=SecretStr("not-a-real-password"),
            database_path=database_path,
            talks_path=talks_path,
            config_path=config_path,
            trusted_proxies=[],
        )
        clock = ShiftedClock()
        app = create_app(settings, clock.now)
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning", access_log=False))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        servers.append((server, thread))
        deadline = time.monotonic() + SERVER_START_SECONDS
        while not server.started:
            if time.monotonic() > deadline:
                raise TimeoutError("the test server did not start")
            time.sleep(0.01)
        port = server.servers[0].sockets[0].getsockname()[1]

        context = app.state.context
        titles = {talk.code: talk.title for talk in context.content.talks}
        titles |= {question.id: question.text for question in context.content.config.questions}
        return LiveApp(url=f"http://localhost:{port}", session_factory=session_factory, titles=titles, clock=clock)

    yield start

    for server, thread in servers:
        server.should_exit = True
        thread.join(timeout=SERVER_START_SECONDS)
