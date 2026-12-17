"""Sorting the results table, and the links that keep the sort and the flagged switch together."""

from enum import StrEnum
from typing import TYPE_CHECKING
from urllib.parse import urlencode

from pydantic import BaseModel

from cfp_voting.voting.models import FlagReason

if TYPE_CHECKING:
    from collections.abc import Callable

    from cfp_voting.results.models import TalkResult


class SortColumn(StrEnum):
    """The columns of the results table, named as the query string and TalkResult name them."""

    RANK = "rank"
    CODE = "code"
    TITLE = "title"
    CANT_MISS_IT = "cant_miss_it"
    WOULD_GO = "would_go"
    NOT_FOR_ME = "not_for_me"
    SKIPPED = "skipped"
    SHARE = "share"


class Direction(StrEnum):
    """Which way a column is sorted."""

    ASC = "asc"
    DESC = "desc"


class DashboardView(BaseModel):
    """The choices a dashboard address holds, which every change keeps.

    Attributes:
        sort: The column to sort the talks by.
        direction: Which way to sort them.
        include_flagged: Whether flagged voters are counted.
    """

    sort: SortColumn = SortColumn.RANK
    direction: Direction = Direction.ASC
    include_flagged: bool = False


LABELS = {
    SortColumn.RANK: "Rank",
    SortColumn.CODE: "Code",
    SortColumn.TITLE: "Title",
    SortColumn.CANT_MISS_IT: "Can't miss it",
    SortColumn.WOULD_GO: "I'd go",
    SortColumn.NOT_FOR_ME: "Not for me",
    SortColumn.SKIPPED: "Skipped",
    SortColumn.SHARE: "Share who'd go",
}

FLAG_LABELS = {FlagReason.SHARED_IP: "Shared address", FlagReason.SPEED: "Too fast"}

# The numbers a group shows for each talk, as a heading and the TalkResult field.
GROUP_ROWS = [
    (LABELS[column], column.value) for column in SortColumn if column not in {SortColumn.CODE, SortColumn.TITLE}
]

# The first click on a count or the share shows the biggest first. Rank, code, and title start at the top.
TEXT_COLUMNS = {SortColumn.RANK, SortColumn.CODE, SortColumn.TITLE}

SORT_KEYS: dict[SortColumn, Callable[[TalkResult], str | int | float]] = {
    SortColumn.RANK: lambda talk: talk.rank,
    SortColumn.CODE: lambda talk: talk.code,
    SortColumn.TITLE: lambda talk: talk.title.casefold(),
    SortColumn.CANT_MISS_IT: lambda talk: talk.cant_miss_it,
    SortColumn.WOULD_GO: lambda talk: talk.would_go,
    SortColumn.NOT_FOR_ME: lambda talk: talk.not_for_me,
    SortColumn.SKIPPED: lambda talk: talk.skipped,
    SortColumn.SHARE: lambda talk: talk.share,
}


class ColumnHeader(BaseModel):
    """One column heading with the link that sorts by it.

    Attributes:
        label: The heading text.
        url: The link that sorts by this column, keeping the flagged switch.
        aria_sort: "ascending" or "descending" on the sorted column, else "none".
    """

    label: str
    url: str
    aria_sort: str


def sort_talks(talks: list[TalkResult], column: SortColumn, direction: Direction) -> list[TalkResult]:
    """Sort the results table by one column.

    Equal values stay in rank order, whichever way the column is sorted.

    Args:
        talks: The talks in rank order, as calculate_results returns them.
        column: The column to sort by.
        direction: Which way to sort it.

    Returns:
        A new list. The talks are not changed.
    """
    return sorted(talks, key=SORT_KEYS[column], reverse=direction is Direction.DESC)


def view_query(column: SortColumn, direction: Direction, include_flagged: bool) -> str:
    """Build the query string that holds the sort and the flagged switch.

    Args:
        column: The column to sort by.
        direction: Which way to sort it.
        include_flagged: Whether the view includes flagged voters.

    Returns:
        The query string without a question mark. include_flagged is there only when it is true.
    """
    query = {"sort": column.value, "direction": direction.value}
    if include_flagged:
        query["include_flagged"] = "true"
    return urlencode(query)


def dashboard_url(column: SortColumn, direction: Direction, include_flagged: bool) -> str:
    """Build a link to the dashboard.

    Args:
        column: The column to sort by.
        direction: Which way to sort it.
        include_flagged: Whether the link includes flagged voters.

    Returns:
        A path with a query string. include_flagged is there only when it is true.
    """
    return f"/dashboard?{view_query(column, direction, include_flagged)}"


def column_headers(column: SortColumn, direction: Direction, include_flagged: bool) -> list[ColumnHeader]:
    """Build the table headings and their links.

    A link on the sorted column asks for the other direction. A link on any other column asks
    for its first direction.

    Args:
        column: The column the table is sorted by now.
        direction: The direction it is sorted in now.
        include_flagged: Whether flagged voters are included now, which every link keeps.

    Returns:
        One heading per column, in table order.
    """
    headers: list[ColumnHeader] = []
    for heading in SortColumn:
        if heading is column:
            next_direction = Direction.ASC if direction is Direction.DESC else Direction.DESC
            aria_sort = "ascending" if direction is Direction.ASC else "descending"
        else:
            next_direction = Direction.ASC if heading in TEXT_COLUMNS else Direction.DESC
            aria_sort = "none"
        headers.append(
            ColumnHeader(
                label=LABELS[heading], url=dashboard_url(heading, next_direction, include_flagged), aria_sort=aria_sort
            )
        )
    return headers
