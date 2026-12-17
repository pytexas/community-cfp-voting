"""Shared steps and invented talks for the browser tests."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from playwright.sync_api import Page

    from tests.browser.conftest import LiveApp

QUESTION = '[[questions]]\nid = "first-timer"\ntext = "Is this your first PyTexas?"\nafter = 1\n'
QUESTION_WITH_DETAIL = (
    '[[questions]]\nid = "first-timer"\ntext = "Is this your first PyTexas?"\nafter = 1\n'
    'detail = "We ask so the **organizers** can plan a welcome table."\n'
)
LONG_LINE = "x" * 120
LONG_DESCRIPTION = (
    "## What You Will See\n\n"
    "A walk through a real service, with the **mistakes left in**.\n\n"
    "- the build backend choice\n- version handling\n- a first upload to the test index\n\n"
    "See [the uv docs](https://docs.astral.sh/uv/) for the commands.\n\n"
    f"```python\nprint('{LONG_LINE}')\n```\n\n"
    + "\n\n".join(f"Paragraph {number} says something about the topic at some length." for number in range(1, 25))
)
TITLES = [
    "Short Title",
    "Testing Async Code Without Tears and Other Lessons From a Very Long Year of Flaky Suites",
    "Packaging a Small Library With uv, From pyproject.toml to a Published Wheel, With Every Mistake Left In",
    "Why <b>Bold</b> & Co Break",
]
LONGEST_TITLE_LENGTH = 110


def long_talks() -> list[dict[str, object]]:
    """Build talks with different title lengths and a description long enough to scroll.

    Returns:
        Four talk entries coded ZQ-001 and up, one of whose titles holds HTML characters.
    """
    return [
        {"code": f"ZQ-{number:03d}", "title": title, "description": LONG_DESCRIPTION}
        for number, title in enumerate(TITLES, start=1)
    ]


def begin_voting(page: Page, app: LiveApp) -> None:
    """Open the start page, press Start, and wait for the first card.

    Args:
        page: The browser page.
        app: The running app.
    """
    page.goto(app.url)
    page.get_by_role("button", name="Start").click()
    wait_until_ready(page)


def current_title(page: Page) -> str:
    """Read the title of the card on screen.

    Args:
        page: The browser page on the deck.

    Returns:
        The card's title text.
    """
    return page.locator("#card-title").inner_text().strip()


def wait_until_ready(page: Page) -> None:
    """Wait until the deck takes votes, which is after a card is shown and the short settle time has passed.

    Args:
        page: The browser page on the deck.
    """
    page.locator("#card[data-ready=true]").wait_for()


def next_card_after(page: Page, previous_title: str, *, ready: bool = True) -> str:
    """Wait for a different card to show.

    Args:
        page: The browser page on the deck.
        previous_title: The title that is leaving.
        ready: Whether to also wait until the new card takes votes. Pass False to act inside the settle time.

    Returns:
        The new card's title.
    """
    page.wait_for_function(
        "previous => { const title = document.querySelector('#card-title');"
        " return title && title.innerText.trim() !== previous; }",
        arg=previous_title,
    )
    if ready:
        wait_until_ready(page)
    return current_title(page)
