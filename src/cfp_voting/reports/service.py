"""Render the results as a PDF report."""

from datetime import datetime  # noqa: TC003  (read by the annotations at runtime)
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlsplit
from urllib.request import url2pathname

from jinja2 import Environment, FileSystemLoader
from weasyprint import HTML  # type: ignore[import-untyped]  # WeasyPrint ships no type information
from weasyprint.urls import URLFetcher  # type: ignore[import-untyped]  # same

from cfp_voting.dashboard.export import CENTRAL
from cfp_voting.dashboard.service import FLAG_LABELS, LABELS
from cfp_voting.results.service import RANKING_EXPLANATION

if TYPE_CHECKING:
    from cfp_voting.content.models import VotingConfig
    from cfp_voting.results.models import Results

PACKAGE_DIRECTORY = Path(__file__).resolve().parent.parent
TEMPLATE_DIRECTORY = Path(__file__).parent / "templates"
TOP_COUNT = 25
TITLE = "Community Voting Results: PyTexas 2027"
TIME_FORMAT = "%B %-d, %Y, %-I:%M %p %Z"

environment = Environment(loader=FileSystemLoader(TEMPLATE_DIRECTORY), autoescape=True)


class PackagedFileFetcher(URLFetcher):  # type: ignore[misc]  # the base class has no type information
    """A WeasyPrint fetcher that reads only files inside the app's own package.

    The report needs a stylesheet, a logo, and two fonts, all shipped with the app. Anything else,
    such as an address on another site, is refused so that a report never makes a network request.
    """

    def fetch(self, url: str, headers: dict[str, str] | None = None) -> object:
        """Read a packaged file.

        Args:
            url: The address WeasyPrint wants.
            headers: Request headers. Not used.

        Returns:
            The file, as WeasyPrint's fetcher returns it.

        Raises:
            ValueError: When the address is not a file inside the app's package.
        """
        if url.startswith("file:"):
            path = Path(url2pathname(urlsplit(url).path)).resolve()
            if path.is_relative_to(PACKAGE_DIRECTORY):
                return super().fetch(url, headers)
        raise ValueError(f"The report only reads packaged files, not {url}")


def format_time(moment: datetime | None) -> str:
    """Write a time in US Central time, the zone the organizers work in.

    Args:
        moment: A time with a UTC offset, or None.

    Returns:
        The time such as "March 1, 2027, 9:00 AM CST", or "Not set" for None.
    """
    return "Not set" if moment is None else moment.astimezone(CENTRAL).strftime(TIME_FORMAT)


def report_filename(now: datetime) -> str:
    """Name the download, with the date in US Central time.

    Args:
        now: The current time, with a UTC offset.

    Returns:
        The file name, such as community-voting-results-2027-03-01.pdf.
    """
    return f"community-voting-results-{now.astimezone(CENTRAL).date().isoformat()}.pdf"


def render_report(results: Results, config: VotingConfig, generated_at: datetime) -> bytes:
    """Fill the report template with the results and print it to a PDF.

    The template and its stylesheet are fixed, so only the data changes between reports. The same
    results and time make the same text.

    Args:
        results: The ranked talks, question results, and totals.
        config: The voting settings, for the opening and closing dates.
        generated_at: When the report was made, with a UTC offset.

    Returns:
        The PDF bytes.
    """
    page = {
        "title": TITLE,
        "generated": format_time(generated_at),
        "opens": format_time(config.opens_at),
        "closes": format_time(config.closes_at),
        "results": results,
        "flagged_total": sum(results.totals.flagged_voters.values()),
        "flag_labels": FLAG_LABELS,
        "labels": LABELS,
        "top": results.talks[:TOP_COUNT],
        "explanation": RANKING_EXPLANATION,
    }
    html = environment.get_template("report.html").render(page)
    pdf: bytes = HTML(
        string=html, base_url=TEMPLATE_DIRECTORY.as_uri() + "/", url_fetcher=PackagedFileFetcher()
    ).write_pdf()
    return pdf
