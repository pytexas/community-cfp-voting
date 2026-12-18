"""Contrast tests: every piece of text on every page, in light and dark mode, read from the browser."""

import json
from typing import TYPE_CHECKING, Literal

import pytest
from pydantic import BaseModel, TypeAdapter

from tests.browser.pages import (
    QUESTION_WITH_DETAIL,
    Hand,
    begin_voting,
    current_title,
    long_talks,
    many_talks,
    next_card_after,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from playwright.sync_api import Page

    from tests.browser.conftest import LiveApp

MINIMUM_RATIO = 4.5

# Runs in the page. For each visible piece of text it reads the rendered text color and the colors
# painted behind it, blends them, and returns the contrast ratio. The canvas turns any CSS color
# syntax into plain red, green, and blue values. Nothing here knows which colors the app uses.
MEASURE_TEXT = """
() => {
  const canvas = document.createElement('canvas');
  canvas.width = canvas.height = 1;
  const context = canvas.getContext('2d', { willReadFrequently: true });
  const toRgba = (css) => {
    context.globalCompositeOperation = 'copy';
    context.fillStyle = css;
    context.fillRect(0, 0, 1, 1);
    const [red, green, blue, alpha] = context.getImageData(0, 0, 1, 1).data;
    return { red, green, blue, alpha: alpha / 255 };
  };
  const over = (top, bottom) => ({
    red: top.red * top.alpha + bottom.red * (1 - top.alpha),
    green: top.green * top.alpha + bottom.green * (1 - top.alpha),
    blue: top.blue * top.alpha + bottom.blue * (1 - top.alpha),
    alpha: 1,
  });
  const channel = (value) => {
    const unit = value / 255;
    return unit <= 0.03928 ? unit / 12.92 : ((unit + 0.055) / 1.055) ** 2.4;
  };
  const luminance = (color) =>
    0.2126 * channel(color.red) + 0.7152 * channel(color.green) + 0.0722 * channel(color.blue);

  const results = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const text = node.textContent.trim();
    const element = node.parentElement;
    if (!text || element.getClientRects().length === 0) continue;
    const box = element.getBoundingClientRect();
    if (box.width <= 1 || box.height <= 1) continue;
    const style = getComputedStyle(element);
    if (style.visibility === 'hidden') continue;

    let opacity = 1;
    const layers = [];
    let paintsImage = false;
    for (let ancestor = element; ancestor; ancestor = ancestor.parentElement) {
      const ancestorStyle = getComputedStyle(ancestor);
      opacity *= parseFloat(ancestorStyle.opacity);
      if (ancestorStyle.backgroundImage !== 'none') paintsImage = true;
      const background = toRgba(ancestorStyle.backgroundColor);
      if (background.alpha > 0) layers.push(background);
      if (background.alpha === 1) break;
    }
    let backdrop = { red: 255, green: 255, blue: 255, alpha: 1 };
    for (const layer of layers.reverse()) backdrop = over(layer, backdrop);
    const textColor = toRgba(style.color);
    const painted = over({ ...textColor, alpha: textColor.alpha * opacity }, backdrop);

    const lighter = Math.max(luminance(painted), luminance(backdrop));
    const darker = Math.min(luminance(painted), luminance(backdrop));
    results.push({
      text: text.slice(0, 40),
      tag: element.tagName.toLowerCase(),
      ratio: (lighter + 0.05) / (darker + 0.05),
      paintsImage,
    });
  }
  return results;
}
"""


class Measured(BaseModel):
    """One piece of text as MEASURE_TEXT reports it.

    Attributes:
        text: The first 40 characters of the text.
        tag: The element that holds it.
        ratio: The contrast between the text and what is painted behind it.
        paintsImage: Whether a background image or gradient sits behind it, which the test cannot measure.
    """

    text: str
    tag: str
    ratio: float
    paintsImage: bool  # noqa: N815  (the field name comes from the script's JSON)


def assert_readable(page: Page, where: str) -> int:
    """Check every piece of text on the page against the minimum ratio.

    Args:
        page: A browser page showing what is to be checked.
        where: A name for the page, for the failure message.

    Returns:
        How many pieces of text were measured.
    """
    results = TypeAdapter(list[Measured]).validate_python(page.evaluate(MEASURE_TEXT))
    weak = [result.model_dump() for result in results if result.ratio < MINIMUM_RATIO or result.paintsImage]
    assert weak == [], f"{where}: {json.dumps(weak, indent=1)}"
    return len(results)


@pytest.fixture(params=["light", "dark"])
def scheme(request: pytest.FixtureRequest, page: Page) -> str:
    """Switch the page to light or dark mode, as a device setting would.

    Args:
        request: Holds this run's mode.
        page: The browser page.

    Returns:
        The mode's name.
    """
    mode: Literal["light", "dark"] = request.param
    page.emulate_media(color_scheme=mode)
    return mode


class TestContrast:
    """Text meets 4.5 to 1 on every page, over every background."""

    def test_the_start_page_privacy_note_and_window_pages(
        self, page: Page, live_app: Callable[..., LiveApp], scheme: str
    ) -> None:
        open_app = live_app(talks=long_talks())
        page.goto(open_app.url)
        assert assert_readable(page, f"start page, {scheme}") > 5
        page.goto(f"{open_app.url}/privacy")
        assert assert_readable(page, f"privacy, {scheme}") > 10

    def test_the_closed_and_not_open_pages(self, page: Page, live_app: Callable[..., LiveApp], scheme: str) -> None:
        closed = live_app(talks=long_talks(), closes_at="2020-01-02T00:00:00Z")
        page.goto(closed.url)
        assert assert_readable(page, f"closed, {scheme}") > 1

    def test_a_question_an_open_talk_a_closed_talk_and_the_review_page(
        self, page: Page, live_app: Callable[..., LiveApp], scheme: str
    ) -> None:
        app = live_app(talks=long_talks(), questions_toml=QUESTION_WITH_DETAIL)
        begin_voting(page, app)
        toggle = page.locator("#card-title button")

        page.get_by_text("Question from the organizers", exact=True).wait_for()
        page.locator("#card-description").wait_for()
        assert assert_readable(page, f"open question, {scheme}") > 8
        toggle.click()
        page.locator("#card-description").wait_for(state="hidden")
        assert assert_readable(page, f"question, {scheme}") > 8
        page.get_by_role("button", name="Yes", exact=True).click()
        page.get_by_text("Would you go to this talk?").wait_for()
        page.locator("#card-description").wait_for()
        open_count = assert_readable(page, f"open talk, {scheme}")
        toggle.click()
        page.locator("#card-description").wait_for(state="hidden")
        assert assert_readable(page, f"closed talk, {scheme}") < open_count - 20
        page.goto(f"{app.url}/review")
        assert assert_readable(page, f"review, {scheme}") > 8

    def test_disabled_and_secondary_buttons_are_measured(
        self, page: Page, live_app: Callable[..., LiveApp], scheme: str
    ) -> None:
        app = live_app(talks=long_talks())
        begin_voting(page, app)

        names = page.evaluate(
            "() => [...document.querySelectorAll('button:disabled')].map(el => el.textContent.trim())"
        )
        measured = {result.text for result in TypeAdapter(list[Measured]).validate_python(page.evaluate(MEASURE_TEXT))}

        assert names == ["Undo"]
        assert "Undo" in measured


def measured_texts(page: Page) -> set[str]:
    """List the text the contrast script found on the page.

    Args:
        page: A browser page.

    Returns:
        The first 40 characters of every visible piece of text.
    """
    return {result.text for result in TypeAdapter(list[Measured]).validate_python(page.evaluate(MEASURE_TEXT))}


class TestContrastWhileVoting:
    """What appears during a drag, in a dialog, at a stopping point, and at the end is readable too."""

    @pytest.mark.parametrize(
        ("dx", "dy", "label"), [(150, 0, "I'd go"), (-150, 0, "Not for me"), (0, -150, "Can't miss it")]
    )
    def test_the_label_shown_while_dragging(
        self, page: Page, live_app: Callable[..., LiveApp], scheme: str, dx: int, dy: int, label: str
    ) -> None:
        app = live_app(talks=many_talks())
        begin_voting(page, app)

        Hand(page, "touch").swipe(dx, dy, release=False)

        page.locator("#drag-label").wait_for()
        assert label in measured_texts(page)
        assert assert_readable(page, f"drag to {label}, {scheme}") > 8

    def test_the_swap_dialog(self, page: Page, live_app: Callable[..., LiveApp], scheme: str) -> None:
        app = live_app(talks=many_talks(4), numbers={"super_votes": 1})
        begin_voting(page, app)
        title = current_title(page)
        page.keyboard.press("ArrowUp")
        next_card_after(page, title)
        page.keyboard.press("ArrowUp")

        page.get_by_role("dialog").wait_for()

        assert "Vote I'd go instead" in measured_texts(page)
        assert assert_readable(page, f"swap dialog, {scheme}") > 5

    def test_the_stopping_point_the_goodbye_and_the_thank_you(
        self, page: Page, live_app: Callable[..., LiveApp], scheme: str
    ) -> None:
        app = live_app(talks=many_talks(3), numbers={"stop_every": 2})
        begin_voting(page, app)
        title = current_title(page)
        page.keyboard.press("ArrowRight")
        next_card_after(page, title)
        page.keyboard.press("ArrowRight")
        page.locator("#stop").wait_for()
        assert "Keep going" in measured_texts(page)
        assert assert_readable(page, f"stopping point, {scheme}") > 5

        page.get_by_role("button", name="I'm done").click()
        page.locator("#goodbye").wait_for()
        assert assert_readable(page, f"goodbye, {scheme}") > 5

    def test_the_thank_you_after_the_last_card(self, page: Page, live_app: Callable[..., LiveApp], scheme: str) -> None:
        app = live_app(talks=many_talks(1))
        begin_voting(page, app)
        page.keyboard.press("ArrowRight")
        page.locator("#finished").wait_for()

        assert assert_readable(page, f"thank you, {scheme}") > 5

    def test_a_retry_message_and_the_review_page_with_its_count(
        self, page: Page, live_app: Callable[..., LiveApp], scheme: str
    ) -> None:
        app = live_app(talks=many_talks(3))
        begin_voting(page, app)
        page.route("**/api/votes/*", lambda route: route.abort())
        page.keyboard.press("ArrowRight")
        page.get_by_role("alert").wait_for()
        assert assert_readable(page, f"retrying, {scheme}") > 5

        page.unroute("**/api/votes/*")
        page.goto(f"{app.url}/review")
        assert "Can't miss it votes left: 5" in measured_texts(page)
        assert assert_readable(page, f"review, {scheme}") > 3
