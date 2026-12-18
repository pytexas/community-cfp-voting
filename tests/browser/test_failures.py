"""Browser tests for what the deck shows when something goes wrong, and when JavaScript is off."""

import json
from typing import TYPE_CHECKING

import pytest
from playwright.sync_api import expect

from tests.browser.conftest import PHONE
from tests.browser.pages import begin_voting, current_title, long_talks, many_talks, next_card_after, wait_until_ready

if TYPE_CHECKING:
    from collections.abc import Callable

    from playwright.sync_api import Browser, Page, Route

    from tests.browser.conftest import LiveApp


@pytest.fixture
def app(live_app: Callable[..., LiveApp]) -> LiveApp:
    """Start the app on four long talks.

    Args:
        live_app: The app factory.

    Returns:
        The running app.
    """
    return live_app(talks=long_talks())


class TestWithoutJavaScript:
    """The deck needs scripts, so it says so."""

    def test_the_page_says_javascript_is_needed_and_links_to_the_review_page(
        self, browser: Browser, app: LiveApp
    ) -> None:
        context = browser.new_context(viewport=PHONE, java_script_enabled=False)
        page = context.new_page()

        page.goto(app.url)
        page.get_by_role("button", name="Start").click()

        expect(page.locator("noscript .notice")).to_contain_text("needs JavaScript")
        expect(page.locator("noscript .notice")).to_be_visible()
        expect(page.get_by_role("link", name="Review My Votes")).to_be_visible()
        context.close()


class TestLoadingTheDeck:
    """A failed first load says what happened and can be tried again."""

    def test_a_failed_load_shows_a_message_and_try_again_works(self, page: Page, app: LiveApp) -> None:
        page.route("**/api/deck", lambda route: route.abort())
        page.goto(app.url)
        page.get_by_role("button", name="Start").click()

        expect(page.get_by_role("alert")).to_contain_text("could not load")
        page.unroute("**/api/deck")
        page.get_by_role("button", name="Try again").click()

        expect(page.locator("#card-title")).to_be_visible()
        expect(page.get_by_role("alert")).to_have_count(0)


class TestVotesFromAnotherTab:
    """A second tab can move the voter on, and the first tab follows without an error."""

    def test_a_card_voted_in_another_tab_changes_that_vote_and_moves_on(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        title = current_title(page)
        other_tab = page.context.new_page()
        other_tab.goto(f"{app.url}/vote")
        wait_until_ready(other_tab)
        other_tab.keyboard.press("ArrowRight")
        current = next_card_after(other_tab, title)

        page.keyboard.press("ArrowLeft")

        assert next_card_after(page, title) == current
        expect(page.get_by_role("alert")).to_have_count(0)
        assert app.recorded_votes() == {title: "no"}

    def test_a_card_not_current_answer_moves_to_the_current_card_without_an_error(
        self, page: Page, app: LiveApp
    ) -> None:
        begin_voting(page, app)
        title = current_title(page)
        other_tab = page.context.new_page()
        other_tab.goto(f"{app.url}/vote")
        wait_until_ready(other_tab)
        other_tab.keyboard.press("ArrowRight")
        current = next_card_after(other_tab, title)
        state = other_tab.request.get(f"{app.url}/api/deck").json()
        page.route(
            "**/api/votes/*",
            lambda route: route.fulfill(
                status=409,
                content_type="application/json",
                body=json.dumps({"error": "card_not_current", "state": state}),
            ),
        )

        page.keyboard.press("ArrowLeft")

        assert next_card_after(page, title) == current
        expect(page.get_by_role("alert")).to_have_count(0)


class TestStoppingPointsAndTheEnd:
    """A stopping point and the end of the deck show a plain message."""

    def test_a_stopping_point_offers_keep_going_and_never_mentions_unused_picks(
        self, page: Page, live_app: Callable[..., LiveApp]
    ) -> None:
        app = live_app(talks=long_talks(), numbers={"stop_every": 2})
        begin_voting(page, app)
        title = current_title(page)
        page.keyboard.press("ArrowRight")
        next_card_after(page, title)
        page.keyboard.press("ArrowRight")

        stop = page.locator("#stop")
        expect(stop).to_contain_text("come back")
        expect(stop).not_to_contain_text("Can't miss it")
        page.get_by_role("button", name="Keep going").click()

        expect(page.locator("#card-title")).to_be_visible()

    def test_after_the_last_card_a_thank_you_links_to_the_review_page(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        for _card in range(3):
            title = current_title(page)
            page.keyboard.press("ArrowRight")
            next_card_after(page, title)
        page.keyboard.press("ArrowRight")

        expect(page.locator("#finished")).to_contain_text("Thank You")
        page.locator("#finished").get_by_role("link", name="Review your votes").click()
        expect(page).to_have_url(f"{app.url}/review")


class TestUndo:
    """Undo is offered on the last panel, and it is never offered on a state the page cannot trust."""

    @pytest.mark.parametrize("how", ["button", "key"])
    def test_the_thank_you_panel_has_an_undo_that_brings_the_last_card_back(
        self, page: Page, live_app: Callable[..., LiveApp], how: str
    ) -> None:
        app = live_app(talks=many_talks(1))
        begin_voting(page, app)
        title = current_title(page)
        page.keyboard.press("ArrowRight")
        page.locator("#finished[data-ready=true]").wait_for()

        if how == "button":
            page.locator("#finished").get_by_role("button", name="Undo").click()
        else:
            page.keyboard.press("u")

        expect(page.locator("#card-title")).to_have_text(title)
        expect(page.locator("#finished")).to_be_hidden()
        assert app.recorded_votes() == {}

    def test_a_skipped_last_card_can_be_undone_too(self, page: Page, live_app: Callable[..., LiveApp]) -> None:
        app = live_app(talks=many_talks(1))
        begin_voting(page, app)
        page.keyboard.press("s")
        page.locator("#finished[data-ready=true]").wait_for()

        page.locator("#finished").get_by_role("button", name="Undo").click()
        expect(page.locator("#card-title")).to_be_visible()

    def test_an_undo_whose_answer_is_lost_shows_the_server_state_and_is_not_repeated(
        self, page: Page, app: LiveApp
    ) -> None:
        begin_voting(page, app)
        for _card in range(3):
            title = current_title(page)
            page.keyboard.press("ArrowRight")
            next_card_after(page, title)
        assert app.vote_count() == 3
        answered = current_title(page)

        def reach_the_server_then_drop_the_answer(route: Route) -> None:
            route.fetch()
            route.abort()

        page.route("**/api/undo", reach_the_server_then_drop_the_answer, times=1)
        page.keyboard.press("u")

        expect(page.get_by_role("alert")).to_contain_text("may not have")
        assert app.vote_count() == 2
        assert current_title(page) != answered
        assert page.evaluate("document.querySelector('#progress').textContent") == "2 talks seen"

    @pytest.mark.parametrize("on_last_panel", [False, True])
    def test_an_undo_over_the_rate_limit_did_not_happen_and_can_be_tried_again(
        self, page: Page, live_app: Callable[..., LiveApp], on_last_panel: bool
    ) -> None:
        app = live_app(talks=many_talks(1 if on_last_panel else 4))
        begin_voting(page, app)
        title = current_title(page)
        page.keyboard.press("ArrowRight")
        if on_last_panel:
            page.locator("#finished[data-ready=true]").wait_for()
        else:
            next_card_after(page, title)
        assert app.vote_count() == 1
        refuse = lambda route: route.fulfill(  # noqa: E731
            status=429, headers={"Retry-After": "1"}, json={"error": "rate_limited"}
        )

        page.route("**/api/undo", refuse, times=1)
        page.keyboard.press("u")

        expect(page.get_by_role("alert")).to_contain_text("Slow down")
        assert app.vote_count() == 1
        undo = page.locator("#finished" if on_last_panel else "body").get_by_role("button", name="Undo")
        expect(undo).to_be_enabled()
        undo.click()
        expect(page.locator("#card-title")).to_be_visible()
        assert app.vote_count() == 0

    def test_a_reread_that_is_over_the_rate_limit_leaves_undo_off_and_says_so(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        for _card in range(3):
            title = current_title(page)
            page.keyboard.press("ArrowRight")
            next_card_after(page, title)

        def reach_the_server_then_drop_the_answer(route: Route) -> None:
            route.fetch()
            route.abort()

        page.route("**/api/undo", reach_the_server_then_drop_the_answer, times=1)
        page.route("**/api/deck", lambda route: route.fulfill(status=429, json={"error": "rate_limited"}))
        page.keyboard.press("u")

        expect(page.get_by_role("alert")).to_contain_text("Reload")
        expect(page.get_by_role("button", name="Undo")).to_be_disabled()
        assert app.vote_count() == 2

    def test_when_the_server_state_cannot_be_read_either_undo_stays_off(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        for _card in range(3):
            title = current_title(page)
            page.keyboard.press("ArrowRight")
            next_card_after(page, title)

        def reach_the_server_then_drop_the_answer(route: Route) -> None:
            route.fetch()
            route.abort()

        page.route("**/api/undo", reach_the_server_then_drop_the_answer, times=1)
        page.route("**/api/deck", lambda route: route.abort())
        page.keyboard.press("u")

        expect(page.get_by_role("alert")).to_contain_text("Reload")
        expect(page.get_by_role("button", name="Undo")).to_be_disabled()
        page.keyboard.press("u")
        page.get_by_role("button", name="Undo").click(force=True)
        assert app.vote_count() == 2
