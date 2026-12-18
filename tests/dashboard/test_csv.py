"""Tests for the results CSV."""

import csv
from datetime import timedelta
from io import StringIO
from typing import TYPE_CHECKING

import pytest

from cfp_voting.dashboard.export import spreadsheet_safe
from cfp_voting.voting.models import FlagReason, VoteValue
from tests.dashboard.test_pages import COUNTS, TALKS
from tests.dashboard.web import basic_auth, table_rows
from tests.voting.web import DASHBOARD_PASSWORD

if TYPE_CHECKING:
    from collections.abc import Callable

    from sqlalchemy.orm import Session, sessionmaker
    from starlette.testclient import TestClient

    from tests.conftest import Clock

LOGIN = basic_auth(DASHBOARD_PASSWORD)
HEADER = ["rank", "code", "title", "cant_miss_it", "would_go", "not_for_me", "skipped", "share", "score"]


def read_csv(content: bytes) -> list[list[str]]:
    """Read CSV bytes the way a spreadsheet does, dropping the byte order mark.

    Args:
        content: The response body.

    Returns:
        The rows, each a list of cell texts.
    """
    return list(csv.reader(StringIO(content.decode("utf-8-sig"), newline="")))


@pytest.fixture
def client(
    make_client: Callable[..., TestClient], session_factory: sessionmaker[Session], seed_many: Callable[..., None]
) -> TestClient:
    """Provide a client on an app with four talks, known votes, and one flagged voter.

    Args:
        make_client: The app factory.
        session_factory: The factory for the test database.
        seed_many: The function that casts many votes at once.

    Returns:
        A client for the app.
    """
    app_client = make_client(talks=TALKS)
    with session_factory() as session:
        for code, answers in COUNTS.items():
            seed_many(session, code, answers)
        seed_many(session, "ZQ-004", {VoteValue.SUPER: 1}, flag=FlagReason.SPEED)
        session.commit()
    return app_client


class TestContent:
    """The CSV holds the results table."""

    def test_it_needs_the_password(self, client: TestClient) -> None:
        assert client.get("/dashboard/results.csv").status_code == 401
        assert client.get("/dashboard/results.csv", headers=basic_auth("wrong")).status_code == 401

    def test_the_columns_are_exactly_these(self, client: TestClient) -> None:
        rows = read_csv(client.get("/dashboard/results.csv", headers=LOGIN).content)

        assert rows[0] == HEADER

    def test_it_has_a_row_per_active_talk_in_rank_order_with_fixed_decimals(self, client: TestClient) -> None:
        rows = read_csv(client.get("/dashboard/results.csv", headers=LOGIN).content)

        assert rows[1:] == [
            ["1", "ZQ-002", "Alpha Talk", "3", "3", "0", "1", "1.0000", "0.6097"],
            ["2", "ZQ-001", "Delta Talk", "0", "6", "2", "5", "0.7500", "0.4093"],
            ["3", "ZQ-004", "Bravo Talk", "0", "2", "1", "0", "0.6667", "0.2077"],
            ["4", "ZQ-003", "Charlie Talk", "1", "1", "6", "3", "0.2500", "0.0715"],
        ]

    def test_the_numbers_and_order_match_the_dashboard_whatever_sort_the_page_has(self, client: TestClient) -> None:
        page = client.get("/dashboard?sort=title&direction=desc", headers=LOGIN).text
        rows = read_csv(client.get("/dashboard/results.csv?sort=title&direction=desc", headers=LOGIN).content)

        on_page = sorted(table_rows(page, "talk-table"), key=lambda row: int(row[0]))
        assert [row[:7] for row in rows[1:]] == [row[:7] for row in on_page]

    def test_it_follows_the_flagged_switch(self, client: TestClient) -> None:
        clean = read_csv(client.get("/dashboard/results.csv", headers=LOGIN).content)
        flagged = read_csv(client.get("/dashboard/results.csv?include_flagged=true", headers=LOGIN).content)

        assert next(row for row in clean if row[1] == "ZQ-004")[3:7] == ["0", "2", "1", "0"]
        assert next(row for row in flagged if row[1] == "ZQ-004")[3:7] == ["1", "2", "1", "0"]

    def test_a_talk_with_no_votes_has_an_empty_share(self, make_client: Callable[..., TestClient]) -> None:
        response = make_client(talks=TALKS[:1]).get("/dashboard/results.csv", headers=LOGIN)

        assert read_csv(response.content)[1] == ["1", "ZQ-001", "Delta Talk", "0", "0", "0", "0", "", "0.0000"]


class TestText:
    """Titles come back as written, and no cell runs as a formula."""

    def test_commas_quotes_and_non_english_letters_read_back_correctly(
        self, make_client: Callable[..., TestClient]
    ) -> None:
        title = 'Café, "Zürich" and 日本語'
        talks = [{"code": "ZQ-001", "title": title, "description": "About it."}]

        response = make_client(talks=talks).get("/dashboard/results.csv", headers=LOGIN)

        assert read_csv(response.content)[1][2] == title

    def test_the_file_starts_with_a_byte_order_mark_so_excel_reads_utf_8(self, client: TestClient) -> None:
        response = client.get("/dashboard/results.csv", headers=LOGIN)

        assert response.content.startswith(b"\xef\xbb\xbf")

    @pytest.mark.parametrize("start", ["=", "+", "-", "@", "\t", "\r"])
    def test_a_title_that_starts_like_a_formula_is_written_as_text(
        self, make_client: Callable[..., TestClient], start: str
    ) -> None:
        title = f"{start}SUM(A1)"
        talks = [{"code": "ZQ-001", "title": title, "description": "About it."}]

        response = make_client(talks=talks).get("/dashboard/results.csv", headers=LOGIN)

        assert read_csv(response.content)[1][2] == f"'{title}"

    def test_a_code_that_starts_like_a_formula_is_written_as_text_and_the_numbers_are_not_touched(
        self, make_client: Callable[..., TestClient]
    ) -> None:
        talks = [{"code": "-Z1", "title": "Plain, with = inside", "description": "About it."}]

        response = make_client(talks=talks).get("/dashboard/results.csv", headers=LOGIN)

        assert read_csv(response.content)[1] == ["1", "'-Z1", "Plain, with = inside", "0", "0", "0", "0", "", "0.0000"]


class TestSpreadsheetSafe:
    """The guard against formulas."""

    @pytest.mark.parametrize(
        "text",
        ["=1+1", "+1", "-1", "@A1", "\tx", "\rx", " =x", "\n=x", " \t-x", "\xa0@x", "\u200b=x", "\ufeff=x"],
    )
    def test_a_start_that_is_a_sign_or_not_visible_gets_a_quote(self, text: str) -> None:
        assert spreadsheet_safe(text) == f"'{text}"

    @pytest.mark.parametrize("text", ["", "Plain", "a=b", "1 - 2", "'quoted", "Zürich"])
    def test_other_text_is_unchanged(self, text: str) -> None:
        assert spreadsheet_safe(text) == text


class TestDownload:
    """The response is a download that is never stored."""

    def test_it_is_utf_8_csv_with_a_filename_and_no_store(self, client: TestClient) -> None:
        response = client.get("/dashboard/results.csv", headers=LOGIN)

        assert response.headers["content-type"] == "text/csv; charset=utf-8"
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["content-disposition"] == 'attachment; filename="pytexas-voting-results-2027-03-01.csv"'

    def test_the_filename_date_is_in_us_central_time(self, client: TestClient, clock: Clock) -> None:
        # 03:00 UTC on March 2 is 21:00 on March 1 in Chicago.
        clock.current = clock.current.replace(hour=3) + timedelta(days=1)

        response = client.get("/dashboard/results.csv", headers=LOGIN)

        assert "results-2027-03-01.csv" in response.headers["content-disposition"]
