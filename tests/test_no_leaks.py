"""Tests that no public page or API response gives away a talk code, a result, or a request to another site."""

import re
from datetime import timedelta
from typing import TYPE_CHECKING

import pytest

from cfp_voting.voting.cards import public_card_id
from cfp_voting.voting.models import CardKind, Vote, VoteValue
from tests.voting.web import (
    KEY,
    SAME_ORIGIN,
    TALK_CODES,
    app_paths,
    cast_current,
    is_organizer_path,
    parse_page,
    public_paths,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from sqlalchemy.orm import Session, sessionmaker
    from starlette.testclient import TestClient

    from cfp_voting.voting.models import Voter
    from tests.conftest import Clock

RESULT_WORDS = ("ranking", "leaderboard", "tally", "standings")
QUESTION = '[[questions]]\nid = "first-timer"\ntext = "Is this your first PyTexas?"\nafter = 1\n'


# How many other voters answered each card. The numbers are far from anything a page shows on its
# own (three answers, eight talks), so one on a page is a result.
CARD_COUNTS = [
    *((CardKind.TALK, code, count) for code, count in zip(TALK_CODES, (23, 33, 35, 37, 41, 43, 47, 53), strict=True)),
    (CardKind.QUESTION, "first-timer", 59),
]
OTHER_VOTERS = max(count for _kind, _card_id, count in CARD_COUNTS)
OTHER_VOTES = sum(count for _kind, _card_id, count in CARD_COUNTS)
OWN_ANSWERS = 3

# A count with and without the voter's own vote, the number of voters, and the grand total as the
# voter's answers come in. A percentage is any number followed by a percent sign or the word percent.
RESULT_NUMBERS = {
    *(count + own for _kind, _card_id, count in CARD_COUNTS for own in (0, 1)),
    *(OTHER_VOTERS + own for own in (0, 1)),
    *(OTHER_VOTES + own for own in range(OWN_ANSWERS + 1)),
}
RESULT_NUMBER = re.compile(rf"\b(?:{'|'.join(map(str, sorted(RESULT_NUMBERS)))})\b|\d\s*(?:%|percent)")


@pytest.fixture
def voted_client(
    make_client: Callable[..., TestClient],
    seed_voter: Callable[..., Voter],
    session_factory: sessionmaker[Session],
    clock: Clock,
) -> TestClient:
    """Provide a client for a voter who has answered a talk, a question, and a skip.

    After the voter starts, other voters answer every talk and the question, as many times as
    CARD_COUNTS says, so whatever cards the voter is shown have a known count.

    Args:
        make_client: The app factory.
        seed_voter: The voter factory.
        session_factory: The factory for the test database.
        clock: The test clock, for the seeded votes' times.

    Returns:
        The client, holding the voter's cookie.
    """
    client = make_client(questions_toml=QUESTION)
    client.post("/start", headers=SAME_ORIGIN)
    with session_factory() as session:
        for voter_index in range(OTHER_VOTERS):
            voter = seed_voter(session, card_order=TALK_CODES)
            session.add_all(
                Vote(
                    voter_id=voter.id,
                    card_kind=kind,
                    card_id=card_id,
                    value=VoteValue.YES,
                    created_at=clock.now(),
                    updated_at=clock.now(),
                )
                for kind, card_id, count in CARD_COUNTS
                if count > voter_index
            )
        session.commit()
    for answer in ("yes", "super", "skip"):
        cast_current(client, answer)
    return client


class TestPublicPages:
    """Every route the app lists, read as a voter would, before, during, and after voting."""

    @pytest.mark.parametrize("days_from_start", [-2, 0, 30])
    def test_no_page_holds_a_talk_code_or_a_result(
        self, voted_client: TestClient, clock: Clock, days_from_start: int
    ) -> None:
        clock.advance(timedelta(days=days_from_start))
        paths = public_paths(voted_client)

        for path in paths:
            body = voted_client.get(path).text.lower()
            for code in TALK_CODES:
                assert code.lower() not in body, f"{path} holds {code}"
            for word in RESULT_WORDS:
                assert word not in body, f"{path} holds {word}"
            assert RESULT_NUMBER.search(body) is None, f"{path} holds a count or a percentage"

        assert {"/", "/vote", "/review", "/privacy", "/api/deck"} <= set(paths)

    @pytest.mark.parametrize("days_from_start", [-2, 0, 30])
    def test_no_page_loads_anything_from_another_site_or_runs_inline_code(
        self, voted_client: TestClient, clock: Clock, days_from_start: int
    ) -> None:
        clock.advance(timedelta(days=days_from_start))

        for path in public_paths(voted_client):
            response = voted_client.get(path)
            if not response.headers.get("content-type", "").startswith("text/html"):
                continue
            page = parse_page(response.text)
            assert page.inline_scripts == 0, path
            for tag, attributes in page.tags:
                assert not any(name.startswith("on") for name in attributes), f"{path}: {tag} has an event handler"
                loaded = [attributes.get("src"), attributes.get("href") if tag == "link" else None]
                for address in filter(None, loaded):
                    assert address.startswith("/") and not address.startswith("//"), f"{path}: {address}"


class TestApiResponses:
    """Votes and refusals name cards by public ID only."""

    def test_a_vote_a_refusal_and_an_undo_hold_no_talk_code(self, voted_client: TestClient) -> None:
        card = voted_client.get("/api/deck").json()["card"]
        vote = voted_client.put(f"/api/votes/{card['id']}", json={"value": "yes"}, headers=SAME_ORIGIN)
        answered = {
            attributes.get("data-card-id")
            for attributes, _label in parse_page(voted_client.get("/review").text).buttons
        }
        current_id = vote.json()["card"]["id"]
        stale_id = next(
            card_id
            for card_id in (public_card_id(CardKind.TALK, code, KEY) for code in TALK_CODES)
            if card_id not in answered and card_id != current_id
        )

        refusal = voted_client.put(f"/api/votes/{stale_id}", json={"value": "yes"}, headers=SAME_ORIGIN)
        undo = voted_client.post("/api/undo", headers=SAME_ORIGIN)

        assert refusal.status_code == 409
        for response in (vote, refusal, undo):
            for code in TALK_CODES:
                assert code not in response.text

    def test_the_refusal_of_a_sixth_cant_miss_it_holds_no_talk_code_or_result(
        self, make_client: Callable[..., TestClient]
    ) -> None:
        client = make_client()
        client.post("/start", headers=SAME_ORIGIN)
        for _pick in range(5):
            cast_current(client, "super")
        sixth = client.get("/api/deck").json()["card"]["id"]

        refusal = client.put(f"/api/votes/{sixth}", json={"value": "super"}, headers=SAME_ORIGIN)

        assert refusal.status_code == 409
        assert set(refusal.json()) == {"error", "picks", "state"}
        assert set(refusal.json()["picks"][0]) == {"id", "title"}
        for code in TALK_CODES:
            assert code not in refusal.text
        assert RESULT_NUMBER.search(refusal.text.lower()) is None


class TestOrganizerRoutes:
    """Talk codes and results are for organizers, so every /dashboard route needs the password."""

    def test_every_dashboard_route_refuses_a_request_with_no_password(self, voted_client: TestClient) -> None:
        paths = {path: methods for path, methods in app_paths(voted_client).items() if is_organizer_path(path)}

        assert "/dashboard" in paths
        for path, methods in paths.items():
            for method in methods:
                # A path parameter gets a stand-in value: the password check must come before anything reads it.
                concrete = re.sub(r"\{[^}]+\}", "1", path)
                response = voted_client.request(method, concrete, headers=SAME_ORIGIN)
                assert response.status_code == 401, f"{method} {path} answered {response.status_code} with no password"
                assert not any(code in response.text for code in TALK_CODES), f"{method} {path} holds a talk code"
