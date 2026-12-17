"""Shared steps and invented talks for the browser tests."""

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from playwright.sync_api import CDPSession, Page

    from tests.browser.conftest import LiveApp

QUESTION = '[[questions]]\nid = "first-timer"\ntext = "Is this your first PyTexas?"\nafter = 1\n'
QUESTION_AFTER_TWO = '[[questions]]\nid = "first-timer"\ntext = "Is this your first PyTexas?"\nafter = 2\n'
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


COUNT_REQUESTS = """
() => {
  window.sent = 0;
  const real = window.fetch;
  window.fetch = (...request) => { window.sent += 1; return real(...request); };
}
"""
SUBJECTS = [
    "Queues",
    "Caching",
    "Typing",
    "Packaging",
    "Testing",
    "Logging",
    "Profiling",
    "Parsing",
    "Hashing",
    "Retries",
]


def many_talks(count: int = 10) -> list[dict[str, object]]:
    """Build invented talks with short, different titles.

    Args:
        count: How many talks, at most 10.

    Returns:
        Talk entries coded ZQ-001 and up, each with a one-line description.
    """
    return [
        {"code": f"ZQ-{number:03d}", "title": f"{subject} in Practice", "description": f"A tour of {subject.lower()}."}
        for number, subject in enumerate(SUBJECTS[:count], start=1)
    ]


def prompt_point(page: Page) -> tuple[float, float]:
    """Find a spot on the card that is never a link or a button, where a drag can start.

    Args:
        page: The browser page on the deck.

    Returns:
        The horizontal and vertical position of the middle of the card's prompt line.
    """
    box = page.locator(".deck-prompt").bounding_box()
    assert box is not None
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


class Hand:
    """A mouse or a finger that presses, moves, and lifts, using real input events.

    A finger sends touch events through the browser's debugging protocol, so the browser decides
    what the page may scroll, the same as on a phone. A mouse uses the page's mouse.

    Attributes:
        page: The browser page.
        kind: "mouse" or "touch".
    """

    def __init__(self, page: Page, kind: Literal["mouse", "touch"]) -> None:
        """Open the input channel.

        Args:
            page: The browser page.
            kind: "mouse" or "touch".
        """
        self.page = page
        self.kind = kind
        self._client: CDPSession | None = page.context.new_cdp_session(page) if kind == "touch" else None
        self._fingers: dict[int, tuple[float, float]] = {}

    def _send(self, event: str) -> None:
        """Tell the browser where every finger is.

        Args:
            event: "touchStart", "touchMove", "touchEnd", or "touchCancel".
        """
        assert self._client is not None
        points = [{"x": point_x, "y": point_y, "id": finger} for finger, (point_x, point_y) in self._fingers.items()]
        self._client.send("Input.dispatchTouchEvent", {"type": event, "touchPoints": points})

    def press(self, point_x: float, point_y: float, finger: int = 0) -> None:
        """Touch the screen or press the left button.

        Args:
            point_x: Horizontal position in pixels.
            point_y: Vertical position in pixels.
            finger: Which finger. A mouse has one.
        """
        if self.kind == "mouse":
            self.page.mouse.move(point_x, point_y)
            self.page.mouse.down()
            return
        self._fingers[finger] = (point_x, point_y)
        self._send("touchStart")

    def move(self, point_x: float, point_y: float, finger: int = 0) -> None:
        """Move a pressed finger or the mouse.

        Args:
            point_x: Horizontal position in pixels.
            point_y: Vertical position in pixels.
            finger: Which finger. A mouse has one.
        """
        if self.kind == "mouse":
            self.page.mouse.move(point_x, point_y)
            return
        self._fingers[finger] = (point_x, point_y)
        self._send("touchMove")

    def release(self, finger: int = 0) -> None:
        """Lift a finger or the left button.

        Args:
            finger: Which finger. A mouse has one.
        """
        if self.kind == "mouse":
            self.page.mouse.up()
            return
        del self._fingers[finger]
        self._send("touchEnd")

    def cancel(self) -> None:
        """Tell the browser the touch was taken over, as when the system steals it."""
        self._fingers.clear()
        self._send("touchCancel")

    def swipe(
        self, dx: float, dy: float, *, start: tuple[float, float] | None = None, release: bool = True, steps: int = 8
    ) -> tuple[float, float]:
        """Press, move in small steps, and optionally lift.

        Args:
            dx: Horizontal distance in pixels, positive to the right.
            dy: Vertical distance in pixels, positive downward.
            start: Where to press, or None for the card's prompt line (lower on the card for an upward swipe,
                so the finger stays on the screen).
            release: Whether to lift at the end.
            steps: How many moves to split the distance into.

        Returns:
            The point where the swipe started.
        """
        point_x, point_y = start if start is not None else prompt_point(self.page)
        if start is None and dy < 0:
            point_y = max(point_y, -dy + 40)
        self.press(point_x, point_y)
        for step in range(1, steps + 1):
            self.move(point_x + dx * step / steps, point_y + dy * step / steps)
        if release:
            self.release()
        return point_x, point_y


SET_ROOT_SIZE = "percent => sessionStorage.setItem('rootSize', percent + '%')"
APPLY_ROOT_SIZE = """
document.addEventListener('DOMContentLoaded', () => {
  const size = sessionStorage.getItem('rootSize');
  if (size) document.documentElement.style.fontSize = size;
});
"""


def install_clock(page: Page) -> None:
    """Take over the page's timers, but leave its animation frames real.

    The page draws what appears and disappears on the next animation frame. A frame that only
    fires when the clock moves would leave every message and panel unseen until the test steps it.

    Args:
        page: A browser page that has not loaded the page under test yet.
    """
    page.add_init_script("window.realFrame = window.requestAnimationFrame.bind(window);")
    page.clock.install()
    page.add_init_script("window.requestAnimationFrame = window.realFrame;")


def pause_clock(page: Page) -> None:
    """Stop the page's clock, so nothing waits on real time from here on.

    Timers do not fire until the test moves the clock, so a retry wait or the short settle time
    after a card appears lasts exactly as long as the test says.

    Args:
        page: A browser page that has loaded the page under test.
    """
    page.clock.pause_at(datetime.now(UTC) + timedelta(seconds=1))


def begin_voting_on_clock(page: Page, app: LiveApp) -> None:
    """Start voting, then pause the page's clock, so waits can be stepped through.

    Args:
        page: The browser page.
        app: The running app.
    """
    install_clock(page)
    page.goto(app.url)
    page.get_by_role("button", name="Start").click()
    wait_until_ready(page)
    pause_clock(page)
    page.evaluate(COUNT_REQUESTS)


def settle(page: Page) -> None:
    """Move the page's clock past the settle time and wait until the deck takes votes.

    Args:
        page: A browser page whose clock is under the test's control.
    """
    page.clock.run_for(1000)
    wait_until_ready(page)
