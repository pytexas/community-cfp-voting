"""Tests for the PDF report: what it says, in what order, and that it stays on this machine."""

import socket
from datetime import UTC, datetime
from io import BytesIO
from typing import TYPE_CHECKING

import pytest
from pypdf import PdfReader

from cfp_voting.content.models import VotingConfig
from cfp_voting.reports.service import PackagedFileFetcher, render_report
from cfp_voting.results.models import QuestionResult, Results, TalkResult, Totals
from cfp_voting.results.service import RANKING_EXPLANATION
from cfp_voting.voting.models import FlagReason

if TYPE_CHECKING:
    from pathlib import Path

GENERATED_AT = datetime(2027, 3, 20, 15, 30, tzinfo=UTC)
HEADINGS = ["Summary", "Top 25", "Community Questions", "Full Ranking", "How to Read This"]
WINDOW = VotingConfig.model_validate(
    {"opens_at": "2027-03-01T09:00:00-06:00", "closes_at": "2027-03-15T21:00:00-05:00"}
)


def make_talk(rank: int, title: str | None = None, votes: int = 4) -> TalkResult:
    """Build one ranked talk with invented counts.

    Args:
        rank: The talk's place, which also numbers its code and default title.
        title: The title, or None for "Invented Talk <rank>".
        votes: The votes on the talk, split between "I'd go" and "Not for me".

    Returns:
        The talk result.
    """
    would_go = votes // 2
    return TalkResult(
        rank=rank,
        code=f"ZQ-{rank:03d}",
        title=title or f"Invented Talk {rank}",
        cant_miss_it=0,
        would_go=would_go,
        not_for_me=votes - would_go,
        skipped=1,
        votes=votes,
        share=would_go / votes if votes else 0,
        score=0.1,
    )


def make_results(
    talk_count: int = 30, questions: bool = True, include_flagged: bool = False, votes: int = 4
) -> Results:
    """Build results for invented talks, with no database.

    Args:
        talk_count: How many talks to rank.
        questions: Whether to include two question results.
        include_flagged: Whether the results count flagged voters.
        votes: The votes on each talk.

    Returns:
        The results, with one shared-address flagged voter.
    """
    talks = [make_talk(rank, votes=votes) for rank in range(1, talk_count + 1)]
    question_results = (
        [
            QuestionResult(id="first-timer", text="Is this your first PyTexas?", yes=7, no=3, super_yes=1),
            QuestionResult(id="workshops", text="Would you join a workshop day?", yes=5, no=4, super_yes=2),
        ]
        if questions
        else []
    )
    totals = Totals(
        voters=11 if votes else 0,
        votes=votes * talk_count,
        votes_per_talk=float(votes),
        flagged_voters={FlagReason.SHARED_IP: 1, FlagReason.SPEED: 0},
        least_voted=talks[:5],
    )
    return Results(include_flagged=include_flagged, talks=talks, questions=question_results, totals=totals)


def read_pages(pdf: bytes) -> list[str]:
    """Read the text of each page of a PDF.

    Args:
        pdf: The PDF bytes.

    Returns:
        One text per page.
    """
    return [page.extract_text() for page in PdfReader(BytesIO(pdf)).pages]


def squeeze(text: str) -> str:
    """Drop every space and line break, so wrapped text compares equal to the original.

    Args:
        text: The text.

    Returns:
        The text with no whitespace.
    """
    return "".join(text.split())


def report_text(results: Results, config: VotingConfig = WINDOW) -> str:
    """Render a report and read all its text.

    Args:
        results: The results to show.
        config: The voting settings, for the dates.

    Returns:
        The text of every page, joined by line breaks.
    """
    return "\n".join(read_pages(render_report(results, config, GENERATED_AT)))


@pytest.fixture(scope="module")
def long_report() -> list[str]:
    """Render a report of 150 talks once, because it takes seconds.

    Returns:
        The text of each page.
    """
    return read_pages(render_report(make_results(talk_count=150), WINDOW, GENERATED_AT))


class TestSections:
    """The five sections are always there, in this order."""

    def test_they_come_in_the_spec_order(self) -> None:
        text = report_text(make_results())
        positions = [text.index(heading) for heading in HEADINGS]
        assert positions == sorted(positions)

    def test_the_title_opens_the_report(self) -> None:
        assert report_text(make_results()).startswith("Community Voting Results: PyTexas 2027")

    def test_every_section_appears_with_no_votes(self) -> None:
        text = report_text(make_results(votes=0, questions=False))
        assert all(heading in text for heading in HEADINGS)

    def test_the_top_list_holds_every_talk_when_there_are_fewer_than_25(self) -> None:
        text = report_text(make_results(talk_count=3))
        top_section = text[text.index("Top 25") : text.index("Community Questions")]
        assert all(f"Invented Talk {rank}" in top_section for rank in (1, 2, 3))

    def test_the_top_list_stops_at_25(self) -> None:
        text = report_text(make_results(talk_count=30))
        top_section = text[text.index("Top 25") : text.index("Community Questions")]
        assert "Invented Talk 25" in top_section
        assert "Invented Talk 26" not in top_section


class TestSummary:
    """The summary says when, over what dates, and how many."""

    def test_it_shows_the_time_the_dates_and_the_numbers(self) -> None:
        text = report_text(make_results(include_flagged=True))
        summary = text[text.index("Summary") : text.index("Top 25")]
        assert "March 20, 2027, 10:30 AM CDT" in summary
        assert "March 1, 2027, 9:00 AM CST" in summary
        assert "March 15, 2027, 9:00 PM CDT" in summary
        assert "Included" in summary
        assert "Left out" not in summary
        assert squeeze("Voters 11") in squeeze(summary)
        assert squeeze("Votes 120") in squeeze(summary)
        assert squeeze("Votes per talk 4.00") in squeeze(summary)
        assert squeeze("Flagged voters 1") in squeeze(summary)

    def test_it_says_when_flagged_voters_are_left_out(self) -> None:
        summary = report_text(make_results())
        assert "Left out" in summary

    def test_a_blank_opening_or_closing_date_reads_not_set(self) -> None:
        text = report_text(make_results(), VotingConfig())
        summary = text[text.index("Summary") : text.index("Top 25")]
        assert summary.count("Not set") == 2


class TestQuestions:
    """The question section shows answers, or says there were none."""

    def test_it_says_so_when_there_are_no_questions(self) -> None:
        assert "No community questions were asked." in report_text(make_results(questions=False))

    def test_it_lists_each_question_with_its_answers(self) -> None:
        text = report_text(make_results())
        assert "Is this your first PyTexas?" in text
        assert "No community questions were asked." not in text


class TestLayout:
    """Pages are numbered, table headings repeat, and long titles stay whole."""

    def test_every_page_is_numbered(self, long_report: list[str]) -> None:
        pages = long_report
        assert len(pages) > 3
        for number, page in enumerate(pages, start=1):
            assert f"Page {number} of {len(pages)}" in page

    def test_the_full_ranking_heading_repeats_on_every_page_it_covers(self, long_report: list[str]) -> None:
        pages = long_report
        first = next(number for number, page in enumerate(pages) if "Full Ranking" in page)
        last = max(number for number, page in enumerate(pages) if "Invented Talk 150" in page)
        assert last - first >= 2
        for page in pages[first : last + 1]:
            assert "Skipped" in page

    def test_a_110_character_title_is_shown_in_full(self) -> None:
        title = "Elephants " * 10 + "Elephants!"
        assert len(title) == 110
        results = make_results(talk_count=3)
        results.talks[0] = make_talk(1, title=title)
        assert squeeze(title) in squeeze(report_text(results))


class TestExplanation:
    """The last section uses the ranking explanation the dashboard shows."""

    def test_it_holds_the_shared_explanation_and_the_one_data_point_note(self) -> None:
        text = report_text(make_results())
        last_section = text[text.index("How to Read This") :]
        assert squeeze(RANKING_EXPLANATION) in squeeze(last_section)
        assert "one data point" in last_section


class TestRepeatability:
    """The same results and time make the same text."""

    def test_two_reports_have_identical_text(self) -> None:
        results = make_results()
        first = read_pages(render_report(results, WINDOW, GENERATED_AT))
        second = read_pages(render_report(results, WINDOW, GENERATED_AT))
        assert first == second


class TestNoNetwork:
    """Rendering reads only the files shipped with the app."""

    def test_rendering_opens_no_connection(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def refuse(*_arguments: object) -> None:
            raise AssertionError("the report tried to open a connection")

        monkeypatch.setattr(socket.socket, "connect", refuse)
        assert render_report(make_results(), WINDOW, GENERATED_AT).startswith(b"%PDF")

    @pytest.mark.parametrize(
        "url", ["https://example.org/report.css", "http://127.0.0.1/logo.svg", "ftp://example.org/x"]
    )
    def test_the_fetcher_refuses_other_sites(self, url: str) -> None:
        with pytest.raises(ValueError, match="packaged"):
            PackagedFileFetcher().fetch(url)

    def test_the_fetcher_reads_a_packaged_file_in_a_folder_with_a_space(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        folder = tmp_path / "with space"
        folder.mkdir()
        (folder / "report.css").write_text("p {}", encoding="utf-8")
        monkeypatch.setattr("cfp_voting.reports.service.PACKAGE_DIRECTORY", folder.resolve())

        response = PackagedFileFetcher().fetch((folder / "report.css").as_uri())

        assert response.read() == b"p {}"  # type: ignore[attr-defined]

    def test_the_fetcher_refuses_a_file_outside_the_package(self, tmp_path: Path) -> None:
        outside = tmp_path / "secret.txt"
        outside.write_text("no", encoding="utf-8")
        with pytest.raises(ValueError, match="packaged"):
            PackagedFileFetcher().fetch(outside.as_uri())
