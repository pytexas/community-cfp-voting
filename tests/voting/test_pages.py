"""Tests for the voter pages, the Start button, the voting window, and the health check."""

import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import func, select

from cfp_voting.content.exceptions import ContentError
from cfp_voting.voting.models import Voter
from tests.voting.web import COOKIE_NAME, OTHER_ORIGIN, SAME_ORIGIN, TALK_CODES, cookie_expiry

if TYPE_CHECKING:
    from collections.abc import Callable

    from sqlalchemy.orm import Session, sessionmaker
    from starlette.testclient import TestClient

    from tests.conftest import Clock


def voter_count(session_factory: sessionmaker[Session]) -> int:
    """Count the voters in the database.

    Args:
        session_factory: The factory for the test database.

    Returns:
        The number of voter rows.
    """
    with session_factory() as session:
        return session.scalar(select(func.count()).select_from(Voter)) or 0


class TestStartPage:
    """The start page and the Start button."""

    def test_page_load_sets_no_cookie_and_makes_no_voter(
        self, make_client: Callable[..., TestClient], session_factory: sessionmaker[Session]
    ) -> None:
        client = make_client()

        response = client.get("/")

        assert response.status_code == 200
        assert "Start" in response.text
        assert "set-cookie" not in response.headers
        assert voter_count(session_factory) == 0

    def test_start_makes_one_voter_and_redirects_to_the_deck(
        self, make_client: Callable[..., TestClient], session_factory: sessionmaker[Session]
    ) -> None:
        client = make_client()

        response = client.post("/start", headers=SAME_ORIGIN)

        assert response.status_code == 303
        assert response.headers["location"] == "/vote"
        assert COOKIE_NAME in client.cookies
        assert voter_count(session_factory) == 1

    def test_cookie_is_http_only_secure_and_same_site_lax(self, make_client: Callable[..., TestClient]) -> None:
        client = make_client()

        header = client.post("/start", headers=SAME_ORIGIN).headers["set-cookie"].lower()

        assert "httponly" in header
        assert "secure" in header
        assert "samesite=lax" in header

    def test_cookie_expires_30_days_after_closing(self, make_client: Callable[..., TestClient]) -> None:
        client = make_client(closes_at="2027-03-15T00:00:00Z")

        response = client.post("/start", headers=SAME_ORIGIN)

        assert cookie_expiry(response) == datetime(2027, 4, 14, tzinfo=UTC)

    def test_cookie_expires_in_180_days_when_closing_is_blank(
        self, make_client: Callable[..., TestClient], clock: Clock
    ) -> None:
        client = make_client(closes_at="")

        response = client.post("/start", headers=SAME_ORIGIN)

        assert cookie_expiry(response) == clock.now() + timedelta(days=180)

    def test_start_with_a_valid_cookie_makes_no_second_voter(
        self, make_client: Callable[..., TestClient], session_factory: sessionmaker[Session]
    ) -> None:
        client = make_client()
        client.post("/start", headers=SAME_ORIGIN)

        response = client.post("/start", headers=SAME_ORIGIN)

        assert response.status_code == 303
        assert response.headers["location"] == "/vote"
        assert voter_count(session_factory) == 1

    @pytest.mark.parametrize("headers", [{}, OTHER_ORIGIN], ids=["no-origin", "other-site"])
    def test_start_from_another_site_is_refused(
        self,
        make_client: Callable[..., TestClient],
        session_factory: sessionmaker[Session],
        headers: dict[str, str],
    ) -> None:
        client = make_client()

        response = client.post("/start", headers=headers)

        assert response.status_code == 403
        assert voter_count(session_factory) == 0

    def test_a_valid_cookie_skips_the_start_page(self, make_client: Callable[..., TestClient]) -> None:
        client = make_client()
        client.post("/start", headers=SAME_ORIGIN)

        response = client.get("/")

        assert response.status_code == 303
        assert response.headers["location"] == "/vote"

    def test_viewing_pages_never_sets_a_cookie(self, make_client: Callable[..., TestClient]) -> None:
        client = make_client()
        client.post("/start", headers=SAME_ORIGIN)

        assert "set-cookie" not in client.get("/").headers
        assert "set-cookie" not in client.get("/vote").headers


class TestVotePage:
    """The deck page, which needs a voter."""

    def test_vote_page_loads_for_a_voter(self, make_client: Callable[..., TestClient]) -> None:
        client = make_client()
        client.post("/start", headers=SAME_ORIGIN)

        response = client.get("/vote")

        assert response.status_code == 200
        assert not any(code in response.text for code in TALK_CODES)

    def test_vote_page_without_a_cookie_goes_to_the_start_page(self, make_client: Callable[..., TestClient]) -> None:
        client = make_client()

        response = client.get("/vote")

        assert response.status_code == 303
        assert response.headers["location"] == "/"

    @pytest.mark.parametrize("token", ["", "garbage", "x" * 5000], ids=["empty", "short", "huge"])
    def test_a_malformed_cookie_goes_to_the_start_page(
        self, make_client: Callable[..., TestClient], token: str
    ) -> None:
        client = make_client()

        response = client.get("/vote", headers={"Cookie": f"{COOKIE_NAME}={token}"})

        assert response.status_code == 303
        assert response.headers["location"] == "/"

    def test_a_deleted_voter_goes_to_the_start_page(
        self, make_client: Callable[..., TestClient], session_factory: sessionmaker[Session]
    ) -> None:
        client = make_client()
        client.post("/start", headers=SAME_ORIGIN)
        with session_factory() as session:
            session.query(Voter).delete()
            session.commit()

        vote_response = client.get("/vote")
        start_response = client.get("/")

        assert vote_response.status_code == 303
        assert vote_response.headers["location"] == "/"
        assert start_response.status_code == 200
        assert "Start" in start_response.text


class TestVotingWindow:
    """What the voter pages say before opening and after closing."""

    @pytest.mark.parametrize("path", ["/", "/vote"])
    def test_before_opening_the_pages_say_when_voting_opens_in_central_time(
        self, make_client: Callable[..., TestClient], path: str
    ) -> None:
        client = make_client(opens_at="2027-03-02T15:00:00Z", closes_at="2027-03-20T00:00:00Z")

        response = client.get(path)

        assert response.status_code == 200
        assert "not open yet" in response.text
        assert "Tuesday, March 2, 2027 at 9:00 AM CST" in response.text

    def test_a_blank_opening_time_says_voting_is_not_open_without_a_time(
        self, make_client: Callable[..., TestClient]
    ) -> None:
        client = make_client(opens_at="", closes_at="")

        response = client.get("/")

        assert "not open yet" in response.text
        assert " at " not in response.text.split("not open yet", 1)[1].split("</p>", 1)[0]

    def test_daylight_time_is_shown_as_central_daylight_time(self, make_client: Callable[..., TestClient]) -> None:
        client = make_client(opens_at="2027-06-02T14:00:00Z", closes_at="2027-06-20T00:00:00Z")

        assert "9:00 AM CDT" in client.get("/").text

    @pytest.mark.parametrize("path", ["/", "/vote", "/review"])
    def test_after_closing_every_page_says_voting_has_closed(
        self, make_client: Callable[..., TestClient], clock: Clock, path: str
    ) -> None:
        client = make_client()
        client.post("/start", headers=SAME_ORIGIN)
        clock.advance(timedelta(days=30))

        response = client.get(path)

        assert response.status_code == 200
        assert "Voting has closed, thank you" in response.text

    @pytest.mark.parametrize(
        ("opens_at", "closes_at"),
        [("2027-04-01T00:00:00Z", "2027-04-10T00:00:00Z"), ("2027-01-01T00:00:00Z", "2027-01-10T00:00:00Z")],
        ids=["not-open", "closed"],
    )
    def test_start_outside_the_window_is_refused(
        self,
        make_client: Callable[..., TestClient],
        session_factory: sessionmaker[Session],
        opens_at: str,
        closes_at: str,
    ) -> None:
        client = make_client(opens_at=opens_at, closes_at=closes_at)

        response = client.post("/start", headers=SAME_ORIGIN)

        assert response.status_code == 403
        assert voter_count(session_factory) == 0


class TestPageAssets:
    """Every page points only at files the app serves."""

    def test_every_reference_is_a_file_this_app_serves(self, make_client: Callable[..., TestClient]) -> None:
        client = make_client()
        start_page = client.get("/").text
        client.post("/start", headers=SAME_ORIGIN)
        vote_page = client.get("/vote").text
        references = re.findall(r'(?:href|src)="([^"#]+)"', start_page + vote_page)

        assert references
        for reference in references:
            assert reference.startswith("/static/"), reference
            assert client.get(reference).status_code == 200, reference


class TestHealth:
    """The health check, which also deletes address hashes that are due."""

    def test_health_returns_ok(self, make_client: Callable[..., TestClient]) -> None:
        client = make_client()

        assert client.get("/health").status_code == 200

    def test_health_works_after_voting_closes(self, make_client: Callable[..., TestClient], clock: Clock) -> None:
        client = make_client()
        clock.advance(timedelta(days=60))

        assert client.get("/health").status_code == 200

    def test_health_clears_address_hashes_once_they_are_due(
        self, make_client: Callable[..., TestClient], session_factory: sessionmaker[Session], clock: Clock
    ) -> None:
        client = make_client(closes_at="2027-03-15T00:00:00Z")
        client.post("/start", headers=SAME_ORIGIN)
        clock.advance(timedelta(days=22, hours=1))

        client.get("/health")

        with session_factory() as session:
            assert session.scalar(select(Voter.ip_hash)) is None

    def test_health_keeps_address_hashes_that_are_not_due(
        self, make_client: Callable[..., TestClient], session_factory: sessionmaker[Session], clock: Clock
    ) -> None:
        client = make_client(closes_at="2027-03-15T00:00:00Z")
        client.post("/start", headers=SAME_ORIGIN)
        clock.advance(timedelta(days=20))

        client.get("/health")

        with session_factory() as session:
            assert session.scalar(select(Voter.ip_hash)) is not None


class TestStartup:
    """The app refuses to start on bad data."""

    def test_a_talks_file_with_speaker_fields_stops_the_app(self, make_client: Callable[..., TestClient]) -> None:
        talks: list[dict[str, object]] = [
            {"code": "ZQ-001", "title": "Title", "description": "Text", "speakers": ["Invented Person"]}
        ]

        with pytest.raises(ContentError, match="speakers") as raised:
            make_client(talks=talks)

        assert "Invented Person" not in str(raised.value)


class TestDocsRoutes:
    """The interactive docs and the OpenAPI schema are off."""

    @pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
    def test_docs_routes_do_not_exist(self, make_client: Callable[..., TestClient], path: str) -> None:
        client = make_client()

        assert client.get(path).status_code == 404
