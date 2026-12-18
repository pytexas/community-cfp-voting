"""The results as a CSV file."""

import csv
import unicodedata
from datetime import datetime  # noqa: TC003  (read by the annotations at runtime)
from io import StringIO
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

if TYPE_CHECKING:
    from cfp_voting.results.models import Results

COLUMNS = ["rank", "code", "title", "cant_miss_it", "would_go", "not_for_me", "skipped", "share", "score"]
FORMULA_SIGNS = "=+-@"
CENTRAL = ZoneInfo("America/Chicago")
DECIMALS = 4


def spreadsheet_safe(text: str) -> str:
    """Stop a spreadsheet from running a text cell as a formula.

    A spreadsheet can run a cell that starts with =, +, -, or @, and some skip spaces, line
    breaks, or invisible characters before the sign. So the one rule is on the first character:
    a sign, or anything that is not a visible character (a control character such as a tab, a
    space of any kind, or an invisible one such as a zero-width space), gets a leading apostrophe,
    which spreadsheets read as "this is text".

    Args:
        text: The cell text.

    Returns:
        The text, with an apostrophe in front when it starts like a formula or with an unseen character.
    """
    if text and (text[0] in FORMULA_SIGNS or unicodedata.category(text[0])[0] in "CZ"):
        return f"'{text}"
    return text


def build_csv(results: Results) -> bytes:
    """Write the results table as a CSV that Excel opens correctly.

    The rows are the active talks in rank order, as calculate_results gives them, so the numbers
    match the dashboard whatever sort the page has. Share and score have four decimals, and the
    share is empty for a talk with no votes. Only the code and title are text, so only they are
    guarded against formulas, and the numbers stay numbers. The bytes start with a byte order mark,
    which is how Excel knows the file is UTF-8.

    Args:
        results: The results to write.

    Returns:
        The UTF-8 bytes, with CRLF line endings.
    """
    buffer = StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(COLUMNS)
    for talk in results.talks:
        writer.writerow(
            [
                talk.rank,
                spreadsheet_safe(talk.code),
                spreadsheet_safe(talk.title),
                talk.cant_miss_it,
                talk.would_go,
                talk.not_for_me,
                talk.skipped,
                f"{talk.share:.{DECIMALS}f}" if talk.votes else "",
                f"{talk.score:.{DECIMALS}f}",
            ]
        )
    return buffer.getvalue().encode("utf-8-sig")


def csv_filename(now: datetime) -> str:
    """Name the download, with the date in US Central time.

    Args:
        now: The current time, with a UTC offset.

    Returns:
        The file name, such as pytexas-voting-results-2027-03-01.csv.
    """
    return f"pytexas-voting-results-{now.astimezone(CENTRAL).date().isoformat()}.csv"
