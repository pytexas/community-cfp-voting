"""Browser tests for what the deck shows when something goes wrong, and when JavaScript is off."""

import json
import re
from typing import TYPE_CHECKING

import pytest
from playwright.sync_api import expect

from tests.browser.conftest import PHONE
from tests.browser.pages import begin_voting, current_title, long_talks, next_card_after, wait_until_ready

if TYPE_CHECKING:
    from collections.abc import Callable

    from playwright.sync_api import Browser, Page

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


class TestFailedVotes:
    """A vote that cannot be saved never loses the card or leaves the page stuck."""

    def test_a_network_failure_keeps_the_card_and_the_next_try_works(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        title = current_title(page)
        page.route("**/api/votes/*", lambda route: route.abort())

        page.get_by_role("button", name="I'd go").click()

        expect(page.get_by_role("alert")).to_contain_text("did not save")
        assert current_title(page) == title
        page.unroute("**/api/votes/*")
        page.get_by_role("button", name="I'd go").click()
        next_card_after(page, title)
        assert app.recorded_votes() == {title: "yes"}
        expect(page.get_by_role("alert")).to_have_count(0)

    def test_a_server_error_keeps_the_card(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        title = current_title(page)
        page.route("**/api/votes/*", lambda route: route.fulfill(status=500, body="oops"))

        page.keyboard.press("ArrowRight")

        expect(page.get_by_role("alert")).to_contain_text("did not save")
        assert current_title(page) == title

    def test_a_vote_over_the_rate_limit_says_to_slow_down(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        title = current_title(page)
        page.route(
            "**/api/votes/*",
            lambda route: route.fulfill(
                status=429,
                headers={"Retry-After": "3"},
                content_type="application/json",
                body='{"error": "rate_limited"}',
            ),
        )

        page.keyboard.press("ArrowRight")

        expect(page.get_by_role("alert")).to_contain_text("Slow down a second")
        assert current_title(page) == title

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

    def test_a_vote_after_voting_closed_says_so_and_keeps_the_card(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        title = current_title(page)
        page.route(
            "**/api/votes/*",
            lambda route: route.fulfill(status=403, content_type="application/json", body='{"error": "voting_closed"}'),
        )

        page.keyboard.press("ArrowRight")

        expect(page.get_by_role("alert")).to_contain_text("Voting is closed")
        assert current_title(page) == title


class TestRunningOutOfCantMissIt:
    """Until the swap dialog exists, the sixth pick says so and keeps the card."""

    def test_a_sixth_pick_shows_a_message_and_keeps_the_card(
        self, page: Page, live_app: Callable[..., LiveApp]
    ) -> None:
        app = live_app(talks=long_talks(), numbers={"super_votes": 1})
        begin_voting(page, app)
        title = current_title(page)
        page.get_by_role("button", name=re.compile("Can't miss it")).click()
        second = next_card_after(page, title)

        page.get_by_role("button", name=re.compile("Can't miss it")).click()

        expect(page.get_by_role("alert")).to_contain_text("Can't miss it")
        assert current_title(page) == second
        page.get_by_role("button", name="I'd go").click()
        next_card_after(page, second)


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
