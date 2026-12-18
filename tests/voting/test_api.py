"""Tests for the voting API: deck, vote, and undo."""

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import delete, func, select

from cfp_voting.voting import router
from cfp_voting.voting.models import Vote, Voter
from cfp_voting.voting.service import record_vote
from tests.voting.web import COOKIE_NAME, OTHER_ORIGIN, SAME_ORIGIN, TALK_CODES, cookie_expiry

if TYPE_CHECKING:
    from collections.abc import Callable

    from sqlalchemy.ext.asyncio import AsyncSession
    from sqlalchemy.orm import Session, sessionmaker
    from starlette.testclient import TestClient

    from cfp_voting.content.models import Content
    from cfp_voting.voting.cards import CardLookup
    from cfp_voting.voting.models import VoteValue
    from cfp_voting.voting.service import DeckState
    from tests.conftest import Clock

QUESTION_TOML = '\n[[questions]]\nid = "first-timer"\ntext = "Is this your first PyTexas?"\nafter = 0\n'


def started(make_client: Callable[..., TestClient], **options: object) -> TestClient:
    """Make a client that has already pressed Start.

    Args:
        make_client: The client factory.
        **options: Passed to the factory.

    Returns:
        A client holding a voter cookie.
    """
    client = make_client(**options)
    client.post("/start", headers=SAME_ORIGIN)
    return client


def vote_count(session_factory: sessionmaker[Session]) -> int:
    """Count the votes in the database.

    Args:
        session_factory: The factory for the test database.

    Returns:
        The number of vote rows.
    """
    with session_factory() as session:
        return session.scalar(select(func.count()).select_from(Vote)) or 0


class TestDeck:
    """GET /api/deck."""

    def test_returns_the_current_card_and_the_counts(self, make_client: Callable[..., TestClient]) -> None:
        client = started(make_client)

        body = client.get("/api/deck", headers=SAME_ORIGIN).json()

        assert body["card"]["id"].startswith("t-")
        assert body["card"]["kind"] == "talk"
        assert body["card"]["title"].startswith("Invented Talk")
        assert "About topic" in body["card"]["description_html"]
        assert body["seen_count"] == 0
        assert body["total_talks"] == len(TALK_CODES)
        assert body["super_votes_left"] == 5
        assert body["can_undo"] is False
        assert body["finished"] is False

    def test_no_talk_code_appears_anywhere_in_a_response(self, make_client: Callable[..., TestClient]) -> None:
        client = started(make_client)
        bodies = [client.get("/api/deck", headers=SAME_ORIGIN).text]
        for _ in TALK_CODES:
            card_id = client.get("/api/deck", headers=SAME_ORIGIN).json()["card"]["id"]
            bodies.append(client.put(f"/api/votes/{card_id}", json={"value": "yes"}, headers=SAME_ORIGIN).text)
        bodies.append(client.post("/api/undo", headers=SAME_ORIGIN).text)
        bodies.append(client.put("/api/votes/anything", json={"value": "yes"}, headers=SAME_ORIGIN).text)
        bodies.append(client.put("/api/votes/anything", json={"value": "bogus"}, headers=SAME_ORIGIN).text)

        for body in bodies:
            assert not any(code in body for code in TALK_CODES)

    def test_does_not_refresh_the_cookie(self, make_client: Callable[..., TestClient]) -> None:
        client = started(make_client)

        assert "set-cookie" not in client.get("/api/deck", headers=SAME_ORIGIN).headers

    def test_a_description_comes_back_as_safe_html(self, make_client: Callable[..., TestClient]) -> None:
        talks: list[dict[str, object]] = [
            {"code": "ZQ-001", "title": "One", "description": "Some **bold** words <script>alert(1)</script>"}
        ]
        client = started(make_client, talks=talks)

        html = client.get("/api/deck", headers=SAME_ORIGIN).json()["card"]["description_html"]

        assert "<strong>bold</strong>" in html
        assert "<script>" not in html
        assert "&lt;script&gt;" in html

    def test_a_talk_card_lists_its_four_choices_and_a_question_card_has_no_skip(
        self, make_client: Callable[..., TestClient]
    ) -> None:
        client = started(make_client, questions_toml=QUESTION_TOML)

        question = client.get("/api/deck", headers=SAME_ORIGIN).json()["card"]
        client.put(f"/api/votes/{question['id']}", json={"value": "yes"}, headers=SAME_ORIGIN)
        talk = client.get("/api/deck", headers=SAME_ORIGIN).json()["card"]

        assert talk["choices"] == [
            {"value": "yes", "label": "I'd go"},
            {"value": "no", "label": "Not for me"},
            {"value": "super", "label": "Can't miss it"},
            {"value": "skip", "label": "Skip"},
        ]
        assert question["choices"] == [
            {"value": "yes", "label": "Yes"},
            {"value": "no", "label": "No"},
            {"value": "super", "label": "Super yes"},
        ]

    def test_a_question_card_comes_back_with_its_text_as_the_title(
        self, make_client: Callable[..., TestClient]
    ) -> None:
        client = started(make_client, questions_toml=QUESTION_TOML)

        card = client.get("/api/deck", headers=SAME_ORIGIN).json()["card"]

        assert card["kind"] == "question"
        assert card["id"] == "q-first-timer"
        assert card["title"] == "Is this your first PyTexas?"


class TestVoteRoute:
    """PUT /api/votes/{card_id}."""

    def test_saves_the_vote_and_returns_the_next_state(
        self, make_client: Callable[..., TestClient], session_factory: sessionmaker[Session]
    ) -> None:
        client = started(make_client)
        first = client.get("/api/deck", headers=SAME_ORIGIN).json()["card"]["id"]

        response = client.put(f"/api/votes/{first}", json={"value": "yes"}, headers=SAME_ORIGIN)

        body = response.json()
        assert response.status_code == 200
        assert body["card"]["id"] != first
        assert body["seen_count"] == 1
        assert body["can_undo"] is True
        assert vote_count(session_factory) == 1

    def test_repeating_the_same_vote_returns_the_same_state(
        self, make_client: Callable[..., TestClient], session_factory: sessionmaker[Session]
    ) -> None:
        client = started(make_client)
        first = client.get("/api/deck", headers=SAME_ORIGIN).json()["card"]["id"]
        once = client.put(f"/api/votes/{first}", json={"value": "yes"}, headers=SAME_ORIGIN)

        twice = client.put(f"/api/votes/{first}", json={"value": "yes"}, headers=SAME_ORIGIN)

        assert twice.status_code == 200
        assert twice.json() == once.json()
        assert vote_count(session_factory) == 1

    def test_an_unknown_card_is_404(self, make_client: Callable[..., TestClient]) -> None:
        client = started(make_client)

        response = client.put("/api/votes/t-0000000000000000", json={"value": "yes"}, headers=SAME_ORIGIN)

        assert response.status_code == 404
        assert response.json() == {"error": "unknown_card"}

    def test_a_talk_code_is_not_a_card_id(self, make_client: Callable[..., TestClient]) -> None:
        client = started(make_client)

        response = client.put(f"/api/votes/{TALK_CODES[0]}", json={"value": "yes"}, headers=SAME_ORIGIN)

        assert response.status_code == 404

    def test_an_invalid_value_is_422_and_repeats_no_cookie(self, make_client: Callable[..., TestClient]) -> None:
        client = started(make_client)
        card_id = client.get("/api/deck", headers=SAME_ORIGIN).json()["card"]["id"]
        token = client.cookies[COOKIE_NAME]

        response = client.put(f"/api/votes/{card_id}", json={"value": "maybe"}, headers=SAME_ORIGIN)

        assert response.status_code == 422
        assert token not in response.text

    def test_a_card_that_is_not_current_is_409_with_the_current_state(
        self, make_client: Callable[..., TestClient], session_factory: sessionmaker[Session]
    ) -> None:
        client = started(make_client)
        current = client.get("/api/deck", headers=SAME_ORIGIN).json()
        other = client.put(f"/api/votes/{current['card']['id']}", json={"value": "yes"}, headers=SAME_ORIGIN).json()
        client.post("/api/undo", headers=SAME_ORIGIN)

        response = client.put(f"/api/votes/{other['card']['id']}", json={"value": "yes"}, headers=SAME_ORIGIN)

        body = response.json()
        assert response.status_code == 409
        assert body["error"] == "card_not_current"
        assert body["state"] == current
        assert vote_count(session_factory) == 0

    def test_a_sixth_super_vote_is_409_with_the_picks(self, make_client: Callable[..., TestClient]) -> None:
        client = started(make_client)
        picks = []
        for _ in range(5):
            card = client.get("/api/deck", headers=SAME_ORIGIN).json()["card"]
            picks.append({"id": card["id"], "title": card["title"]})
            client.put(f"/api/votes/{card['id']}", json={"value": "super"}, headers=SAME_ORIGIN)
        sixth = client.get("/api/deck", headers=SAME_ORIGIN).json()["card"]["id"]

        response = client.put(f"/api/votes/{sixth}", json={"value": "super"}, headers=SAME_ORIGIN)

        state = client.get("/api/deck", headers=SAME_ORIGIN).json()
        assert response.status_code == 409
        assert response.json() == {"error": "super_votes_spent", "picks": picks, "state": state}
        assert state["super_votes_left"] == 0
        assert state["card"]["id"] == sixth
        assert not any(code in response.text for code in TALK_CODES)

    def test_a_skip_on_a_question_is_422(self, make_client: Callable[..., TestClient]) -> None:
        client = started(make_client, questions_toml=QUESTION_TOML)

        response = client.put("/api/votes/q-first-timer", json={"value": "skip"}, headers=SAME_ORIGIN)

        assert response.status_code == 422
        assert response.json() == {"error": "value_not_allowed"}

    def test_voting_refreshes_the_cookie_expiry_and_keeps_the_token(
        self, make_client: Callable[..., TestClient], clock: Clock
    ) -> None:
        client = started(make_client, closes_at="")
        token = client.cookies[COOKIE_NAME]
        card_id = client.get("/api/deck", headers=SAME_ORIGIN).json()["card"]["id"]
        clock.advance(timedelta(days=10))

        response = client.put(f"/api/votes/{card_id}", json={"value": "yes"}, headers=SAME_ORIGIN)

        assert cookie_expiry(response) == clock.now() + timedelta(days=180)
        assert f"{COOKIE_NAME}={token}" in response.headers["set-cookie"]

    def test_a_cookie_after_closing_is_refreshed_to_30_days_past_closing(
        self, make_client: Callable[..., TestClient]
    ) -> None:
        client = started(make_client, closes_at="2027-03-15T00:00:00Z")
        card_id = client.get("/api/deck", headers=SAME_ORIGIN).json()["card"]["id"]

        response = client.put(f"/api/votes/{card_id}", json={"value": "yes"}, headers=SAME_ORIGIN)

        assert cookie_expiry(response) == datetime(2027, 4, 14, tzinfo=UTC)

    def test_a_failure_after_the_vote_is_saved_rolls_it_back(
        self,
        make_client: Callable[..., TestClient],
        session_factory: sessionmaker[Session],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        client = started(make_client, raise_server_exceptions=False)
        card_id = client.get("/api/deck", headers=SAME_ORIGIN).json()["card"]["id"]

        async def save_then_fail(
            session: AsyncSession,
            content: Content,
            lookup: CardLookup,
            voter: Voter,
            card_id: str,
            value: VoteValue,
            now: datetime,
        ) -> DeckState:
            """Save the vote as the real service does, then fail as a dropped connection would.

            Args:
                session: The request's session.
                content: The loaded talks and config.
                lookup: The cards.
                voter: The voter.
                card_id: The public card ID.
                value: The vote.
                now: The current time.

            Raises:
                RuntimeError: Always, after the vote is saved.
            """
            await record_vote(session, content, lookup, voter, card_id, value, now)
            raise RuntimeError("the connection dropped")

        monkeypatch.setattr(router, "record_vote", save_then_fail)

        response = client.put(f"/api/votes/{card_id}", json={"value": "yes"}, headers=SAME_ORIGIN)

        assert response.status_code == 500
        assert vote_count(session_factory) == 0


class TestUndoRoute:
    """POST /api/undo."""

    def test_returns_the_previous_card(self, make_client: Callable[..., TestClient]) -> None:
        client = started(make_client)
        first = client.get("/api/deck", headers=SAME_ORIGIN).json()
        client.put(f"/api/votes/{first['card']['id']}", json={"value": "no"}, headers=SAME_ORIGIN)

        response = client.post("/api/undo", headers=SAME_ORIGIN)

        assert response.status_code == 200
        assert response.json() == first


class TestEveryRoute:
    """The checks every API route makes, in the same order."""

    ROUTES = [("GET", "/api/deck"), ("PUT", "/api/votes/t-0000000000000000"), ("POST", "/api/undo")]

    @staticmethod
    def send(client: TestClient, method: str, path: str, headers: dict[str, str]) -> int:
        """Send one request and return its status.

        Args:
            client: The client to send with.
            method: The HTTP method.
            path: The path.
            headers: The request headers.

        Returns:
            The status code.
        """
        return client.request(method, path, json={"value": "yes"}, headers=headers).status_code

    @pytest.mark.parametrize(("method", "path"), ROUTES)
    def test_no_cookie_is_401(self, make_client: Callable[..., TestClient], method: str, path: str) -> None:
        client = make_client()

        assert self.send(client, method, path, SAME_ORIGIN) == 401

    @pytest.mark.parametrize(("method", "path"), ROUTES)
    def test_a_malformed_cookie_is_401(self, make_client: Callable[..., TestClient], method: str, path: str) -> None:
        client = make_client()
        client.cookies.set(COOKIE_NAME, "x" * 5000)

        assert self.send(client, method, path, SAME_ORIGIN) == 401

    @pytest.mark.parametrize(("method", "path"), ROUTES)
    def test_a_deleted_voter_is_401(
        self, make_client: Callable[..., TestClient], session_factory: sessionmaker[Session], method: str, path: str
    ) -> None:
        client = started(make_client)
        with session_factory() as session:
            session.execute(delete(Voter))
            session.commit()

        assert self.send(client, method, path, SAME_ORIGIN) == 401

    @pytest.mark.parametrize(("method", "path"), ROUTES)
    def test_another_site_is_403_even_with_a_valid_cookie(
        self, make_client: Callable[..., TestClient], method: str, path: str
    ) -> None:
        client = started(make_client)

        assert self.send(client, method, path, OTHER_ORIGIN) == 403

    @pytest.mark.parametrize(("method", "path"), [route for route in ROUTES if route[0] != "GET"])
    def test_a_change_without_an_origin_is_403(
        self, make_client: Callable[..., TestClient], method: str, path: str
    ) -> None:
        client = started(make_client)

        assert self.send(client, method, path, {}) == 403

    def test_a_read_without_an_origin_is_allowed_because_browsers_leave_it_off(
        self, make_client: Callable[..., TestClient]
    ) -> None:
        client = started(make_client)

        assert client.get("/api/deck").status_code == 200

    @pytest.mark.parametrize(("method", "path"), ROUTES)
    @pytest.mark.parametrize(
        ("opens_at", "closes_at"),
        [("2027-04-01T00:00:00Z", "2027-04-10T00:00:00Z"), ("2027-01-01T00:00:00Z", "2027-01-10T00:00:00Z")],
        ids=["not-open", "closed"],
    )
    def test_outside_the_window_is_403_before_the_voter_is_checked(
        self, make_client: Callable[..., TestClient], method: str, path: str, opens_at: str, closes_at: str
    ) -> None:
        client = make_client(opens_at=opens_at, closes_at=closes_at)

        assert self.send(client, method, path, SAME_ORIGIN) == 403

    def test_the_origin_is_checked_before_the_window(self, make_client: Callable[..., TestClient]) -> None:
        client = make_client(opens_at="2027-04-01T00:00:00Z", closes_at="2027-04-10T00:00:00Z")

        response = client.post("/api/undo", headers=OTHER_ORIGIN)

        assert response.json() == {"error": "forbidden_origin"}

    def test_the_window_is_checked_before_the_voter(self, make_client: Callable[..., TestClient]) -> None:
        client = make_client(opens_at="2027-04-01T00:00:00Z", closes_at="2027-04-10T00:00:00Z")

        response = client.post("/api/undo", headers=SAME_ORIGIN)

        assert response.json() == {"error": "voting_not_open"}

    def test_a_closed_window_has_its_own_error(self, make_client: Callable[..., TestClient]) -> None:
        client = make_client(opens_at="2027-01-01T00:00:00Z", closes_at="2027-01-10T00:00:00Z")

        assert client.post("/api/undo", headers=SAME_ORIGIN).json() == {"error": "voting_closed"}

    def test_the_voter_is_checked_before_the_card(self, make_client: Callable[..., TestClient]) -> None:
        client = make_client()

        response = client.put("/api/votes/t-0000000000000000", json={"value": "yes"}, headers=SAME_ORIGIN)

        assert response.status_code == 401
        assert response.json() == {"error": "no_voter"}

    def test_voting_closing_mid_session_stops_the_next_vote(
        self, make_client: Callable[..., TestClient], clock: Clock, session_factory: sessionmaker[Session]
    ) -> None:
        client = started(make_client)
        card_id = client.get("/api/deck", headers=SAME_ORIGIN).json()["card"]["id"]
        clock.advance(timedelta(days=30))

        response = client.put(f"/api/votes/{card_id}", json={"value": "yes"}, headers=SAME_ORIGIN)

        assert response.status_code == 403
        assert vote_count(session_factory) == 0
