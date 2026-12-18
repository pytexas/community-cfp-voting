"""Tests for the dashboard page."""

from datetime import timedelta
from typing import TYPE_CHECKING

import pytest

from cfp_voting.voting.models import CardKind, FlagReason, VoteValue
from tests.dashboard.web import basic_auth, read_form, table_rows
from tests.voting.web import DASHBOARD_PASSWORD, parse_page

if TYPE_CHECKING:
    from collections.abc import Callable

    from sqlalchemy.orm import Session, sessionmaker
    from starlette.testclient import TestClient

    from tests.conftest import Clock

YES = VoteValue.YES
NO = VoteValue.NO
SUPER = VoteValue.SUPER
SKIP = VoteValue.SKIP
LOGIN = basic_auth(DASHBOARD_PASSWORD)
QUESTIONS = (
    '[[questions]]\nid = "first-timer"\ntext = "Is this your first PyTexas?"\n'
    '[[questions]]\nid = "workshops"\ntext = "Would you join a workshop day?"\n'
)

# Four talks whose counts differ in every column, so each sort has one right order.
# Scores, worked from the Wilson bound: ZQ-002 6 of 6 is 0.61, ZQ-001 6 of 8 is 0.41, ZQ-004 2 of 3 is 0.21,
# ZQ-003 2 of 8 is 0.07, so the ranks are 002, 001, 004, 003.
TALKS = [
    {"code": "ZQ-001", "title": "Delta Talk", "description": "About delta."},
    {"code": "ZQ-002", "title": "Alpha Talk", "description": "About alpha."},
    {"code": "ZQ-003", "title": "Charlie Talk", "description": "About charlie."},
    {"code": "ZQ-004", "title": "Bravo Talk", "description": "About bravo."},
]
COUNTS = {
    "ZQ-001": {SUPER: 0, YES: 6, NO: 2, SKIP: 5},
    "ZQ-002": {SUPER: 3, YES: 3, NO: 0, SKIP: 1},
    "ZQ-003": {SUPER: 1, YES: 1, NO: 6, SKIP: 3},
    "ZQ-004": {SUPER: 0, YES: 2, NO: 1, SKIP: 0},
}
ORDERS = {
    ("rank", "asc"): ["ZQ-002", "ZQ-001", "ZQ-004", "ZQ-003"],
    ("rank", "desc"): ["ZQ-003", "ZQ-004", "ZQ-001", "ZQ-002"],
    ("code", "asc"): ["ZQ-001", "ZQ-002", "ZQ-003", "ZQ-004"],
    ("code", "desc"): ["ZQ-004", "ZQ-003", "ZQ-002", "ZQ-001"],
    ("title", "asc"): ["ZQ-002", "ZQ-004", "ZQ-003", "ZQ-001"],
    ("title", "desc"): ["ZQ-001", "ZQ-003", "ZQ-004", "ZQ-002"],
    # ZQ-001 and ZQ-004 tie on 0, and rank breaks the tie the same way in both directions.
    ("cant_miss_it", "asc"): ["ZQ-001", "ZQ-004", "ZQ-003", "ZQ-002"],
    ("cant_miss_it", "desc"): ["ZQ-002", "ZQ-003", "ZQ-001", "ZQ-004"],
    ("would_go", "asc"): ["ZQ-003", "ZQ-004", "ZQ-002", "ZQ-001"],
    ("would_go", "desc"): ["ZQ-001", "ZQ-002", "ZQ-004", "ZQ-003"],
    ("not_for_me", "asc"): ["ZQ-002", "ZQ-004", "ZQ-001", "ZQ-003"],
    ("not_for_me", "desc"): ["ZQ-003", "ZQ-001", "ZQ-004", "ZQ-002"],
    ("skipped", "asc"): ["ZQ-004", "ZQ-002", "ZQ-003", "ZQ-001"],
    ("skipped", "desc"): ["ZQ-001", "ZQ-003", "ZQ-002", "ZQ-004"],
    ("share", "asc"): ["ZQ-003", "ZQ-004", "ZQ-001", "ZQ-002"],
    ("share", "desc"): ["ZQ-002", "ZQ-001", "ZQ-004", "ZQ-003"],
}


@pytest.fixture
def client(
    make_client: Callable[..., TestClient], session_factory: sessionmaker[Session], seed_many: Callable[..., None]
) -> TestClient:
    """Provide a client on an app with four talks, two questions, and known votes.

    Besides the clean votes in COUNTS there are three flagged voters: two "Not for me" on ZQ-004
    for a shared address and one "Can't miss it" on ZQ-004 for speed, and one flagged No on a question.

    Args:
        make_client: The app factory.
        session_factory: The factory for the test database.
        seed_many: The function that casts many votes at once.

    Returns:
        A client for the app.
    """
    app_client = make_client(talks=TALKS, questions_toml=QUESTIONS)
    with session_factory() as session:
        for code, answers in COUNTS.items():
            seed_many(session, code, answers)
        seed_many(session, "ZQ-004", {NO: 2}, flag=FlagReason.SHARED_IP)
        seed_many(session, "ZQ-004", {SUPER: 1}, flag=FlagReason.SPEED)
        seed_many(session, "first-timer", {YES: 5, NO: 2}, kind=CardKind.QUESTION)
        seed_many(session, "first-timer", {NO: 1}, kind=CardKind.QUESTION, flag=FlagReason.SPEED)
        session.commit()
    return app_client


def codes_on_page(response_text: str) -> list[str]:
    """Read the talk codes from the results table, top to bottom.

    Args:
        response_text: The page source.

    Returns:
        The codes in row order.
    """
    return [row[1] for row in table_rows(response_text, "talk-table")]


def hrefs(response_text: str) -> list[str]:
    """List every link on a page.

    Args:
        response_text: The page source.

    Returns:
        The href of each link that has one.
    """
    return [
        attributes["href"] for tag, attributes in parse_page(response_text).tags if tag == "a" and attributes["href"]
    ]


def flagged_switch(html: str) -> tuple[dict[str, str], str]:
    """Find the switch for flagged voters.

    Args:
        html: The dashboard's page source.

    Returns:
        The switch's attributes and its visible label.
    """
    (switch,) = [
        ({name: value or "" for name, value in attributes.items()}, label)
        for attributes, label in parse_page(html).buttons
        if attributes.get("role") == "switch"
    ]
    return switch


def press_flagged_switch(client: TestClient, html: str) -> str:
    """Send what a browser sends when the switch is pressed: the form's hidden values and the button's own.

    Args:
        client: The app client.
        html: The dashboard's page source, holding the switch.

    Returns:
        The page source of the dashboard the press loads.
    """
    attributes, _label = flagged_switch(html)
    fields = {**read_form(html, "flag-form").values, attributes["name"]: attributes["value"]}
    response = client.get("/dashboard", params=fields, headers=LOGIN)
    response.raise_for_status()
    return response.text


class TestContent:
    """The page shows the totals, the ranked table with codes, and the question results."""

    def test_the_ranked_table_has_a_row_per_talk_with_its_code_and_counts(self, client: TestClient) -> None:
        response = client.get("/dashboard", headers=LOGIN)

        assert table_rows(response.text, "talk-table") == [
            ["1", "ZQ-002", "Alpha Talk", "3", "3", "0", "1", "100%"],
            ["2", "ZQ-001", "Delta Talk", "0", "6", "2", "5", "75%"],
            ["3", "ZQ-004", "Bravo Talk", "0", "2", "1", "0", "67%"],
            ["4", "ZQ-003", "Charlie Talk", "1", "1", "6", "3", "25%"],
        ]

    def test_the_totals_cover_voters_votes_and_votes_per_talk(self, client: TestClient) -> None:
        text = " ".join(parse_page(client.get("/dashboard", headers=LOGIN).text).text)

        # 34 clean voters answered talks and 7 answered the first question. The 9 skips are not votes: 25 are.
        assert "Voters 41" in text
        assert "Votes 25" in text
        assert "Votes per talk 6.25" in text

    def test_the_five_least_voted_talks_are_listed_with_their_codes(self, client: TestClient) -> None:
        text = " ".join(parse_page(client.get("/dashboard", headers=LOGIN).text).text)

        assert "Least Voted Talks ZQ-004" in text

    def test_each_question_shows_its_yes_no_and_super_yes_counts(self, client: TestClient) -> None:
        rows = table_rows(client.get("/dashboard", headers=LOGIN).text, "question-table")

        assert rows == [
            ["Is this your first PyTexas?", "5", "2", "0"],
            ["Would you join a workshop day?", "0", "0", "0"],
        ]

    def test_with_no_questions_the_page_says_so(self, make_client: Callable[..., TestClient]) -> None:
        response = make_client().get("/dashboard", headers=LOGIN)

        assert "No community questions are set." in response.text
        assert table_rows(response.text, "question-table") == []

    def test_titles_and_questions_are_escaped(
        self, make_client: Callable[..., TestClient], session_factory: sessionmaker[Session]
    ) -> None:
        talks = [{"code": "ZQ-001", "title": "<script>alert(1)</script>", "description": "About it."}]
        questions = '[[questions]]\nid = "odd"\ntext = "<b>Bold</b> & more?"\n'

        response = make_client(talks=talks, questions_toml=questions).get("/dashboard", headers=LOGIN)

        assert "<script>alert(1)</script>" not in response.text
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in response.text
        assert "<b>Bold</b>" not in response.text
        assert "&lt;b&gt;Bold&lt;/b&gt; &amp; more?" in response.text


class TestFlaggedSwitch:
    """Flagged voters are out by default, in when the switch is on, and always counted."""

    def test_by_default_they_are_out_and_the_page_says_so(self, client: TestClient) -> None:
        response = client.get("/dashboard", headers=LOGIN)
        row = next(row for row in table_rows(response.text, "talk-table") if row[1] == "ZQ-004")

        assert row[3:7] == ["0", "2", "1", "0"]
        assert "Flagged voters are left out." in response.text

    def test_include_flagged_changes_the_numbers_and_the_page_says_so(self, client: TestClient) -> None:
        response = client.get("/dashboard?include_flagged=true", headers=LOGIN)
        row = next(row for row in table_rows(response.text, "talk-table") if row[1] == "ZQ-004")

        assert row[3:7] == ["1", "2", "3", "0"]
        assert "Flagged voters are included." in response.text
        assert table_rows(response.text, "question-table")[0] == ["Is this your first PyTexas?", "5", "3", "0"]

    @pytest.mark.parametrize("query", ["", "?include_flagged=true"])
    def test_the_number_of_flagged_voters_is_shown_by_reason_either_way(self, client: TestClient, query: str) -> None:
        text = " ".join(parse_page(client.get(f"/dashboard{query}", headers=LOGIN).text).text)

        assert "Shared address 2" in text
        assert "Too fast 2" in text

    @pytest.mark.parametrize(("query", "checked"), [("", "false"), ("?include_flagged=true", "true")])
    def test_it_is_a_switch_named_for_what_it_does_and_marked_with_its_state(
        self, client: TestClient, query: str, checked: str
    ) -> None:
        attributes, label = flagged_switch(client.get(f"/dashboard{query}", headers=LOGIN).text)

        assert attributes["role"] == "switch"
        assert attributes["aria-checked"] == checked
        assert attributes["type"] == "submit"
        assert label == "Include flagged voters"

    @pytest.mark.parametrize(
        ("query", "sentence"),
        [("", "Flagged voters are left out."), ("?include_flagged=true", "Flagged voters are included.")],
    )
    def test_the_state_is_also_said_in_words_that_the_switch_points_to(
        self, client: TestClient, query: str, sentence: str
    ) -> None:
        html = client.get(f"/dashboard{query}", headers=LOGIN).text
        attributes, _label = flagged_switch(html)

        assert f'<p id="{attributes["aria-describedby"]}">{sentence}</p>' in html

    def test_pressing_it_when_off_includes_flagged_voters_and_keeps_the_sort_and_direction(
        self, client: TestClient
    ) -> None:
        before = client.get("/dashboard?sort=title&direction=desc", headers=LOGIN).text

        after = press_flagged_switch(client, before)

        assert flagged_switch(after)[0]["aria-checked"] == "true"
        assert "Flagged voters are included." in after
        assert next(row for row in table_rows(after, "talk-table") if row[1] == "ZQ-004")[3:7] == ["1", "2", "3", "0"]
        assert codes_on_page(after) == ORDERS["title", "desc"]
        assert "/dashboard?sort=title&direction=asc&include_flagged=true" in hrefs(after)

    def test_pressing_it_when_on_leaves_flagged_voters_out_and_keeps_the_sort_and_direction(
        self, client: TestClient
    ) -> None:
        before = client.get("/dashboard?sort=title&direction=desc&include_flagged=true", headers=LOGIN).text

        after = press_flagged_switch(client, before)

        assert flagged_switch(after)[0]["aria-checked"] == "false"
        assert "Flagged voters are left out." in after
        assert next(row for row in table_rows(after, "talk-table") if row[1] == "ZQ-004")[3:7] == ["0", "2", "1", "0"]
        assert codes_on_page(after) == ORDERS["title", "desc"]
        assert "/dashboard?sort=title&direction=asc" in hrefs(after)

    def test_pressing_it_twice_comes_back_to_the_first_page(self, client: TestClient) -> None:
        first = client.get("/dashboard?sort=share&direction=desc", headers=LOGIN).text

        assert press_flagged_switch(client, press_flagged_switch(client, first)) == first


class TestSorting:
    """Every column sorts both ways with rank as the tie-breaker, and the links keep the other choices."""

    @pytest.mark.parametrize(("column", "direction"), list(ORDERS))
    def test_each_column_sorts_in_each_direction(self, client: TestClient, column: str, direction: str) -> None:
        response = client.get(f"/dashboard?sort={column}&direction={direction}", headers=LOGIN)

        assert codes_on_page(response.text) == ORDERS[column, direction]

    def test_the_default_is_rank_with_the_best_first(self, client: TestClient) -> None:
        assert codes_on_page(client.get("/dashboard", headers=LOGIN).text) == ORDERS["rank", "asc"]

    @pytest.mark.parametrize("query", ["sort=votes", "sort=", "direction=sideways", "include_flagged=maybe"])
    def test_an_unknown_choice_is_a_422(self, client: TestClient, query: str) -> None:
        assert client.get(f"/dashboard?{query}", headers=LOGIN).status_code == 422

    def test_a_column_link_keeps_the_flagged_switch_and_asks_for_the_other_direction_on_the_current_column(
        self, client: TestClient
    ) -> None:
        links = hrefs(client.get("/dashboard?sort=share&direction=desc&include_flagged=true", headers=LOGIN).text)

        assert "/dashboard?sort=share&direction=asc&include_flagged=true" in links
        assert "/dashboard?sort=code&direction=asc&include_flagged=true" in links
        assert "/dashboard?sort=would_go&direction=desc&include_flagged=true" in links

    def test_the_sorted_column_is_marked_for_screen_readers(self, client: TestClient) -> None:
        page = parse_page(client.get("/dashboard?sort=share&direction=desc", headers=LOGIN).text)
        marks = [attributes["aria-sort"] for tag, attributes in page.tags if tag == "th" and "aria-sort" in attributes]

        assert marks.count("descending") == 1
        assert marks.count("ascending") == 0


class TestVotingWindow:
    """The dashboard works whatever state voting is in."""

    @pytest.mark.parametrize("days_from_start", [-2, 0, 30])
    def test_it_opens_before_voting_while_open_and_after_closing(
        self, client: TestClient, clock: Clock, days_from_start: int
    ) -> None:
        clock.advance(timedelta(days=days_from_start))

        response = client.get("/dashboard", headers=LOGIN)

        assert response.status_code == 200
        assert codes_on_page(response.text) == ORDERS["rank", "asc"]
