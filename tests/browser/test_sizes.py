"""Browser tests for the deck on small screens, zoomed pages, and large text."""

from typing import TYPE_CHECKING

import pytest

from tests.browser.pages import LONG_DESCRIPTION, QUESTION_WITH_DETAIL, begin_voting, wait_until_ready

if TYPE_CHECKING:
    from collections.abc import Callable

    from playwright.sync_api import Page

    from tests.browser.conftest import LiveApp

# Width, height, and root font size in percent. A zoomed page is a smaller window, so 260 by 563 and
# 195 by 422 are the phone zoomed to 150 and 200 percent.
SIZES = [
    *((width, height, percent) for width, height in ((390, 844), (320, 568)) for percent in (100, 125, 150, 200)),
    (260, 563, 100),
    (195, 422, 100),
    (844, 390, 100),
    (1280, 800, 100),
]
LONG_TITLE = (
    "Building a Calm Background Job System in Python That Survives " + "Restarts, Retries, Deploys, and Traffic Spikes"
)
SHORT_TITLE = "Short Title"

# Runs in the page after the card arrives. It returns where the title sits against the bar, whether
# the page scrolls sideways, which buttons cut off their text, and which buttons and links a person
# cannot reach. A control is reachable when some scroll position puts it fully on screen with
# nothing over its middle. A control taller than half the window only needs its middle on screen.
MEASURE_LAYOUT = """
() => {
  const bar = document.getElementById('actions');
  const fixed = getComputedStyle(bar).position === 'fixed';
  const visibleBottom = fixed ? bar.getBoundingClientRect().top : window.innerHeight;
  const title = document.getElementById('card-title').getBoundingClientRect();
  const result = {
    scrollY: window.scrollY,
    titleTop: title.top,
    visibleBottom,
    pageOverflow: document.documentElement.scrollWidth - window.innerWidth,
    clipped: [...bar.querySelectorAll('button')]
      .filter((button) => button.scrollHeight > button.clientHeight + 1 || button.scrollWidth > button.clientWidth + 1)
      .map((button) => button.textContent.trim()),
    unreachable: [],
  };
  const maxScroll = document.documentElement.scrollHeight - window.innerHeight;
  const controls = [...document.querySelectorAll('a, button')].filter((el) => el.getClientRects().length > 0);
  for (const control of controls) {
    let reached = false;
    for (let y = 0; y <= maxScroll + 39 && !reached; y += 40) {
      window.scrollTo(0, Math.min(y, maxScroll));
      const box = control.getClientRects()[0];
      const tall = box.height > window.innerHeight / 2;
      const inside = tall
        ? box.top + box.height / 2 > 0 && box.top + box.height / 2 < window.innerHeight
        : box.top >= 0 && box.bottom <= window.innerHeight;
      if (!inside || box.left < 0 || box.right > window.innerWidth) continue;
      const hit = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2);
      reached = hit !== null && (hit === control || control.contains(hit));
    }
    if (!reached) result.unreachable.push(control.textContent.trim());
  }
  window.scrollTo(0, 0);
  return result;
}
"""
SET_ROOT_SIZE = "percent => sessionStorage.setItem('rootSize', percent + '%')"
APPLY_ROOT_SIZE = """
document.addEventListener('DOMContentLoaded', () => {
  const size = sessionStorage.getItem('rootSize');
  if (size) document.documentElement.style.fontSize = size;
});
"""


@pytest.mark.parametrize("kind", ["long title", "short title", "question"])
def test_the_title_shows_and_every_control_can_be_reached_at_every_size(
    page: Page, live_app: Callable[..., LiveApp], kind: str
) -> None:
    assert len(LONG_TITLE) <= 110
    title = SHORT_TITLE if kind == "short title" else LONG_TITLE
    talks: list[dict[str, object]] = [{"code": "ZQ-001", "title": title, "description": LONG_DESCRIPTION}]
    app = live_app(talks=talks, questions_toml=QUESTION_WITH_DETAIL if kind == "question" else "")
    page.add_init_script(APPLY_ROOT_SIZE)
    begin_voting(page, app)
    if kind == "question":
        page.get_by_role("button", name="I'd go").click()
        page.get_by_text("Question from the organizers", exact=True).wait_for()
        wait_until_ready(page)

    problems: list[str] = []
    for width, height, percent in SIZES:
        page.set_viewport_size({"width": width, "height": height})
        page.evaluate(SET_ROOT_SIZE, percent)
        page.reload()
        page.locator("#card-title").wait_for()
        for state in ("closed", "open"):
            if state == "open":
                page.evaluate("document.querySelector('#card-title button').click()")
                page.locator("#card-description").wait_for()
            measured = page.evaluate(MEASURE_LAYOUT)
            where = f"{width}x{height}@{percent}% {state}"
            if state == "closed" and not 0 <= measured["titleTop"] <= measured["visibleBottom"] - 24:
                problems.append(f"{where}: title top {measured['titleTop']} against {measured['visibleBottom']}")
            if measured["scrollY"] != 0:
                problems.append(f"{where}: arrived scrolled to {measured['scrollY']}")
            if measured["pageOverflow"] > 0:
                problems.append(f"{where}: page scrolls sideways by {measured['pageOverflow']}")
            if measured["clipped"]:
                problems.append(f"{where}: cut off {measured['clipped']}")
            if measured["unreachable"]:
                problems.append(f"{where}: cannot reach {measured['unreachable']}")

    assert not problems, "\n".join(problems)
