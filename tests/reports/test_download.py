"""Tests for the report download on the dashboard."""

from datetime import UTC, datetime, timedelta
from io import BytesIO
from typing import TYPE_CHECKING

import pytest
from pypdf import PdfReader

from cfp_voting.reports.service import render_report
from cfp_voting.voting.models import FlagReason, VoteValue
from tests.dashboard.test_pages import COUNTS, TALKS
from tests.dashboard.web import basic_auth, table_rows
from tests.voting.web import DASHBOARD_PASSWORD, parse_page

if TYPE_CHECKING:
    from collections.abc import Callable

    from sqlalchemy.orm import Session, sessionmaker
    from starlette.testclient import TestClient

    from tests.conftest import Clock

LOGIN = basic_auth(DASHBOARD_PASSWORD)


@pytest.fixture
def client(
    make_client: Callable[..., TestClient], session_factory: sessionmaker[Session], cast_many: Callable[..., None]
) -> TestClient:
    """Provide a client on an app with four talks, known votes, and one flagged voter.

    Args:
        make_client: The app factory.
        session_factory: The factory for the test database.
        cast_many: The function that casts many votes at once.

    Returns:
        A client for the app.
    """
    app_client = make_client(talks=TALKS)
    with session_factory() as session:
        for code, answers in COUNTS.items():
            cast_many(session, code, answers)
        cast_many(session, "ZQ-004", {VoteValue.SUPER: 1}, flag=FlagReason.SPEED)
        session.commit()
    return app_client


def pdf_text(content: bytes) -> str:
    """Read a PDF's text with all spaces and line breaks removed.

    Args:
        content: The PDF bytes.

    Returns:
        The text of every page, joined with no whitespace.
    """
    return "".join("".join(page.extract_text().split()) for page in PdfReader(BytesIO(content)).pages)


class TestDownload:
    """The PDF is behind the password and named for the day."""

    def test_it_needs_the_password(self, client: TestClient) -> None:
        assert client.get("/dashboard/report.pdf").status_code == 401
        assert client.get("/dashboard/report.pdf", headers=basic_auth("wrong")).status_code == 401

    def test_it_returns_a_pdf_dated_in_us_central_time(self, client: TestClient, clock: Clock) -> None:
        # 03:00 UTC on March 2 is still the evening of March 1 in Texas.
        clock.current = datetime(2027, 3, 2, 3, 0, tzinfo=UTC)

        response = client.get("/dashboard/report.pdf", headers=LOGIN)

        assert response.status_code == 200
        assert response.headers["content-type"] == "application/pdf"
        assert (
            response.headers["content-disposition"] == 'attachment; filename="community-voting-results-2027-03-01.pdf"'
        )
        assert response.content.startswith(b"%PDF")

    def test_it_follows_the_flagged_switch(self, client: TestClient) -> None:
        clean = pdf_text(client.get("/dashboard/report.pdf", headers=LOGIN).content)
        flagged = pdf_text(client.get("/dashboard/report.pdf?include_flagged=true", headers=LOGIN).content)

        assert "VotesfromflaggedvotersLeftout" in clean
        assert "VotesfromflaggedvotersIncluded" in flagged

    def test_the_dashboard_button_keeps_the_current_choice(self, client: TestClient) -> None:
        def button_address(query: str) -> str:
            page = parse_page(client.get(f"/dashboard{query}", headers=LOGIN).text)
            return next(
                attributes["href"] or ""
                for tag, attributes in page.tags
                if tag == "a" and "report.pdf" in (attributes.get("href") or "")
            )

        assert button_address("") == "/dashboard/report.pdf?include_flagged=false"
        assert button_address("?include_flagged=true&sort=title") == "/dashboard/report.pdf?include_flagged=true"


class TestSameNumbers:
    """The dashboard, the CSV, and the PDF read one results query."""

    @pytest.mark.parametrize("flag", ["false", "true"])
    def test_every_table_row_matches_the_dashboard(self, client: TestClient, flag: str) -> None:
        page = client.get(f"/dashboard?include_flagged={flag}", headers=LOGIN).text
        rows = sorted(table_rows(page, "talk-table"), key=lambda row: int(row[0]))
        report = pdf_text(client.get(f"/dashboard/report.pdf?include_flagged={flag}", headers=LOGIN).content)

        for row in rows:
            assert "".join("".join(row).split()) in report

    def test_the_totals_match_the_dashboard(self, client: TestClient) -> None:
        page = parse_page(client.get("/dashboard", headers=LOGIN).text).text
        report = pdf_text(client.get("/dashboard/report.pdf", headers=LOGIN).content)

        for label in ("Voters", "Votes", "Votes per talk"):
            value = page[page.index(label) + 1]
            assert "".join(f"{label}{value}".split()) in report


class TestWhileRendering:
    """A voter can save a vote while a report is being made."""

    def test_a_vote_is_saved_while_the_report_renders(
        self,
        client: TestClient,
        session_factory: sessionmaker[Session],
        cast_many: Callable[..., None],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        saved: list[timedelta] = []

        def render_and_vote(*arguments: object) -> bytes:
            """Save a vote from another connection in the middle of a render, and time it.

            Every transaction here starts with BEGIN IMMEDIATE, so a request that still held its
            session would hold the write lock, and this write would wait out the 5 second busy
            timeout and fail with "database is locked".

            Args:
                *arguments: What the route passed to render_report.

            Returns:
                The report bytes.
            """
            started = datetime.now(UTC)
            with session_factory() as session:
                cast_many(session, "ZQ-001", {VoteValue.YES: 1})
                session.commit()
            saved.append(datetime.now(UTC) - started)
            return render_report(*arguments)  # type: ignore[arg-type]

        monkeypatch.setattr("cfp_voting.dashboard.router.render_report", render_and_vote)

        response = client.get("/dashboard/report.pdf", headers=LOGIN)

        assert response.status_code == 200
        assert saved[0] < timedelta(seconds=1)
        after = pdf_text(client.get("/dashboard/report.pdf", headers=LOGIN).content)
        assert "ZQ-001DeltaTalk" in after
