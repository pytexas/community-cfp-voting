"""Browser tests for the deck on small screens, zoomed pages, and large text."""

from typing import TYPE_CHECKING

import pytest

from tests.browser.pages import (
    APPLY_ROOT_SIZE,
    LONG_DESCRIPTION,
    QUESTION_WITH_DETAIL,
    SET_ROOT_SIZE,
    begin_voting,
    current_title,
    next_card_after,
    wait_until_ready,
)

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
  const text = document.getElementById('card-description');
  for (const control of controls) {
    // A link in a description that scrolls inside the card is reached by scrolling the description.
    if (text.contains(control)) text.scrollTop = control.offsetTop - text.offsetTop;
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
  text.scrollTop = 0;
  window.scrollTo(0, 0);
  return result;
}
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
        page.get_by_text("Question from the organizers", exact=True).wait_for()

    problems: list[str] = []
    for width, height, percent in SIZES:
        page.set_viewport_size({"width": width, "height": height})
        page.evaluate(SET_ROOT_SIZE, percent)
        page.reload()
        page.locator("#card-title").wait_for()
        page.locator("#card-description").wait_for()
        for state in ("open", "closed"):
            if state == "closed":
                page.evaluate("document.querySelector('#card-title button').click()")
                page.locator("#card-description").wait_for(state="hidden")
            measured = page.evaluate(MEASURE_LAYOUT)
            where = f"{width}x{height}@{percent}% {state}"
            if not 0 <= measured["titleTop"] <= measured["visibleBottom"] - 24:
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


# Runs in the page. It scrolls the dialog's own content and reports which of its buttons cannot be
# reached (a button taller than half the screen only needs its middle on screen), and whether
# the dialog or the page runs past the screen's sides.
MEASURE_DIALOG = """
() => {
  const dialog = document.querySelector('dialog');
  const unreachable = [];
  for (const button of dialog.querySelectorAll('button')) {
    button.scrollIntoView({ block: 'nearest' });
    const box = button.getBoundingClientRect();
    const hit = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2);
    const tall = box.height > window.innerHeight / 2;
    const middle = box.top + box.height / 2;
    const vertical = tall
      ? middle > 0 && middle < window.innerHeight
      : box.top >= 0 && box.bottom <= window.innerHeight;
    const inside = vertical && box.left >= 0 && box.right <= window.innerWidth;
    if (!inside || !(hit === button || button.contains(hit))) unreachable.push(button.textContent.trim());
  }
  const box = dialog.getBoundingClientRect();
  return {
    unreachable,
    dialogFits: box.left >= 0 && box.right <= window.innerWidth && box.top >= 0 && box.bottom <= window.innerHeight,
    pageOverflow: document.documentElement.scrollWidth - window.innerWidth,
  };
}
"""
DIALOG_SIZES = [(390, 844, 100), (320, 568, 100), (390, 844, 200), (320, 568, 200)]


@pytest.mark.parametrize("panel", ["swap dialog", "stopping point"])
def test_the_swap_dialog_and_the_stopping_point_work_at_small_and_large_sizes(
    page: Page, live_app: Callable[..., LiveApp], panel: str
) -> None:
    long_title = "Building a Calm Background Job System in Python That Survives Restarts, Retries, and Deploys"
    talks: list[dict[str, object]] = [
        {"code": f"ZQ-{number:03d}", "title": f"{long_title} {number}", "description": "Short."}
        for number in range(1, 5)
    ]
    app = live_app(talks=talks, numbers={"super_votes": 1, "stop_every": 1 if panel == "stopping point" else 20})
    begin_voting(page, app)
    if panel == "swap dialog":
        title = current_title(page)
        page.keyboard.press("ArrowUp")
        next_card_after(page, title)
        page.keyboard.press("ArrowUp")
        page.get_by_role("dialog").wait_for()
    else:
        page.keyboard.press("ArrowRight")
        page.locator("#stop").wait_for()

    problems: list[str] = []
    for width, height, percent in DIALOG_SIZES:
        page.set_viewport_size({"width": width, "height": height})
        page.evaluate("percent => { document.documentElement.style.fontSize = percent + '%'; }", percent)
        where = f"{width}x{height}@{percent}% {panel}"
        measured = page.evaluate(MEASURE_DIALOG if panel == "swap dialog" else MEASURE_LAYOUT)
        if panel == "swap dialog" and not measured["dialogFits"]:
            problems.append(f"{where}: the dialog runs past the screen")
        if measured["unreachable"]:
            problems.append(f"{where}: cannot reach {measured['unreachable']}")
        if measured["pageOverflow"] > 0:
            problems.append(f"{where}: page scrolls sideways by {measured['pageOverflow']}")

    assert not problems, "\n".join(problems)


# Runs in the page right after the dialog opens, before anything scrolls it. It reports whether the
# first pick is fully in view and not covered, whether the line saying what a tap does sits in view
# above it, whether the second pick shows at its top edge (so a voter can tell there are more), and
# which elements run past the dialog's sides.
MEASURE_OPEN_DIALOG = """
() => {
  const dialog = document.querySelector('dialog');
  const view = dialog.getBoundingClientRect();
  const picks = [...dialog.querySelectorAll('#swap-picks button')];
  const first = picks[0].getBoundingClientRect();
  const second = picks[1].getBoundingClientRect();
  const middle = first.left + first.width / 2;
  const hitTop = document.elementFromPoint(middle, first.top + 2);
  const hitBottom = document.elementFromPoint(middle, first.bottom - 2);
  const firstInFull =
    first.top >= view.top &&
    first.bottom <= view.bottom &&
    picks[0].contains(hitTop) &&
    picks[0].contains(hitBottom);
  const help = document.querySelector('#swap-help');
  const helpBox = help.getBoundingClientRect();
  const helpInView =
    help.textContent.includes("I'd go") &&
    helpBox.top >= view.top &&
    helpBox.bottom <= view.bottom &&
    helpBox.bottom <= first.top &&
    helpBox.top >= document.querySelector('#swap-title').getBoundingClientRect().bottom - 1;
  const hitSecond = document.elementFromPoint(second.left + second.width / 2, second.top + 2);
  const wide = [...dialog.querySelectorAll('*')]
    .filter((el) => el.getClientRects().length > 0)
    .filter((el) => {
      const box = el.getBoundingClientRect();
      return box.right > view.right + 0.5 || box.left < view.left - 0.5;
    })
    .map((el) => el.textContent.trim().slice(0, 30));
  return {
    scrollTop: dialog.scrollTop,
    pickCount: picks.length,
    firstInFull,
    helpInView,
    secondShows: second.top < view.bottom - 4 && hitSecond !== null && picks[1].contains(hitSecond),
    wide,
    dialogWidthOverflow: dialog.scrollWidth - dialog.clientWidth,
  };
}
"""


def test_the_swap_dialog_shows_the_first_of_five_long_picks_when_it_opens_at_every_size(
    page: Page, live_app: Callable[..., LiveApp]
) -> None:
    talks: list[dict[str, object]] = [
        {"code": f"ZQ-{number:03d}", "title": f"{number}: {LONG_TITLE[:106]}", "description": "Short."}
        for number in range(1, 8)
    ]
    app = live_app(talks=talks)
    begin_voting(page, app)
    for _pick in range(5):
        title = current_title(page)
        page.keyboard.press("ArrowUp")
        next_card_after(page, title)

    problems: list[str] = []
    for width, height, percent in DIALOG_SIZES:
        page.set_viewport_size({"width": width, "height": height})
        page.evaluate("percent => { document.documentElement.style.fontSize = percent + '%'; }", percent)
        wait_until_ready(page)
        page.locator("button[data-value=super]").click()
        page.get_by_role("dialog").wait_for()
        where = f"{width}x{height}@{percent}%"
        measured = page.evaluate(MEASURE_OPEN_DIALOG)
        if measured["pickCount"] != 5:
            problems.append(f"{where}: {measured['pickCount']} picks")
        if not measured["firstInFull"]:
            problems.append(f"{where}: the first pick is not fully in view when the dialog opens")
        if not measured["helpInView"]:
            problems.append(f"{where}: the line saying what a tap does is not in view above the first pick")
        if not measured["secondShows"]:
            problems.append(f"{where}: nothing shows that there are more picks")
        if measured["wide"] or measured["dialogWidthOverflow"] > 0:
            problems.append(f"{where}: runs past the edge: {measured['wide']} {measured['dialogWidthOverflow']}")
        reach = page.evaluate(MEASURE_DIALOG)
        if reach["unreachable"]:
            problems.append(f"{where}: cannot reach {reach['unreachable']}")
        page.keyboard.press("Escape")
        page.get_by_role("dialog").wait_for(state="detached")

    assert not problems, "\n".join(problems)
