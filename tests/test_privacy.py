"""Tests for the privacy note."""

from datetime import timedelta
from typing import TYPE_CHECKING

import pytest

from cfp_voting.voting.service import COOKIE_DAYS_AFTER_CLOSING, COOKIE_DAYS_WHEN_OPEN_ENDED
from tests.voting.web import SAME_ORIGIN, parse_page, public_paths

if TYPE_CHECKING:
    from collections.abc import Callable

    from starlette.testclient import TestClient

    from tests.conftest import Clock

REPOSITORY = "https://github.com/pytexas/community-cfp-voting"


def privacy_text(client: TestClient) -> str:
    """Read the note as one string of text.

    Args:
        client: The client to ask.

    Returns:
        The visible text of /privacy, joined with spaces.
    """
    return " ".join(parse_page(client.get("/privacy").text).text)


class TestPrivacyPage:
    """The note is public, plain, and true to what the code stores."""

    @pytest.mark.parametrize("days_from_start", [-2, 0, 30])
    def test_it_works_before_during_and_after_voting_without_a_cookie(
        self, make_client: Callable[..., TestClient], clock: Clock, days_from_start: int
    ) -> None:
        client = make_client()
        clock.advance(timedelta(days=days_from_start))

        response = client.get("/privacy")

        assert response.status_code == 200
        assert "set-cookie" not in response.headers

    @pytest.mark.parametrize(
        ("days", "phrase"),
        [(3, "address is deleted 3 days after voting closes"), (1, "address is deleted 1 day after voting closes")],
    )
    def test_it_names_the_configured_days_before_address_hashes_are_deleted(
        self, make_client: Callable[..., TestClient], days: int, phrase: str
    ) -> None:
        client = make_client(numbers={"delete_ip_hashes_after_days": days})

        assert phrase in privacy_text(client)

    def test_it_says_nothing_is_deleted_while_voting_has_no_closing_time(
        self, make_client: Callable[..., TestClient]
    ) -> None:
        client = make_client(closes_at="")

        text = privacy_text(client)

        assert "no closing time" in text
        assert "scrambled address is deleted" not in text

    def test_it_says_the_address_is_scrambled_and_not_anonymous(self, make_client: Callable[..., TestClient]) -> None:
        text = privacy_text(make_client())

        assert "scrambled" in text
        assert "not anonymous" in text

    def test_it_says_votes_are_kept(self, make_client: Callable[..., TestClient]) -> None:
        assert "Your votes are kept" in privacy_text(make_client())

    def test_it_says_an_undone_vote_is_deleted(self, make_client: Callable[..., TestClient]) -> None:
        assert "undo a vote, it is deleted" in privacy_text(make_client())

    def test_it_says_when_you_started_and_last_visited_are_kept_with_your_votes(
        self, make_client: Callable[..., TestClient]
    ) -> None:
        text = privacy_text(make_client())

        assert "when you pressed Start and when you last visited" in text
        assert "keeps both with your votes" in text

    def test_it_gives_the_cookie_lifetimes_the_code_uses(self, make_client: Callable[..., TestClient]) -> None:
        text = privacy_text(make_client())

        assert f"{COOKIE_DAYS_AFTER_CLOSING} days after voting closes" in text
        assert f"{COOKIE_DAYS_WHEN_OPEN_ENDED} days" in text

    def test_it_links_to_the_repository(self, make_client: Callable[..., TestClient]) -> None:
        page = parse_page(make_client().get("/privacy").text)

        assert REPOSITORY in [attributes.get("href") for tag, attributes in page.tags if tag == "a"]


class TestPrivacyLink:
    """Every public page links to the note."""

    @pytest.mark.parametrize("days_from_start", [-2, 0, 30])
    def test_every_page_in_the_route_list_links_to_it(
        self, make_client: Callable[..., TestClient], clock: Clock, days_from_start: int
    ) -> None:
        client = make_client()
        client.post("/start", headers=SAME_ORIGIN)
        clock.advance(timedelta(days=days_from_start))
        checked = 0

        for path in public_paths(client):
            response = client.get(path)
            if response.headers.get("content-type", "").startswith("text/html") and response.status_code == 200:
                links = [attributes.get("href") for tag, attributes in parse_page(response.text).tags if tag == "a"]
                assert "/privacy" in links, path
                checked += 1

        assert checked >= 3

    def test_the_slow_down_page_links_to_it(self, make_client: Callable[..., TestClient]) -> None:
        client = make_client(numbers={"requests_per_minute": 1})
        client.get("/privacy")

        response = client.get("/privacy")

        assert response.status_code == 429
        assert "/privacy" in [
            attributes.get("href") for tag, attributes in parse_page(response.text).tags if tag == "a"
        ]
