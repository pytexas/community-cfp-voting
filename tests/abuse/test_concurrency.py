"""Tests that many people at once, and slow ones, do not hold each other up.

The app runs on a real uvicorn server in a thread, so the tests' own event loop is never the server's.
A test waits on events the server sets, never on the clock: each wait has a limit only so that a hang fails
the test, and a passing run never reaches it.
"""

import asyncio
import base64
import socket
import threading
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

import httpx
import pytest
import uvicorn
from anyio import fail_after, to_thread
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.pool import QueuePool

from cfp_voting.app import create_app
from cfp_voting.dashboard import router as dashboard_router
from cfp_voting.settings import Settings
from cfp_voting.voting.models import Vote, Voter
from tests.voting.web import DASHBOARD_PASSWORD, KEEP_UNDER_LIMITS, KEY, write_data_files

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from datetime import datetime
    from pathlib import Path

    from sqlalchemy.orm import Session, sessionmaker
    from starlette.testclient import TestClient
    from starlette.types import ASGIApp, Message, Receive, Scope, Send

    from cfp_voting.content.models import VotingConfig
    from cfp_voting.dependencies import AppContext
    from cfp_voting.results.models import Results
    from tests.conftest import Clock


# A hang fails a test after this long. A run that passes never waits this long.
HANG_SECONDS = 20
VOTERS_IN_A_BURST = 100
# More than any pool holds, so one client per connection would not be enough to hold the app up.
SLOW_CLIENTS = 12
LOGIN = {"Authorization": "Basic " + base64.b64encode(f"organizer:{DASHBOARD_PASSWORD}".encode()).decode()}
STALL = {"X-Stall": "1"}


class Tap:
    """An ASGI wrapper that lets a test watch, and hold, a request inside the real server.

    Attributes:
        body_waiting: Released each time the app asks for more of a body than the client has sent.
        answering: Released each time the app is about to send the status line of a stalled request's answer.
    """

    def __init__(self, app: ASGIApp) -> None:
        """Wrap an app.

        Args:
            app: The app to wrap.
        """
        self.app = app
        self.body_waiting = threading.Semaphore(0)
        self.answering = threading.Semaphore(0)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._gate: asyncio.Event | None = None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Pass the request on, telling the test when the app waits for a body or is about to answer.

        A request that carries the X-Stall header is held just before its answer is sent, which is
        what the server does for a client that is not reading: the answer waits and the app goes on.

        Args:
            scope: The ASGI scope.
            receive: The ASGI receive callable.
            send: The ASGI send callable.
        """
        if self._gate is None:
            self._loop = asyncio.get_running_loop()
            self._gate = asyncio.Event()
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        reads = 0

        async def counted_receive() -> Message:
            nonlocal reads
            reads += 1
            if reads > 1:
                self.body_waiting.release()
            return await receive()

        async def held_send(message: Message) -> None:
            if message["type"] == "http.response.start" and (b"x-stall", b"1") in scope["headers"]:
                assert self._gate is not None
                self.answering.release()
                await self._gate.wait()
            await send(message)

        await self.app(scope, counted_receive, held_send)

    def let_answers_go(self) -> None:
        """Send every held answer."""
        if self._loop is not None and self._gate is not None:
            self._loop.call_soon_threadsafe(self._gate.set)


@dataclass
class Running:
    """A real server and what a test needs to reach it.

    Attributes:
        url: The server's address.
        tap: The wrapper around the app.
        context: The app's startup objects.
    """

    url: str
    tap: Tap
    context: AppContext

    @property
    def port(self) -> int:
        """Read the port out of the address.

        Returns:
            The port number.
        """
        return int(self.url.rsplit(":", 1)[1])

    def client(self, **limits: int) -> httpx.AsyncClient:
        """Make a client for the server, with a connection for each request a test may have open.

        Args:
            **limits: Extra httpx limits.

        Returns:
            The client. The test closes it.
        """
        pool = httpx.Limits(max_connections=VOTERS_IN_A_BURST + SLOW_CLIENTS, **limits)
        return httpx.AsyncClient(base_url=self.url, limits=pool, timeout=HANG_SECONDS)


@pytest.fixture
def serve(tmp_path: Path, database_path: Path, engine: object, clock: Clock) -> Iterator[Callable[[], Running]]:
    """Provide a function that starts the app on a real uvicorn server and returns its address.

    Args:
        tmp_path: Pytest's temporary directory, where the data files go.
        database_path: The database file, whose tables the engine fixture created.
        engine: Held so the tables exist before the app starts.
        clock: The test clock the app reads.

    Yields:
        The function. Every server it started is stopped when the test ends.
    """
    servers: list[tuple[uvicorn.Server, threading.Thread, Tap]] = []

    def start() -> Running:
        """Start the app with voting open and every rate limit out of the way.

        Returns:
            The running server.
        """
        talks_path, config_path = write_data_files(
            tmp_path, "2020-01-01T00:00:00Z", "", None, "", dict(KEEP_UNDER_LIMITS)
        )
        settings = Settings(
            ip_hash_key=SecretStr(KEY),
            dashboard_password=SecretStr(DASHBOARD_PASSWORD),
            database_path=database_path,
            talks_path=talks_path,
            config_path=config_path,
            trusted_proxies=[],
        )
        app = create_app(settings, clock.now)
        tap = Tap(app)
        # The socket is bound here, so the port is known and a request that comes early waits in the backlog.
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        server = uvicorn.Server(uvicorn.Config(tap, log_level="warning", access_log=False, timeout_graceful_shutdown=1))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        servers.append((server, thread, tap))
        context: AppContext = app.state.context
        return Running(f"http://127.0.0.1:{listener.getsockname()[1]}", tap, context)

    yield start

    for server, thread, tap in servers:
        tap.let_answers_go()
        server.should_exit = True
        thread.join(timeout=HANG_SECONDS)


async def take(signal: threading.Semaphore) -> None:
    """Wait until the server releases a signal, in a worker thread, and take it.

    Args:
        signal: The semaphore the server releases.
    """
    assert await to_thread.run_sync(lambda: signal.acquire(timeout=HANG_SECONDS)), "the server never signaled"


async def start_voter(client: httpx.AsyncClient, url: str) -> dict[str, str]:
    """Press Start and return the headers that make a voter's later requests.

    Args:
        client: The client.
        url: The server's address, which is also the Origin.

    Returns:
        The Origin and Cookie headers.
    """
    response = await client.post("/start", headers={"Origin": url})
    assert response.status_code == 303
    cookie = response.headers["set-cookie"].split(";")[0]
    return {"Origin": url, "Cookie": cookie}


async def vote_on_current_card(client: httpx.AsyncClient, headers: dict[str, str]) -> None:
    """Read the deck and vote yes on the card, checking that both answer 200.

    Args:
        client: The client.
        headers: The voter's headers.
    """
    deck = await client.get("/api/deck", headers=headers)
    assert deck.status_code == 200
    vote = await client.put(f"/api/votes/{deck.json()['card']['id']}", headers=headers, json={"value": "yes"})
    assert vote.status_code == 200


class TestBurst:
    """People who arrive in the same instant all get an answer."""

    async def test_a_burst_of_voters_gets_no_errors(
        self, serve: Callable[[], Running], session_factory: sessionmaker[Session]
    ) -> None:
        """Every one of 100 voters starts, reads the deck, and votes, and every vote is saved.

        The requests wait for a connection to the database when they must, and none of them fails for waiting.
        """
        running = serve()
        gate = asyncio.Event()

        async def one_voter(client: httpx.AsyncClient) -> None:
            await gate.wait()
            headers = await start_voter(client, running.url)
            await vote_on_current_card(client, headers)

        async with running.client() as client:
            voters = [asyncio.create_task(one_voter(client)) for _voter in range(VOTERS_IN_A_BURST)]
            gate.set()
            with fail_after(HANG_SECONDS * 3):
                await asyncio.gather(*voters)

        with session_factory() as session:
            assert session.scalar(select(func.count()).select_from(Voter)) == VOTERS_IN_A_BURST
            assert session.scalar(select(func.count()).select_from(Vote)) == VOTERS_IN_A_BURST


class TestSlowClients:
    """A client that is slow holds nobody up."""

    async def test_clients_that_stall_mid_body_do_not_hold_up_another_request(
        self, serve: Callable[[], Running]
    ) -> None:
        """With 12 clients each stopped halfway through a vote's body, a voter's deck still answers."""
        running = serve()
        stalled: list[asyncio.StreamWriter] = []
        async with running.client() as client:
            headers = await start_voter(client, running.url)
            try:
                for _stalled_client in range(SLOW_CLIENTS):
                    _reader, writer = await asyncio.open_connection("127.0.0.1", running.port)
                    head = [
                        "PUT /api/votes/x HTTP/1.1",
                        f"Host: 127.0.0.1:{running.port}",
                        f"Origin: {running.url}",
                        f"Cookie: {headers['Cookie']}",
                        "Content-Type: application/json",
                        "Content-Length: 50",
                    ]
                    writer.write(("\r\n".join(head) + "\r\n\r\n{").encode())
                    await writer.drain()
                    stalled.append(writer)
                with fail_after(HANG_SECONDS):
                    for _stalled_client in range(SLOW_CLIENTS):
                        await take(running.tap.body_waiting)
                    deck = await client.get("/api/deck", headers=headers)
                assert deck.status_code == 200
            finally:
                for writer in stalled:
                    writer.close()

    async def test_clients_that_never_read_their_answer_do_not_hold_up_another_request(
        self, serve: Callable[[], Running]
    ) -> None:
        """With 12 answers held unsent, a voter's deck still answers, so no connection waits on a slow reader."""
        running = serve()
        async with running.client() as client:
            headers = await start_voter(client, running.url)
            try:
                waiting = [
                    asyncio.create_task(client.get("/api/deck", headers={**headers, **STALL}))
                    for _slow_client in range(SLOW_CLIENTS)
                ]
                with fail_after(HANG_SECONDS):
                    for _slow_client in range(SLOW_CLIENTS):
                        await take(running.tap.answering)
                    deck = await client.get("/api/deck", headers=headers)
                assert deck.status_code == 200
            finally:
                running.tap.let_answers_go()
            with fail_after(HANG_SECONDS):
                answers = await asyncio.gather(*waiting)
            assert {answer.status_code for answer in answers} == {200}


class SignallingLock(asyncio.Lock):
    """A lock that tells a test each time something asks for it, and whether it was taken then.

    Attributes:
        asked: Released each time acquire is called.
        taken_when_asked: For each call to acquire, whether the lock was held at that moment.
    """

    def __init__(self) -> None:
        """Start with no one having asked."""
        super().__init__()
        self.asked = threading.Semaphore(0)
        self.taken_when_asked: list[bool] = []

    async def acquire(self) -> Literal[True]:
        """Say that the lock was asked for, then wait for it.

        Returns:
            True, once the lock is held.
        """
        self.taken_when_asked.append(self.locked())
        self.asked.release()
        return await super().acquire()


class TestReports:
    """A report that is rendering holds up no voter and no other report."""

    @pytest.fixture
    def render(self, monkeypatch: pytest.MonkeyPatch) -> Iterator[RenderStandIn]:
        """Replace the PDF rendering with one that a test starts, holds, and releases.

        WeasyPrint is replaced because a test cannot stop it halfway. The stand-in blocks its own
        thread the way WeasyPrint does, so what is tested is where the app runs it.

        Args:
            monkeypatch: Pytest's patcher.

        Yields:
            The stand-in.
        """
        stand_in = RenderStandIn()
        monkeypatch.setattr(dashboard_router, "render_report", stand_in)
        yield stand_in
        stand_in.release.set()

    async def test_a_voter_is_served_while_a_report_renders(
        self,
        serve: Callable[[], Running],
        render: RenderStandIn,
        session_factory: sessionmaker[Session],
    ) -> None:
        """While one report is held in the middle of rendering, a voter starts, reads the deck, and votes."""
        running = serve()
        async with running.client() as client:
            report = asyncio.create_task(client.get("/dashboard/report.pdf", headers=LOGIN))
            with fail_after(HANG_SECONDS):
                await take(render.started)
                headers = await start_voter(client, running.url)
                await vote_on_current_card(client, headers)
            assert not render.release.is_set()
            render.release.set()
            with fail_after(HANG_SECONDS):
                response = await report
        assert response.status_code == 200
        assert response.content == RenderStandIn.PDF

    async def test_a_report_renders_with_no_database_connection_held(
        self, serve: Callable[[], Running], render: RenderStandIn
    ) -> None:
        """While a report is held in the middle of rendering, no database connection is checked out."""
        running = serve()
        async with running.client() as client:
            report = asyncio.create_task(client.get("/dashboard/report.pdf", headers=LOGIN))
            with fail_after(HANG_SECONDS):
                await take(render.started)
            database = running.context.database
            for engine in (database._readers, database._writers):  # noqa: SLF001  (the test reads the pools' state)
                assert isinstance(engine.pool, QueuePool)
                assert engine.pool.checkedout() == 0
            render.release.set()
            with fail_after(HANG_SECONDS):
                await report

    async def test_reports_render_one_at_a_time(self, serve: Callable[[], Running], render: RenderStandIn) -> None:
        """A second report asks for the report lock while the first holds it, and renders only after the first ends."""
        running = serve()
        lock = SignallingLock()
        running.context.report_lock = lock
        async with running.client() as client:
            first = asyncio.create_task(client.get("/dashboard/report.pdf", headers=LOGIN))
            with fail_after(HANG_SECONDS):
                await take(render.started)
                second = asyncio.create_task(client.get("/dashboard/report.pdf", headers=LOGIN))
                await take(lock.asked)
                await take(lock.asked)
            assert lock.taken_when_asked == [False, True]
            assert render.calls == 1
            render.release.set()
            with fail_after(HANG_SECONDS):
                answers = await asyncio.gather(first, second)
        assert [answer.status_code for answer in answers] == [200, 200]
        assert render.calls == 2


class RenderStandIn:
    """Stands in for render_report: it signals that it started, then blocks its thread until released.

    Attributes:
        started: Released each time a render begins.
        release: Set by the test to let every render end.
        calls: How many renders have begun.
    """

    PDF = b"%PDF-1.7 stand-in"

    def __init__(self) -> None:
        """Start with no render begun."""
        self.started = threading.Semaphore(0)
        self.release = threading.Event()
        self.calls = 0

    def __call__(self, results: Results, config: VotingConfig, generated_at: datetime) -> bytes:
        """Begin a render and wait to be released.

        Args:
            results: The results. Not read.
            config: The voting config. Not read.
            generated_at: The time. Not read.

        Returns:
            A short PDF header.

        Raises:
            TimeoutError: When the test never releases it, so a render that blocked the event loop fails
                the test instead of hanging it.
        """
        self.calls += 1
        self.started.release()
        if not self.release.wait(timeout=HANG_SECONDS):
            raise TimeoutError("the render was never released")
        return self.PDF


class TestReadsAndWrites:
    """A read does not wait for a writer."""

    @pytest.mark.parametrize("path", ["/dashboard", "/dashboard/results.csv", "/health"])
    def test_a_read_is_not_blocked_by_an_open_write_transaction(
        self,
        make_client: Callable[..., TestClient],
        session_factory: sessionmaker[Session],
        seed_voter: Callable[..., Voter],
        path: str,
    ) -> None:
        """While another connection holds the write lock, the read routes answer at once.

        A read that took the write lock would wait for the busy timeout and then fail with a 500.
        """
        client = make_client(raise_server_exceptions=False)
        with session_factory() as writer:
            seed_voter(writer)

            response = client.get(path, headers=LOGIN)

            writer.rollback()
        assert response.status_code == 200
