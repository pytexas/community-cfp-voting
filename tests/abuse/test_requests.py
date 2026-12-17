"""Tests for the request limits, the proxy headers, and keeping addresses out of logs and the database."""

import logging
from datetime import timedelta
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.event import listen, remove

from cfp_voting.abuse.service import hash_address
from cfp_voting.voting.models import FlagReason, Vote, Voter
from tests.voting.web import CLIENT_ADDRESS, KEY, SAME_ORIGIN, parse_page, voter_count

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from sqlalchemy import Connection
    from sqlalchemy.orm import Session, sessionmaker
    from starlette.testclient import TestClient

    from tests.conftest import Clock

PROXY_ADDRESS = ("172.16.0.2", 4000)
PROXY_NETWORKS = ["172.16.0.0/12"]
VISITOR_ADDRESS = "198.51.100.7"
OTHER_VISITOR_ADDRESS = "198.51.100.8"


def start_voter(client: TestClient, headers: dict[str, str] | None = None) -> int:
    """Press Start, as a browser would.

    Args:
        client: The client to start from.
        headers: Extra headers, such as X-Forwarded-For. The same-origin header is always sent.

    Returns:
        The status code of the response.
    """
    return client.post("/start", headers={**SAME_ORIGIN, **(headers or {})}).status_code


def vote_on_current_card(client: TestClient) -> int:
    """Vote "yes" on the voter's current card.

    Args:
        client: A client that holds a voter cookie.

    Returns:
        The status code of the vote's response.
    """
    card_id = client.get("/api/deck").json()["card"]["id"]
    return client.put(f"/api/votes/{card_id}", json={"value": "yes"}, headers=SAME_ORIGIN).status_code


@pytest.fixture
def transactions() -> Iterator[list[str]]:
    """Count the transactions every engine begins while a test runs.

    Yields:
        A list that gains one entry each time any connection begins a transaction.
    """
    begun: list[str] = []

    def record(connection: Connection) -> None:
        """Note one transaction.

        Args:
            connection: The connection beginning a transaction.
        """
        begun.append("begin")

    listen(Engine, "begin", record)
    yield begun
    remove(Engine, "begin", record)


class TestVoteLimit:
    """A voter may send votes_per_minute votes a minute, and only votes count."""

    def test_the_vote_over_the_limit_is_refused_and_saves_nothing(
        self, make_client: Callable[..., TestClient], session_factory: sessionmaker[Session]
    ) -> None:
        client = make_client(numbers={"votes_per_minute": 3})
        start_voter(client)
        assert [vote_on_current_card(client) for _ in range(3)] == [200, 200, 200]

        card_id = client.get("/api/deck").json()["card"]["id"]
        response = client.put(f"/api/votes/{card_id}", json={"value": "yes"}, headers=SAME_ORIGIN)

        assert response.status_code == 429
        assert response.json() == {"error": "rate_limited"}
        assert response.headers["retry-after"] == "60"
        with session_factory() as session:
            assert len(session.scalars(select(Vote)).all()) == 3
            assert session.scalar(select(Voter.position)) == 3

    def test_votes_are_allowed_again_once_the_minute_has_passed(
        self, make_client: Callable[..., TestClient], clock: Clock
    ) -> None:
        client = make_client(numbers={"votes_per_minute": 1})
        start_voter(client)
        vote_on_current_card(client)
        clock.advance(timedelta(seconds=20))
        refused = client.put("/api/votes/t-0", json={"value": "yes"}, headers=SAME_ORIGIN)
        clock.advance(timedelta(seconds=41))

        assert refused.status_code == 429
        assert refused.headers["retry-after"] == "40"
        assert vote_on_current_card(client) == 200

    def test_each_voter_has_their_own_count(self, make_client: Callable[..., TestClient]) -> None:
        client = make_client(numbers={"votes_per_minute": 1})
        start_voter(client)
        vote_on_current_card(client)
        assert vote_on_current_card(client) == 429

        client.cookies.clear()
        start_voter(client)

        assert vote_on_current_card(client) == 200

    def test_the_deck_and_undo_do_not_count(self, make_client: Callable[..., TestClient]) -> None:
        client = make_client(numbers={"votes_per_minute": 1})
        start_voter(client)
        vote_on_current_card(client)

        assert client.get("/api/deck").status_code == 200
        assert client.post("/api/undo", headers=SAME_ORIGIN).status_code == 200

    def test_the_window_is_checked_before_the_limit(self, make_client: Callable[..., TestClient], clock: Clock) -> None:
        client = make_client(numbers={"votes_per_minute": 1})
        start_voter(client)
        vote_on_current_card(client)
        clock.advance(timedelta(days=30))

        response = client.put("/api/votes/t-0", json={"value": "yes"}, headers=SAME_ORIGIN)

        assert response.status_code == 403
        assert response.json() == {"error": "voting_closed"}

    def test_the_voter_is_checked_before_the_limit(self, make_client: Callable[..., TestClient]) -> None:
        client = make_client(numbers={"votes_per_minute": 1})
        start_voter(client)
        vote_on_current_card(client)
        client.cookies.clear()

        response = client.put("/api/votes/t-0", json={"value": "yes"}, headers=SAME_ORIGIN)

        assert response.status_code == 401

    def test_the_origin_is_checked_before_the_limit(self, make_client: Callable[..., TestClient]) -> None:
        client = make_client(numbers={"votes_per_minute": 1})
        start_voter(client)
        vote_on_current_card(client)

        response = client.put("/api/votes/t-0", json={"value": "yes"})

        assert response.status_code == 403
        assert response.json() == {"error": "forbidden_origin"}


class TestAddressLimit:
    """An address may make requests_per_minute requests a minute."""

    def test_the_request_over_the_limit_gets_a_readable_page(self, make_client: Callable[..., TestClient]) -> None:
        client = make_client(numbers={"requests_per_minute": 3})
        assert [client.get("/").status_code for _ in range(3)] == [200, 200, 200]

        response = client.get("/")

        assert response.status_code == 429
        assert response.headers["retry-after"] == "60"
        assert response.headers["content-type"].startswith("text/html")
        assert "Slow down a second" in " ".join(parse_page(response.text).text)

    def test_the_api_answers_with_json(self, make_client: Callable[..., TestClient]) -> None:
        client = make_client(numbers={"requests_per_minute": 1})
        client.get("/")

        response = client.get("/api/deck")

        assert response.status_code == 429
        assert response.json() == {"error": "rate_limited"}
        assert response.headers["retry-after"] == "60"

    def test_requests_are_allowed_again_once_the_minute_has_passed(
        self, make_client: Callable[..., TestClient], clock: Clock
    ) -> None:
        client = make_client(numbers={"requests_per_minute": 1})
        client.get("/")
        clock.advance(timedelta(seconds=61))

        assert client.get("/").status_code == 200

    def test_static_files_and_the_health_check_do_not_count(self, make_client: Callable[..., TestClient]) -> None:
        client = make_client(numbers={"requests_per_minute": 2})

        assert [client.get("/static/app.css").status_code for _ in range(5)] == [200] * 5
        assert [client.get("/health").status_code for _ in range(5)] == [200] * 5
        assert client.get("/").status_code == 200
        assert client.get("/").status_code == 200
        assert client.get("/").status_code == 429

    def test_a_refused_page_opens_no_database_transaction(
        self, make_client: Callable[..., TestClient], transactions: list[str]
    ) -> None:
        client = make_client(numbers={"requests_per_minute": 1})
        client.get("/vote")
        begun_before = len(transactions)

        for _ in range(3):
            assert client.get("/vote").status_code == 429

        assert len(transactions) == begun_before


class TestStartLimit:
    """An address may start starts_per_hour voters an hour."""

    def test_the_start_over_the_limit_makes_no_voter(
        self, make_client: Callable[..., TestClient], session_factory: sessionmaker[Session]
    ) -> None:
        client = make_client(numbers={"starts_per_hour": 2})
        for _ in range(2):
            assert start_voter(client) == 303
            client.cookies.clear()

        response = client.post("/start", headers=SAME_ORIGIN)

        assert response.status_code == 429
        assert response.headers["retry-after"] == "3600"
        assert "Slow down a second" in " ".join(parse_page(response.text).text)
        assert "set-cookie" not in response.headers
        assert voter_count(session_factory) == 2

    def test_a_refused_start_opens_no_database_transaction(
        self, make_client: Callable[..., TestClient], transactions: list[str]
    ) -> None:
        client = make_client(numbers={"starts_per_hour": 1})
        start_voter(client)
        client.cookies.clear()
        begun_before = len(transactions)

        assert start_voter(client) == 429

        assert len(transactions) == begun_before

    def test_a_start_with_a_valid_cookie_does_not_count(
        self, make_client: Callable[..., TestClient], session_factory: sessionmaker[Session]
    ) -> None:
        client = make_client(numbers={"starts_per_hour": 2})
        start_voter(client)
        assert [start_voter(client) for _ in range(3)] == [303, 303, 303]
        client.cookies.clear()

        assert start_voter(client) == 303
        assert voter_count(session_factory) == 2

    def test_a_start_outside_the_window_does_not_count(
        self, make_client: Callable[..., TestClient], clock: Clock
    ) -> None:
        client = make_client(numbers={"starts_per_hour": 1})
        clock.advance(timedelta(days=-2))
        assert [start_voter(client) for _ in range(3)] == [403, 403, 403]
        clock.advance(timedelta(days=2))

        assert start_voter(client) == 303

    def test_starts_are_allowed_again_after_an_hour(self, make_client: Callable[..., TestClient], clock: Clock) -> None:
        client = make_client(numbers={"starts_per_hour": 1})
        start_voter(client)
        client.cookies.clear()
        assert start_voter(client) == 429
        clock.advance(timedelta(hours=1, seconds=1))

        assert start_voter(client) == 303


class TestForwardedAddress:
    """The app believes X-Forwarded-For and X-Forwarded-Proto only from a trusted proxy."""

    def test_a_trusted_proxy_gives_each_visitor_their_own_count(self, make_client: Callable[..., TestClient]) -> None:
        client = make_client(
            numbers={"requests_per_minute": 2}, trusted_proxies=PROXY_NETWORKS, client_address=PROXY_ADDRESS
        )
        first = {"X-Forwarded-For": VISITOR_ADDRESS}
        other = {"X-Forwarded-For": OTHER_VISITOR_ADDRESS}

        assert [client.get("/", headers=first).status_code for _ in range(3)] == [200, 200, 429]
        assert client.get("/", headers=other).status_code == 200

    def test_an_untrusted_peer_cannot_choose_its_address(self, make_client: Callable[..., TestClient]) -> None:
        client = make_client(numbers={"requests_per_minute": 2}, client_address=PROXY_ADDRESS)

        statuses = [
            client.get("/", headers={"X-Forwarded-For": f"198.51.100.{number}"}).status_code for number in range(3)
        ]

        assert statuses == [200, 200, 429]

    def test_the_address_the_proxy_added_is_the_one_used(self, make_client: Callable[..., TestClient]) -> None:
        client = make_client(
            numbers={"requests_per_minute": 2}, trusted_proxies=PROXY_NETWORKS, client_address=PROXY_ADDRESS
        )

        statuses = [
            client.get("/", headers={"X-Forwarded-For": f"192.0.2.{number}, {VISITOR_ADDRESS}"}).status_code
            for number in range(3)
        ]

        assert statuses == [200, 200, 429]

    @pytest.mark.parametrize(("trusted", "expected"), [(PROXY_NETWORKS, VISITOR_ADDRESS), ([], PROXY_ADDRESS[0])])
    def test_the_stored_hash_is_of_the_address_the_app_trusts(
        self,
        make_client: Callable[..., TestClient],
        session_factory: sessionmaker[Session],
        trusted: list[str],
        expected: str,
    ) -> None:
        client = make_client(trusted_proxies=trusted, client_address=PROXY_ADDRESS)

        start_voter(client, {"X-Forwarded-For": VISITOR_ADDRESS})

        with session_factory() as session:
            assert session.scalar(select(Voter.ip_hash)) == hash_address(expected, KEY)

    def test_a_post_through_the_proxy_over_https_passes_the_origin_check(
        self, make_client: Callable[..., TestClient]
    ) -> None:
        client = make_client(trusted_proxies=PROXY_NETWORKS, client_address=PROXY_ADDRESS, base_url="http://testserver")
        forwarded = {"X-Forwarded-Proto": "https", "X-Forwarded-For": VISITOR_ADDRESS}

        assert start_voter(client, forwarded) == 303

    def test_the_forwarded_scheme_is_ignored_from_an_untrusted_peer(
        self, make_client: Callable[..., TestClient]
    ) -> None:
        client = make_client(client_address=PROXY_ADDRESS, base_url="http://testserver")

        assert start_voter(client, {"X-Forwarded-Proto": "https"}) == 403


class TestSharedAddress:
    """Voters past voters_per_ip on one address look the same to them, and are flagged."""

    def test_the_eleventh_voter_gets_the_same_response_and_a_flag(
        self, make_client: Callable[..., TestClient], session_factory: sessionmaker[Session]
    ) -> None:
        client = make_client()
        responses = []
        for _ in range(11):
            client.cookies.clear()
            responses.append(client.post("/start", headers=SAME_ORIGIN))

        assert {(response.status_code, response.headers["location"]) for response in responses} == {(303, "/vote")}
        with session_factory() as session:
            flags = [voter.flag_reason for voter in session.scalars(select(Voter).order_by(Voter.id))]
        assert flags == [None] * 10 + [FlagReason.SHARED_IP]


class TestNoAddressesKept:
    """No address reaches a log line or the database file."""

    def test_neither_the_logs_nor_the_database_hold_an_address(
        self,
        make_client: Callable[..., TestClient],
        database_path: Path,
        engine: Engine,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        caplog.set_level(logging.DEBUG)
        client = make_client(
            numbers={"requests_per_minute": 8}, trusted_proxies=PROXY_NETWORKS, client_address=PROXY_ADDRESS
        )
        forwarded = {"X-Forwarded-For": VISITOR_ADDRESS}
        client.post("/start", headers={**SAME_ORIGIN, **forwarded})
        card_id = client.get("/api/deck", headers=forwarded).json()["card"]["id"]
        client.put(f"/api/votes/{card_id}", json={"value": "yes"}, headers={**SAME_ORIGIN, **forwarded})
        client.post("/api/undo", headers={**SAME_ORIGIN, **forwarded})
        refused = [client.get("/", headers=forwarded).status_code for _ in range(8)]
        engine.dispose()

        assert 429 in refused
        for address in (VISITOR_ADDRESS, PROXY_ADDRESS[0], CLIENT_ADDRESS[0]):
            assert address not in caplog.text
            for path in database_path.parent.glob(f"{database_path.name}*"):
                assert address.encode() not in path.read_bytes()
