"""Browser tests for the card deck: buttons, keys, questions, counts, focus, and layout."""

import re
from typing import TYPE_CHECKING

import pytest
from playwright.sync_api import expect

from tests.browser.pages import (
    COUNT_REQUESTS,
    LONGEST_TITLE_LENGTH,
    QUESTION,
    QUESTION_WITH_DETAIL,
    TITLES,
    begin_voting,
    begin_voting_on_clock,
    current_title,
    long_talks,
    many_talks,
    next_card_after,
    wait_until_ready,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from playwright.sync_api import Page

    from tests.browser.conftest import LiveApp

# Keys scroll with an animation, so wait until the description has stopped moving before reading its position.
SETTLED_SCROLL = """
() => new Promise((resolve) => {
  const text = document.querySelector('#card-description');
  let last = -1;
  let still = 0;
  const check = () => {
    still = text.scrollTop === last ? still + 1 : 0;
    last = text.scrollTop;
    if (still >= 5) resolve(text.scrollTop);
    else requestAnimationFrame(check);
  };
  check();
})
"""
# The same wait for the page itself, which scrolls when large text leaves no room to keep the card on screen.
SETTLED_PAGE_SCROLL = """
() => new Promise((resolve) => {
  let last = -1;
  let still = 0;
  const check = () => {
    still = window.scrollY === last ? still + 1 : 0;
    last = window.scrollY;
    if (still >= 5) resolve(window.scrollY);
    else requestAnimationFrame(check);
  };
  check();
})
"""
# Runs in the page. A button holds its text when nothing inside it spills past its own edges, and
# every button sits inside the screen from side to side.
MEASURE_BUTTONS = """
() => {
  const buttons = [...document.querySelectorAll('#actions button')];
  const clipped = buttons
    .filter((button) => button.scrollHeight > button.clientHeight + 1 || button.scrollWidth > button.clientWidth + 1)
    .map((button) => button.textContent.trim());
  const offscreen = buttons
    .filter((button) => {
      const box = button.getBoundingClientRect();
      return box.left < 0 || box.right > window.innerWidth;
    })
    .map((button) => button.textContent.trim());
  return {
    clipped,
    offscreen,
    pageOverflow: document.documentElement.scrollWidth - window.innerWidth,
    top: document.querySelector('#actions').getBoundingClientRect().top,
    fixed: getComputedStyle(document.querySelector('#actions')).position === 'fixed',
  };
}
"""
PROMPT = "Would you go to this talk?"
QUESTION_LABEL = "Question from the organizers"


@pytest.fixture
def app(live_app: Callable[..., LiveApp]) -> LiveApp:
    """Start the app on four long talks with different title lengths.

    Args:
        live_app: The app factory.

    Returns:
        The running app.
    """
    return live_app(talks=long_talks())


@pytest.fixture
def short_app(live_app: Callable[..., LiveApp]) -> LiveApp:
    """Start the app on talks with one-line descriptions, so every card fits on the screen with its description showing.

    Args:
        live_app: The app factory.

    Returns:
        The running app.
    """
    return live_app(talks=many_talks())


class TestFirstCard:
    """Start leads straight to a card."""

    def test_start_shows_the_first_title_the_prompt_and_the_description(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)

        assert current_title(page) in TITLES
        expect(page.get_by_text(PROMPT)).to_be_visible()
        expect(page.locator("#card-description")).to_be_visible()
        expect(page.locator("#card-title button")).to_have_attribute("aria-expanded", "true")
        expect(page.locator(".deck-hint")).to_have_text("Tap to hide the description")

    def test_the_title_is_set_as_text_and_not_as_html(self, page: Page, live_app: Callable[..., LiveApp]) -> None:
        app = live_app(talks=[{"code": "ZQ-001", "title": TITLES[3], "description": "Short."}])

        begin_voting(page, app)

        expect(page.locator("#card-title")).to_have_text(TITLES[3])
        expect(page.locator("#card-title b")).to_have_count(0)

    def test_the_description_keeps_its_lists_and_code(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)

        expect(page.locator("#card-description li")).to_have_count(3)
        expect(page.locator("#card-description pre")).to_be_visible()


class TestExpandingACard:
    """The description shows from the start. Tapping the card hides it, and tapping again shows it."""

    def test_tap_hides_the_description_and_tap_shows_it(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)

        page.locator(".deck-prompt").tap()
        expect(page.locator("#card-description")).to_be_hidden()
        expect(page.locator(".deck-hint")).to_have_text("Tap to read the description")
        page.locator("#card-title").tap()
        expect(page.locator("#card-description")).to_be_visible()
        expect(page.locator(".deck-hint")).to_have_text("Tap to hide the description")

    def test_enter_and_space_on_the_expand_control_collapse_and_expand(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        control = page.locator("#card-title button")

        control.focus()
        page.keyboard.press("Enter")
        expect(page.locator("#card-description")).to_be_hidden()
        expect(control).to_have_attribute("aria-expanded", "false")
        page.keyboard.press("Space")
        expect(page.locator("#card-description")).to_be_visible()
        expect(control).to_have_attribute("aria-expanded", "true")

    def test_a_new_card_starts_open_even_when_the_last_one_was_closed(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        page.locator("#card-title button").click()
        expect(page.locator("#card-description")).to_be_hidden()
        title = current_title(page)

        page.get_by_role("button", name="Not for me").click()
        next_card_after(page, title)

        expect(page.locator("#card-description")).to_be_visible()
        expect(page.locator("#card-title button")).to_have_attribute("aria-expanded", "true")
        expect(page.locator(".deck-hint")).to_have_text("Tap to hide the description")


class TestVoteButtons:
    """Each button does its job."""

    @pytest.mark.parametrize(
        ("button", "value"),
        [("I'd go", "yes"), ("Not for me", "no"), ("Can't miss it", "super"), ("Skip", "skip")],
    )
    def test_a_button_records_its_vote_and_shows_another_card(
        self, page: Page, app: LiveApp, button: str, value: str
    ) -> None:
        begin_voting(page, app)
        title = current_title(page)

        page.get_by_role("button", name=re.compile(re.escape(button))).click()

        assert next_card_after(page, title) != title
        assert app.recorded_votes() == {title: value}

    def test_undo_brings_the_card_back_and_removes_the_vote(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        title = current_title(page)
        page.get_by_role("button", name="I'd go").click()
        next_card_after(page, title)

        page.get_by_role("button", name="Undo").click()

        expect(page.locator("#card-title")).to_have_text(title)
        assert app.recorded_votes() == {}

    def test_undo_is_disabled_before_the_first_vote(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)

        expect(page.get_by_role("button", name="Undo")).to_be_disabled()


class TestKeys:
    """The keys do what the buttons do."""

    @pytest.mark.parametrize(
        ("key", "value"), [("ArrowRight", "yes"), ("ArrowLeft", "no"), ("ArrowUp", "super"), ("s", "skip")]
    )
    def test_a_key_records_its_vote(self, page: Page, short_app: LiveApp, key: str, value: str) -> None:
        begin_voting(page, short_app)
        title = current_title(page)

        page.keyboard.press(key)

        next_card_after(page, title)
        assert short_app.recorded_votes() == {title: value}

    def test_u_and_s_work_with_caps_lock_on(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        title = current_title(page)
        page.evaluate("window.dispatchEvent(new KeyboardEvent('keydown', {key: 'S', shiftKey: false}))")
        skipped = next_card_after(page, title)
        assert app.recorded_votes() == {title: "skip"}

        page.evaluate("window.dispatchEvent(new KeyboardEvent('keydown', {key: 'U', shiftKey: false}))")

        expect(page.locator("#card-title")).to_have_text(title)
        assert app.recorded_votes() == {}
        assert skipped != title

    def test_u_undoes_the_last_vote(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        title = current_title(page)
        page.keyboard.press("ArrowRight")
        next_card_after(page, title)

        page.keyboard.press("u")

        expect(page.locator("#card-title")).to_have_text(title)
        assert app.recorded_votes() == {}

    def test_keys_do_nothing_while_a_dialog_is_open(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        page.evaluate("document.body.insertAdjacentHTML('beforeend', '<dialog open><p>Pick one</p></dialog>')")

        page.keyboard.press("ArrowRight")
        page.keyboard.press("s")
        page.wait_for_timeout(200)

        assert app.recorded_votes() == {}

    def test_keys_do_nothing_with_ctrl_alt_shift_or_meta_held(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)

        for chord in (
            "Control+ArrowRight",
            "Alt+ArrowLeft",
            "Meta+s",
            "Control+ArrowUp",
            "Shift+ArrowRight",
            "Shift+s",
            "Shift+ArrowUp",
        ):
            page.keyboard.press(chord)
        page.wait_for_timeout(200)

        assert app.recorded_votes() == {}

    def test_keys_do_nothing_while_focus_is_in_a_link_or_a_field(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        page.evaluate("document.body.insertAdjacentHTML('beforeend', '<input id=\"note\" type=\"text\">')")

        page.get_by_role("link", name="Privacy").focus()
        page.keyboard.press("ArrowRight")
        page.locator("#note").focus()
        page.keyboard.type("s")
        page.wait_for_timeout(200)

        assert app.recorded_votes() == {}

    def test_a_held_key_sends_one_vote_even_after_the_first_answer_arrives(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        page.evaluate(COUNT_REQUESTS)
        title = current_title(page)

        page.keyboard.press("ArrowRight")
        next_card_after(page, title)
        sent = page.evaluate(
            "() => { for (let held = 0; held < 3; held++)"
            " window.dispatchEvent(new KeyboardEvent('keydown', {key: 'ArrowRight', repeat: true}));"
            " return window.sent; }"
        )

        assert sent == 1

    def test_two_clicks_in_the_same_moment_send_one_vote(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        page.evaluate(COUNT_REQUESTS)

        sent = page.evaluate(
            "() => { const button = document.querySelector('button[data-value=yes]');"
            " button.click(); button.click(); return window.sent; }"
        )

        assert sent == 1

    def test_up_votes_and_does_not_scroll_when_the_whole_card_fits_with_its_description_showing(
        self, page: Page, short_app: LiveApp
    ) -> None:
        begin_voting(page, short_app)
        expect(page.locator("#card-description")).to_be_visible()
        page.evaluate(
            "() => { window.prevented = null;"
            " window.addEventListener('keydown', event => { window.prevented = event.defaultPrevented; }); }"
        )

        title = current_title(page)
        page.keyboard.press("ArrowUp")

        next_card_after(page, title)
        assert page.evaluate("window.prevented") is True
        assert short_app.recorded_votes() == {title: "super"}

    def test_up_votes_on_a_card_whose_long_description_scrolls_inside_it(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        page.locator("#card-description[data-scrolls=true]").wait_for()
        title = current_title(page)

        page.keyboard.press("ArrowUp")

        next_card_after(page, title)
        assert app.recorded_votes() == {title: "super"}

    def test_a_long_description_can_be_reached_with_tab_and_has_a_name(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        page.locator("#card-description[data-scrolls=true]").wait_for()
        page.locator("#card-title button").focus()

        page.keyboard.press("Tab")

        expect(page.get_by_role("region", name="Description")).to_be_focused()
        expect(page.locator("#card-description")).to_be_focused()

    def test_a_short_description_is_not_a_tab_stop(self, page: Page, short_app: LiveApp) -> None:
        begin_voting(page, short_app)

        expect(page.locator("#card-description")).to_be_visible()
        expect(page.locator("#card-description")).not_to_have_attribute("tabindex", "0")

    def test_arrow_keys_scroll_a_focused_description_and_do_not_vote(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        page.locator("#card-description[data-scrolls=true]").wait_for()
        title = current_title(page)
        page.locator("#card-description").focus()

        page.keyboard.press("ArrowDown")
        page.keyboard.press("ArrowDown")
        after_down = page.evaluate(SETTLED_SCROLL)
        page.keyboard.press("ArrowUp")
        after_up = page.evaluate(SETTLED_SCROLL)
        page.keyboard.press("ArrowRight")
        page.keyboard.press("ArrowLeft")

        assert after_down > 0
        assert after_up < after_down
        assert page.evaluate("window.scrollY") == 0
        expect(page.locator("#card-title")).to_have_text(title)
        assert app.recorded_votes() == {}

    def test_up_scrolls_the_page_and_does_not_vote_when_large_text_leaves_no_room_for_the_card(
        self, page: Page, app: LiveApp
    ) -> None:
        page.add_init_script(
            "document.addEventListener('DOMContentLoaded', () => {"
            " document.documentElement.style.fontSize = '200%'; });"
        )
        begin_voting(page, app)
        title = current_title(page)
        page.locator("#card").focus()
        page.keyboard.press("ArrowDown")
        page.keyboard.press("ArrowDown")
        page.wait_for_function("window.scrollY > 0")
        scrolled = page.evaluate(SETTLED_PAGE_SCROLL)

        page.keyboard.press("ArrowUp")

        assert page.evaluate(SETTLED_PAGE_SCROLL) < scrolled
        expect(page.locator("#card-title")).to_have_text(title)
        assert app.recorded_votes() == {}


class TestQuestionCards:
    """A question is required, so it has no Skip."""

    @pytest.fixture
    def question_page(self, page: Page, live_app: Callable[..., LiveApp]) -> tuple[Page, LiveApp]:
        """Open the deck at the question, which comes before every talk.

        Args:
            page: The browser page.
            live_app: The app factory.

        Returns:
            The page, on the question card, and the app.
        """
        app = live_app(talks=long_talks(), questions_toml=QUESTION_WITH_DETAIL)
        begin_voting(page, app)
        page.get_by_text(QUESTION_LABEL, exact=True).wait_for()
        return page, app

    def test_it_is_labeled_and_offers_three_answers(self, question_page: tuple[Page, LiveApp]) -> None:
        page, _app = question_page

        expect(page.locator("#card")).to_have_attribute("data-kind", "question")
        expect(page.locator("#card-title")).to_have_text("Is this your first PyTexas?")
        for name in ("Yes", "No", "Super yes"):
            expect(page.get_by_role("button", name=name, exact=True)).to_be_visible()
        expect(page.get_by_role("button", name=re.compile("I'd go|Not for me"))).to_have_count(0)

    def test_it_has_no_skip_button_and_the_s_key_does_nothing(self, question_page: tuple[Page, LiveApp]) -> None:
        page, app = question_page
        before = app.recorded_votes()

        page.keyboard.press("s")
        page.wait_for_timeout(300)

        expect(page.get_by_role("button", name="Skip")).to_have_count(0)
        expect(page.locator("#card-title")).to_have_text("Is this your first PyTexas?")
        assert app.recorded_votes() == before

    def test_the_next_talk_appears_only_after_an_answer(self, question_page: tuple[Page, LiveApp]) -> None:
        page, app = question_page

        page.get_by_role("button", name="Yes", exact=True).click()

        assert next_card_after(page, "Is this your first PyTexas?") in TITLES
        assert app.recorded_votes()["Is this your first PyTexas?"] == "yes"

    def test_its_detail_shows_and_hides_like_a_description(self, question_page: tuple[Page, LiveApp]) -> None:
        page, _app = question_page

        expect(page.locator("#card-description")).to_be_visible()
        expect(page.locator("#card-description")).to_contain_text("welcome table")
        page.locator("#card-title button").click()
        expect(page.locator("#card-description")).to_be_hidden()

    def test_super_yes_does_not_use_a_cant_miss_it(self, question_page: tuple[Page, LiveApp]) -> None:
        page, _app = question_page

        page.get_by_role("button", name="Super yes").click()
        page.get_by_text(PROMPT).wait_for()

        expect(page.get_by_role("button", name=re.compile("Can't miss it"))).to_contain_text("5 left")


class TestQuestionWithoutDetail:
    """A question with no detail has nothing to expand."""

    def test_it_offers_no_expand_control_and_a_tap_shows_nothing(
        self, page: Page, live_app: Callable[..., LiveApp]
    ) -> None:
        app = live_app(talks=long_talks(), questions_toml=QUESTION)
        begin_voting(page, app)
        page.get_by_text(QUESTION_LABEL, exact=True).wait_for()

        page.locator("#card").click()

        expect(page.locator("#card-title")).to_have_text("Is this your first PyTexas?")
        expect(page.locator("#card-title button")).to_have_count(0)
        expect(page.locator(".deck-hint")).to_be_hidden()
        expect(page.locator("#card-description")).to_be_hidden()


class TestSettling:
    """A tap that lands just after the answer arrives is not meant for the new card."""

    @pytest.mark.parametrize("second", ["no button", "left key", "skip button", "skip key", "undo button", "undo key"])
    def test_input_inside_the_settle_time_is_ignored_and_works_after_it(
        self, page: Page, app: LiveApp, second: str
    ) -> None:
        begin_voting_on_clock(page, app)
        title = current_title(page)

        page.get_by_role("button", name="I'd go").click()
        next_card_after(page, title, ready=False)
        give_input(page, second)
        ignored = page.evaluate("window.sent")
        page.clock.run_for(1000)
        wait_until_ready(page)
        give_input(page, second)
        accepted = page.evaluate("window.sent")

        assert (ignored, accepted) == (1, 2)


def give_input(page: Page, name: str) -> None:
    """Make one of the inputs that vote or undo.

    Args:
        page: The browser page on the deck.
        name: Which input: "no button", "left key", "skip button", "skip key", "undo button", or "undo key".

    Raises:
        ValueError: When the name is not one of those.
    """
    match name:
        case "no button":
            page.get_by_role("button", name="Not for me").click()
        case "left key":
            page.keyboard.press("ArrowLeft")
        case "skip button":
            page.get_by_role("button", name="Skip").click()
        case "skip key":
            page.keyboard.press("s")
        case "undo button":
            page.get_by_role("button", name="Undo").click()
        case "undo key":
            page.keyboard.press("u")
        case _:
            raise ValueError(name)


class TestCounts:
    """The header and the Can't miss it button keep count."""

    def test_the_header_counts_talks_seen_and_the_button_counts_picks_left(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        expect(page.locator("#progress")).to_have_text("0 talks seen")
        expect(page.get_by_role("button", name=re.compile("Can't miss it"))).to_contain_text("5 left")
        title = current_title(page)

        page.get_by_role("button", name=re.compile("Can't miss it")).click()
        next_card_after(page, title)

        expect(page.locator("#progress")).to_have_text("1 talk seen")
        expect(page.get_by_role("button", name=re.compile("Can't miss it"))).to_contain_text("4 left")

    def test_a_skip_counts_as_seen_and_keeps_every_pick(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        title = current_title(page)

        page.keyboard.press("s")
        next_card_after(page, title)

        expect(page.locator("#progress")).to_have_text("1 talk seen")
        expect(page.get_by_role("button", name=re.compile("Can't miss it"))).to_contain_text("5 left")


class TestResuming:
    """The server remembers the place."""

    def test_reloading_returns_to_the_same_card(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        first = current_title(page)
        page.keyboard.press("ArrowRight")
        title = next_card_after(page, first)

        page.reload()
        wait_until_ready(page)

        assert current_title(page) == title

    def test_a_returning_visit_skips_the_start_page(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)

        page.goto(app.url)

        expect(page).to_have_url(f"{app.url}/vote")


class TestFocusAndAnnouncements:
    """A screen reader and the keyboard follow the card."""

    def test_after_a_vote_focus_moves_to_the_card_and_its_title_is_announced(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        title = current_title(page)
        page.get_by_role("button", name="I'd go").click()

        new_title = next_card_after(page, title)

        expect(page.locator("#card")).to_be_focused()
        expect(page.get_by_role("status")).to_contain_text(new_title)

    def test_every_control_has_a_name_and_can_be_reached_with_tab(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        title = current_title(page)
        unnamed = page.evaluate(
            "() => [...document.querySelectorAll('button, a, input')]"
            ".filter(el => el.getClientRects().length > 0)"
            ".filter(el => !(el.getAttribute('aria-label') || el.textContent.trim())).length"
        )

        reached: set[str] = set()
        for _press in range(20):
            page.keyboard.press("Tab")
            reached.add(page.evaluate("document.activeElement.textContent.trim().replace(/\\s+/g, ' ')"))

        assert unnamed == 0
        assert title in reached
        for name in ("Not for me", "I'd go", "Skip", "Privacy"):
            assert any(name in text for text in reached), name
        assert any("Can't miss it" in text for text in reached)

    def test_every_tap_target_is_at_least_44_pixels_square(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        page.locator("#card-description").wait_for()

        small = page.evaluate(
            "() => [...document.querySelectorAll('button, a')]"
            ".filter(el => el.getClientRects().length > 0 && !el.closest('#card-description'))"
            ".map(el => [el.textContent.trim(), el.getBoundingClientRect()])"
            ".filter(([, box]) => box.width < 44 || box.height < 44).map(([text]) => text)"
        )

        assert small == []


class TestLayout:
    """The page fits the phone and the buttons stay put."""

    def test_the_vote_buttons_do_not_move_between_cards_or_when_a_description_closes(
        self, page: Page, app: LiveApp
    ) -> None:
        begin_voting(page, app)
        top_of_actions = "document.querySelector('#actions').getBoundingClientRect().top"
        tops: set[float] = set()

        for position in range(len(TITLES)):
            title = current_title(page)
            tops.add(page.evaluate(top_of_actions))
            page.locator("#card-title button").click()
            expect(page.locator("#card-description")).to_be_hidden()
            tops.add(page.evaluate(top_of_actions))
            page.keyboard.press("ArrowRight")
            if position < len(TITLES) - 1:
                next_card_after(page, title)

        assert len(tops) == 1

    def test_the_vote_buttons_sit_in_the_same_place_on_a_question_card(
        self, page: Page, live_app: Callable[..., LiveApp]
    ) -> None:
        app = live_app(talks=long_talks(), questions_toml=QUESTION)
        top_of_actions = "document.querySelector('#actions').getBoundingClientRect().top"
        begin_voting(page, app)
        page.get_by_text(QUESTION_LABEL, exact=True).wait_for()
        question_top = page.evaluate(top_of_actions)

        page.keyboard.press("ArrowRight")
        page.get_by_text(PROMPT).wait_for()

        assert page.evaluate(top_of_actions) == question_top

    def test_the_longest_title_is_set_in_large_type(self, page: Page, live_app: Callable[..., LiveApp]) -> None:
        title = (
            "Building a Calm Background Job System in Python That Survives "
            + "Restarts, Retries, Deploys, and Traffic Spikes"
        )
        assert len(title) <= LONGEST_TITLE_LENGTH
        app = live_app(talks=[{"code": "ZQ-001", "title": title, "description": "Short."}])

        begin_voting(page, app)

        size = page.evaluate("parseFloat(getComputedStyle(document.querySelector('#card-title')).fontSize)")
        assert size >= 24
        assert page.evaluate("document.documentElement.scrollWidth") <= 390

    def test_nothing_scrolls_sideways_at_320_pixels(self, page: Page, live_app: Callable[..., LiveApp]) -> None:
        app = live_app(talks=long_talks(), questions_toml=QUESTION)
        page.set_viewport_size({"width": 320, "height": 640})

        def overflow() -> int:
            width: int = page.evaluate("document.documentElement.scrollWidth")
            return width - 320

        page.goto(app.url)
        assert overflow() <= 0
        page.get_by_role("button", name="Start").click()
        wait_until_ready(page)
        page.get_by_text(QUESTION_LABEL, exact=True).wait_for()
        assert overflow() <= 0
        page.get_by_role("button", name="Yes", exact=True).click()
        page.locator("#card-description").wait_for()
        assert overflow() <= 0
        page.locator("#card-title button").click()
        expect(page.locator("#card-description")).to_be_hidden()
        assert overflow() <= 0
        page.goto(f"{app.url}/review")
        assert overflow() <= 0


class TestTextSize:
    """The vote buttons hold their text on a small screen and with large text, and stay put from card to card."""

    @pytest.mark.parametrize(
        ("width", "height", "text_size"),
        [(320, 568, "100%"), (1280, 800, "100%"), (390, 844, "200%"), (320, 568, "200%")],
    )
    def test_buttons_hold_their_text_and_stay_in_place(
        self, page: Page, live_app: Callable[..., LiveApp], width: int, height: int, text_size: str
    ) -> None:
        app = live_app(talks=long_talks(), questions_toml=QUESTION)
        page.set_viewport_size({"width": width, "height": height})
        page.add_init_script(
            "document.addEventListener('DOMContentLoaded', () => {"
            f" document.documentElement.style.fontSize = '{text_size}'; }});"
        )
        begin_voting(page, app)

        page.get_by_text(QUESTION_LABEL, exact=True).wait_for()
        question = page.evaluate(MEASURE_BUTTONS)
        page.keyboard.press("ArrowRight")
        page.get_by_text(PROMPT).wait_for()
        talk = page.evaluate(MEASURE_BUTTONS)

        for measured in (talk, question):
            assert measured["clipped"] == []
            assert measured["offscreen"] == []
            assert measured["pageOverflow"] <= 0
        if text_size == "100%":
            assert talk["fixed"] is True
        if talk["fixed"] and question["fixed"]:
            assert talk["top"] == question["top"]
