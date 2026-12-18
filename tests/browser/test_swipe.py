"""Browser tests for swiping the card, using real mouse and touch events."""

import re
from typing import TYPE_CHECKING, Literal

import pytest
from playwright.sync_api import expect

from tests.browser.pages import (
    APPLY_ROOT_SIZE,
    QUESTION,
    SET_ROOT_SIZE,
    Hand,
    begin_voting,
    begin_voting_on_clock,
    current_title,
    long_talks,
    many_talks,
    next_card_after,
    prompt_point,
    wait_until_ready,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from playwright.sync_api import Page, Route

    from tests.browser.conftest import LiveApp

Pointer = Literal["mouse", "touch"]
CARD_TRANSFORM = "getComputedStyle(document.querySelector('#card')).transform"
HIDE = "document.querySelector('#card-title button').click()"
TOUCH_ACTION = "getComputedStyle(document.querySelector('#card')).touchAction"
TEXT_TOUCH_ACTION = "getComputedStyle(document.querySelector('#card-description')).touchAction"
TEXT_SCROLL = "document.querySelector('#card-description').scrollTop"
DIRECTIONS = {"right": (150, 0, "yes"), "left": (-150, 0, "no"), "up": (0, -150, "super")}


@pytest.fixture
def app(live_app: Callable[..., LiveApp]) -> LiveApp:
    """Start the app on talks with one-line descriptions, so every card fits on the screen with its description showing.

    Args:
        live_app: The app factory.

    Returns:
        The running app.
    """
    return live_app(talks=many_talks())


@pytest.fixture
def tall_app(live_app: Callable[..., LiveApp]) -> LiveApp:
    """Start the app on four talks whose descriptions are too long for the screen, so every card has to scroll.

    Args:
        live_app: The app factory.

    Returns:
        The running app.
    """
    return live_app(talks=long_talks())


def card_width(page: Page) -> float:
    """Measure the card.

    Args:
        page: The browser page on the deck.

    Returns:
        The card's width in pixels.
    """
    box = page.locator("#card").bounding_box()
    assert box is not None
    return box["width"]


def middle_of(page: Page, selector: str) -> tuple[float, float]:
    """Find the middle of the part of an element that is on screen.

    Args:
        page: The browser page on the deck.
        selector: The element to find.

    Returns:
        The horizontal and vertical position of its middle.
    """
    box = page.locator(selector).bounding_box()
    assert box is not None
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def assert_card_is_back(page: Page, app: LiveApp, title: str) -> None:
    """Check that the same card sits at rest, with no label and nothing recorded.

    Args:
        page: The browser page on the deck.
        app: The running app.
        title: The title of the card that should still be showing.
    """
    expect(page.locator("#drag-label")).to_be_hidden()
    expect(page.locator("#card-title")).to_have_text(title)
    expect(page.locator("#card")).to_have_css("transform", "none")
    assert app.recorded_votes() == {}


class TestSwipeVotes:
    """A drag past the threshold records the vote for its direction."""

    @pytest.mark.parametrize("pointer", ["mouse", "touch"])
    @pytest.mark.parametrize("direction", ["right", "left", "up"])
    def test_a_drag_past_the_threshold_records_its_vote(
        self, page: Page, app: LiveApp, pointer: Pointer, direction: str
    ) -> None:
        begin_voting(page, app)
        title = current_title(page)
        dx, dy, value = DIRECTIONS[direction]

        Hand(page, pointer).swipe(dx, dy)

        next_card_after(page, title)
        assert app.recorded_votes() == {title: value}

    def test_releasing_before_the_threshold_returns_the_card_and_records_nothing(
        self, page: Page, app: LiveApp
    ) -> None:
        begin_voting(page, app)
        title = current_title(page)

        Hand(page, "touch").swipe(60, 0)

        assert_card_is_back(page, app, title)

    @pytest.mark.parametrize(
        ("dx", "dy", "value"),
        [(130, -100, "yes"), (-130, -110, "no"), (60, -140, "super"), (110, 90, "yes"), (-70, 130, None)],
    )
    def test_a_diagonal_drag_uses_the_larger_direction(
        self, page: Page, app: LiveApp, dx: int, dy: int, value: str | None
    ) -> None:
        begin_voting(page, app)
        title = current_title(page)

        Hand(page, "touch").swipe(dx, dy)

        if value is None:
            page.wait_for_timeout(300)
            assert_card_is_back(page, app, title)
        else:
            next_card_after(page, title)
            assert app.recorded_votes() == {title: value}

    def test_dragging_down_records_nothing(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        title = current_title(page)

        Hand(page, "touch").swipe(0, 300)

        assert_card_is_back(page, app, title)

    def test_the_threshold_is_a_quarter_of_the_card_width_when_that_is_under_100_pixels(
        self, page: Page, app: LiveApp
    ) -> None:
        begin_voting(page, app)
        title = current_title(page)
        assert 80 < card_width(page) / 4 < 100

        Hand(page, "touch").swipe(80, 0)
        assert_card_is_back(page, app, title)

        page.set_viewport_size({"width": 320, "height": 568})
        page.reload()
        wait_until_ready(page)
        assert card_width(page) / 4 < 80
        Hand(page, "touch").swipe(80, 0)

        next_card_after(page, title)
        assert app.recorded_votes() == {title: "yes"}

    def test_a_swipe_inside_the_settle_time_is_ignored_like_a_tap(self, page: Page, app: LiveApp) -> None:
        begin_voting_on_clock(page, app)
        title = current_title(page)
        page.get_by_role("button", name="I'd go").click()
        next_card_after(page, title, ready=False)

        Hand(page, "mouse").swipe(150, 0)
        ignored = page.evaluate("window.sent")
        page.clock.run_for(1000)
        wait_until_ready(page)
        Hand(page, "mouse").swipe(150, 0)
        accepted = page.evaluate("window.sent")

        assert (ignored, accepted) == (1, 2)


class TestQuestionSwipes:
    """A question swipes with Yes, No, and Super yes, and has no Skip."""

    @pytest.mark.parametrize("direction", ["right", "left", "up"])
    def test_a_question_takes_the_same_swipes(
        self, page: Page, live_app: Callable[..., LiveApp], direction: str
    ) -> None:
        app = live_app(talks=long_talks(), questions_toml=QUESTION)
        begin_voting(page, app)
        page.get_by_text("Question from the organizers", exact=True).wait_for()
        dx, dy, value = DIRECTIONS[direction]

        Hand(page, "touch").swipe(dx, dy)

        next_card_after(page, "Is this your first PyTexas?")
        assert app.recorded_votes()["Is this your first PyTexas?"] == value

    @pytest.mark.parametrize(("direction", "label"), [("right", "Yes"), ("left", "No"), ("up", "Super yes")])
    def test_the_label_uses_the_question_words(
        self, page: Page, live_app: Callable[..., LiveApp], direction: str, label: str
    ) -> None:
        app = live_app(talks=long_talks(), questions_toml=QUESTION)
        begin_voting(page, app)
        page.get_by_text("Question from the organizers", exact=True).wait_for()
        dx, dy, _value = DIRECTIONS[direction]

        Hand(page, "touch").swipe(dx, dy, release=False)

        expect(page.locator("#drag-label")).to_have_text(label)


class TestDragLabel:
    """While a card is dragged, it tilts and says what letting go will record."""

    @pytest.mark.parametrize(
        ("direction", "label"), [("right", "I'd go"), ("left", "Not for me"), ("up", "Can't miss it")]
    )
    def test_the_label_names_what_would_be_recorded(self, page: Page, app: LiveApp, direction: str, label: str) -> None:
        begin_voting(page, app)
        dx, dy, _value = DIRECTIONS[direction]

        Hand(page, "touch").swipe(dx, dy, release=False)

        expect(page.locator("#drag-label")).to_have_text(label)
        assert app.recorded_votes() == {}

    def test_the_label_follows_the_finger_back_under_the_threshold(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        hand = Hand(page, "touch")
        point_x, point_y = hand.swipe(150, 0, release=False)
        expect(page.locator("#drag-label")).to_be_visible()

        hand.move(point_x + 30, point_y)

        expect(page.locator("#drag-label")).to_be_hidden()
        hand.release()
        assert app.recorded_votes() == {}

    def test_the_card_tilts_with_the_drag_and_comes_back_flat(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        hand = Hand(page, "touch")

        hand.swipe(60, 0, release=False)
        tilted = page.evaluate(CARD_TRANSFORM)
        hand.release()

        assert tilted != "none"
        expect(page.locator("#card")).to_have_css("transform", "none")

    @pytest.mark.parametrize("dx", [150, -150])
    def test_the_page_neither_zooms_out_nor_scrolls_sideways_while_the_card_is_out_to_the_side(
        self, page: Page, app: LiveApp, dx: int
    ) -> None:
        begin_voting(page, app)
        height = page.evaluate("window.innerHeight")
        hand = Hand(page, "touch")

        hand.swipe(dx, 0, release=False)

        expect(page.locator("#drag-label")).to_be_visible()
        assert page.evaluate("window.innerHeight") == height
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        hand.release()

    def test_the_live_region_stays_quiet_until_the_vote_is_recorded(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        title = current_title(page)
        before = page.locator("#announce").inner_text()
        hand = Hand(page, "touch")

        hand.swipe(150, 0, release=False)
        expect(page.locator("#drag-label")).to_be_visible()
        during = page.locator("#announce").inner_text()
        assert page.locator("#drag-label").get_attribute("aria-hidden") == "true"
        hand.release()

        new_title = next_card_after(page, title)
        assert during == before
        expect(page.locator("#announce")).to_have_text(new_title)


class TestLongDescription:
    """A long description scrolls inside the card. Up on the text scrolls it, and every other swipe still votes."""

    def test_an_upward_drag_on_the_text_scrolls_it_and_records_nothing(self, page: Page, tall_app: LiveApp) -> None:
        begin_voting(page, tall_app)
        page.locator("#card-description[data-scrolls=true]").wait_for()
        title = current_title(page)

        Hand(page, "touch").swipe(0, -200, start=middle_of(page, "#card-description"))

        page.wait_for_function(f"{TEXT_SCROLL} > 100")
        assert page.evaluate("window.scrollY") == 0
        expect(page.locator("#drag-label")).to_be_hidden()
        expect(page.locator("#card-title")).to_have_text(title)
        assert tall_app.recorded_votes() == {}

    def test_a_swipe_up_from_the_title_of_the_same_card_votes(self, page: Page, tall_app: LiveApp) -> None:
        begin_voting(page, tall_app)
        page.locator("#card-description[data-scrolls=true]").wait_for()
        title = current_title(page)

        Hand(page, "touch").swipe(0, -110, start=middle_of(page, "#card-title"))

        next_card_after(page, title)
        assert tall_app.recorded_votes() == {title: "super"}

    @pytest.mark.parametrize(("direction", "value"), [("right", "yes"), ("left", "no")])
    def test_left_and_right_swipes_that_start_on_the_text_still_vote(
        self, page: Page, tall_app: LiveApp, direction: str, value: str
    ) -> None:
        begin_voting(page, tall_app)
        page.locator("#card-description[data-scrolls=true]").wait_for()
        title = current_title(page)
        dx, dy, _value = DIRECTIONS[direction]

        Hand(page, "touch").swipe(dx, dy, start=middle_of(page, "#card-description"))

        next_card_after(page, title)
        assert tall_app.recorded_votes() == {title: value}

    def test_the_mouse_wheel_scrolls_the_text_and_records_nothing(
        self, page: Page, live_app: Callable[..., LiveApp]
    ) -> None:
        app = live_app(talks=long_talks())
        page.set_viewport_size({"width": 1280, "height": 800})
        begin_voting(page, app)
        page.locator("#card-description[data-scrolls=true]").wait_for()

        page.mouse.move(*middle_of(page, "#card-description"))
        page.mouse.wheel(0, 300)

        page.wait_for_function(f"{TEXT_SCROLL} > 100")
        assert page.evaluate("window.scrollY") == 0
        assert app.recorded_votes() == {}

    def test_a_mouse_drag_across_the_description_selects_text_and_records_nothing(
        self, page: Page, tall_app: LiveApp
    ) -> None:
        app = tall_app
        begin_voting(page, app)
        page.locator("#card-description").wait_for()
        box = page.locator("#card-description p").first.bounding_box()
        assert box is not None

        Hand(page, "mouse").swipe(250, 0, start=(box["x"] + 2, box["y"] + 8))

        assert page.evaluate("window.getSelection().toString().length") > 10
        assert app.recorded_votes() == {}
        expect(page.locator("#card-description")).to_be_visible()

    def test_a_fade_marks_more_text_below_and_goes_away_at_the_end(self, page: Page, tall_app: LiveApp) -> None:
        begin_voting(page, tall_app)
        text = page.locator("#card-description")
        expect(text).to_have_attribute("data-more", "true")
        assert text.evaluate("element => getComputedStyle(element).maskImage") != "none"

        text.evaluate("element => { element.scrollTop = element.scrollHeight; }")

        expect(text).not_to_have_attribute("data-more", "true")
        assert text.evaluate("element => getComputedStyle(element).maskImage") == "none"

    def test_a_new_card_starts_with_its_text_at_the_top(self, page: Page, tall_app: LiveApp) -> None:
        begin_voting(page, tall_app)
        title = current_title(page)
        page.locator("#card-description").evaluate("element => { element.scrollTop = element.scrollHeight; }")

        page.get_by_role("button", name="Not for me").click()
        next_card_after(page, title)

        assert page.evaluate(TEXT_SCROLL) == 0
        expect(page.locator("#card-description")).to_have_attribute("data-more", "true")

    def test_hiding_the_description_leaves_a_card_whose_next_upward_drag_votes(
        self, page: Page, tall_app: LiveApp
    ) -> None:
        app = tall_app
        begin_voting(page, app)
        page.locator("#card-description").wait_for()
        title = current_title(page)

        page.evaluate(HIDE)
        Hand(page, "touch").swipe(0, -150)

        next_card_after(page, title)
        assert app.recorded_votes() == {title: "super"}

    def test_showing_the_description_again_makes_the_next_upward_drag_on_it_scroll_and_record_nothing(
        self, page: Page, tall_app: LiveApp
    ) -> None:
        app = tall_app
        begin_voting(page, app)
        title = current_title(page)
        page.evaluate(HIDE)
        expect(page.locator("#card-description")).to_be_hidden()

        page.evaluate(HIDE)
        page.locator("#card-description").wait_for()
        Hand(page, "touch").swipe(0, -200, start=middle_of(page, "#card-description"))

        page.wait_for_function(f"{TEXT_SCROLL} > 100")
        expect(page.locator("#card-title")).to_have_text(title)
        assert app.recorded_votes() == {}


class TestTapsAndDrags:
    """A drag is not a tap, and a tap with a little wobble is still a tap."""

    def test_a_tap_with_a_few_pixels_of_wobble_hides_the_description(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        point_x, point_y = prompt_point(page)

        page.mouse.move(point_x, point_y)
        page.mouse.down()
        page.mouse.move(point_x + 4, point_y + 3)
        page.mouse.up()

        expect(page.locator("#card-description")).to_be_hidden()

    def test_a_short_drag_does_not_hide_the_description(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        title = current_title(page)

        Hand(page, "mouse").swipe(50, 0)

        expect(page.locator("#card-description")).to_be_visible()
        assert_card_is_back(page, app, title)

    def test_a_tap_after_a_drag_still_hides_it(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        Hand(page, "mouse").swipe(50, 0)

        page.locator("#card").click(position={"x": 100, "y": 20})

        expect(page.locator("#card-description")).to_be_hidden()

    def test_a_tap_on_a_link_with_wobble_still_follows_it(self, page: Page, tall_app: LiveApp) -> None:
        page.context.route("https://docs.astral.sh/**", lambda route: route.fulfill(body="the docs"))
        begin_voting(page, tall_app)
        link = page.get_by_role("link", name="the uv docs")
        link.scroll_into_view_if_needed()
        box = link.bounding_box()
        assert box is not None
        point_x, point_y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2

        with page.expect_popup() as opened:
            page.mouse.move(point_x, point_y)
            page.mouse.down()
            page.mouse.move(point_x + 3, point_y + 2)
            page.mouse.up()

        opened.value.wait_for_url(re.compile(r"https://docs\.astral\.sh/"))

    def test_a_swipe_that_starts_on_a_link_votes_and_does_not_follow_it(self, page: Page, tall_app: LiveApp) -> None:
        app = tall_app
        followed: list[str] = []

        def refuse(route: Route) -> None:
            followed.append(route.request.url)
            route.abort()

        page.context.route("https://docs.astral.sh/**", refuse)
        begin_voting(page, app)
        title = current_title(page)
        link = page.get_by_role("link", name="the uv docs")
        link.scroll_into_view_if_needed()
        box = link.bounding_box()
        assert box is not None

        Hand(page, "touch").swipe(150, 0, start=(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2))

        next_card_after(page, title)
        assert app.recorded_votes() == {title: "yes"}
        assert followed == []


class TestCancelling:
    """Anything that is not a clean release puts the card back and records nothing."""

    def test_pointercancel_puts_the_card_back(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        title = current_title(page)
        hand = Hand(page, "touch")
        hand.swipe(150, 0, release=False)
        expect(page.locator("#drag-label")).to_be_visible()

        hand.cancel()

        assert_card_is_back(page, app, title)

    def test_a_second_finger_cancels_the_drag_and_the_rest_of_the_touch(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        title = current_title(page)
        hand = Hand(page, "touch")
        point_x, point_y = hand.swipe(60, 0, release=False)
        expect(page.locator("#card")).not_to_have_css("transform", "none")

        hand.press(point_x + 40, point_y + 200, finger=1)
        assert_card_is_back(page, app, title)
        hand.move(point_x + 200, point_y)
        hand.release(finger=1)
        hand.release(finger=0)

        assert_card_is_back(page, app, title)

    def test_a_new_touch_after_a_cancelled_one_votes_normally(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        title = current_title(page)
        hand = Hand(page, "touch")
        hand.swipe(60, 0, release=False)
        hand.cancel()
        expect(page.locator("#card")).to_have_css("transform", "none")

        Hand(page, "touch").swipe(150, 0)

        next_card_after(page, title)
        assert app.recorded_votes() == {title: "yes"}

    @pytest.mark.parametrize("way", ["moves out of the window", "leaves the window"])
    def test_the_pointer_leaving_the_window_puts_the_card_back(self, page: Page, app: LiveApp, way: str) -> None:
        begin_voting(page, app)
        title = current_title(page)
        hand = Hand(page, "mouse")
        _left, point_y = hand.swipe(150, 0, release=False)
        expect(page.locator("#drag-label")).to_be_visible()

        if way == "leaves the window":
            page.evaluate("document.documentElement.dispatchEvent(new MouseEvent('mouseleave'))")
        else:
            page.mouse.move(-40, point_y)
        hand.release()

        assert_card_is_back(page, app, title)

    def test_a_tab_switch_puts_the_card_back(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        title = current_title(page)
        hand = Hand(page, "mouse")
        hand.swipe(150, 0, release=False)
        expect(page.locator("#drag-label")).to_be_visible()

        page.evaluate(
            "() => { Object.defineProperty(document, 'visibilityState', { get: () => 'hidden', configurable: true });"
            " document.dispatchEvent(new Event('visibilitychange')); }"
        )
        hand.release()

        assert_card_is_back(page, app, title)

    @pytest.mark.parametrize("button", ["right", "middle"])
    def test_a_right_or_middle_button_drag_does_nothing(
        self, page: Page, app: LiveApp, button: Literal["right", "middle"]
    ) -> None:
        begin_voting(page, app)
        title = current_title(page)
        point_x, point_y = prompt_point(page)

        page.mouse.move(point_x, point_y)
        page.mouse.down(button=button)
        page.mouse.move(point_x + 150, point_y, steps=6)
        expect(page.locator("#drag-label")).to_be_hidden()
        page.mouse.up(button=button)

        assert_card_is_back(page, app, title)

    def test_pressing_another_button_during_a_drag_puts_the_card_back(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        title = current_title(page)
        hand = Hand(page, "mouse")
        point_x, point_y = hand.swipe(150, 0, release=False)

        page.mouse.down(button="right")
        page.mouse.move(point_x + 160, point_y)
        page.mouse.up(button="right")
        hand.release()

        assert_card_is_back(page, app, title)


class TestLeavingCard:
    """The next card does not wait for the old one to finish leaving, and a failed vote brings the card back."""

    def test_the_next_card_shows_while_the_old_one_is_still_flying_away(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        title = current_title(page)
        page.evaluate(
            "() => { const animate = Element.prototype.animate;"
            " Element.prototype.animate = function (...args) { const run = animate.apply(this, args); run.pause();"
            " return run; }; }"
        )

        Hand(page, "touch").swipe(150, 0)

        new_title = next_card_after(page, title, ready=False)
        assert new_title != title
        expect(page.locator(".deck-ghost")).to_have_count(1)
        expect(page.locator("#card")).to_be_visible()

    def test_a_failed_vote_brings_the_same_card_back(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        title = current_title(page)
        page.route(
            "**/api/votes/*",
            lambda route: route.fulfill(status=422, content_type="application/json", body='{"error": "bad"}'),
        )

        Hand(page, "touch").swipe(150, 0)

        expect(page.get_by_role("alert")).to_be_visible()
        expect(page.locator("#card")).to_be_visible()
        expect(page.locator("#card-title")).to_have_text(title)
        expect(page.locator(".deck-ghost")).to_have_count(0)
        assert app.recorded_votes() == {}


class TestTouchScrolling:
    """Long text scrolls inside the card. A card with no room on the screen scrolls the page, with Up by swipe off."""

    def test_a_card_that_fits_blocks_scrolling_and_a_card_that_does_not_fit_allows_it(
        self, page: Page, live_app: Callable[..., LiveApp]
    ) -> None:
        title = "Building a Calm Background Job System in Python That Survives Restarts, Retries, and Deploys"
        app = live_app(talks=[{"code": "ZQ-001", "title": title, "description": "A short description."}])
        page.add_init_script(APPLY_ROOT_SIZE)
        begin_voting(page, app)
        expect(page.locator("#card-description")).to_be_visible()
        assert page.evaluate(TOUCH_ACTION) == "none"

        page.set_viewport_size({"width": 320, "height": 568})
        page.evaluate(SET_ROOT_SIZE, 200)
        page.reload()
        wait_until_ready(page)
        assert page.evaluate(TOUCH_ACTION) == "pan-y"

        Hand(page, "touch").swipe(0, -250, start=(160, 400))
        page.wait_for_function("window.scrollY > 50")
        assert app.recorded_votes() == {}

        page.evaluate("window.scrollTo(0, 0)")
        Hand(page, "touch").swipe(0, -150, start=(160, 300))
        page.wait_for_timeout(300)
        assert app.recorded_votes() == {}

        page.evaluate("window.scrollTo(0, 0)")
        Hand(page, "touch").swipe(150, 0, start=(160, 300))
        expect(page.locator("#drag-label")).to_be_hidden()
        expect(page.locator("#finished")).to_be_visible()
        assert app.recorded_votes() == {title: "yes"}

    def test_only_a_description_with_more_text_than_fits_takes_vertical_touches(
        self, page: Page, tall_app: LiveApp
    ) -> None:
        begin_voting(page, tall_app)
        page.locator("#card-description[data-scrolls=true]").wait_for()

        assert page.evaluate(TOUCH_ACTION) == "none"
        assert page.evaluate(TEXT_TOUCH_ACTION) == "pan-y"

    def test_a_swipe_up_that_starts_on_a_short_description_votes(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        expect(page.locator("#card-description")).to_be_visible()
        assert page.evaluate(TOUCH_ACTION) == "none"
        assert page.evaluate(TEXT_TOUCH_ACTION) != "pan-y"
        title = current_title(page)

        Hand(page, "touch").swipe(0, -150, start=middle_of(page, "#card-description"))

        next_card_after(page, title)
        assert app.recorded_votes() == {title: "super"}


class TestReducedMotion:
    """With reduced motion, voting works and the card does not tilt or fly."""

    def test_the_card_stays_flat_and_nothing_flies_but_the_vote_counts(self, page: Page, app: LiveApp) -> None:
        page.emulate_media(reduced_motion="reduce")
        begin_voting(page, app)
        title = current_title(page)
        hand = Hand(page, "touch")

        hand.swipe(150, 0, release=False)
        assert page.evaluate(CARD_TRANSFORM) == "none"
        expect(page.locator("#drag-label")).to_have_text("I'd go")
        hand.release()

        next_card_after(page, title)
        assert app.recorded_votes() == {title: "yes"}
        expect(page.locator(".deck-ghost")).to_have_count(0)
