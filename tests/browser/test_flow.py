"""Browser tests for the flow around voting: the swap dialog, stopping points, bad connections, and the review page."""

import json
import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest
from playwright.sync_api import expect

from tests.browser.pages import (
    COUNT_REQUESTS,
    QUESTION,
    begin_voting,
    begin_voting_on_clock,
    current_title,
    install_clock,
    many_talks,
    next_card_after,
    pause_clock,
    settle,
    wait_until_ready,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from playwright.sync_api import Locator, Page, Route

    from tests.browser.conftest import LiveApp

CANT_MISS_IT = re.compile("Can't miss it")
JSON = "application/json"
MOVE_TO_NO = """
id => fetch('/api/votes/' + id, {
  method: 'PUT',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ value: 'no' }),
})
"""


def vote_value(route: Route) -> str:
    """Read the value a vote request carries.

    Args:
        route: The intercepted PUT /api/votes/{id} request.

    Returns:
        The vote value in its JSON body.
    """
    body = route.request.post_data_json
    assert isinstance(body, dict)
    return str(body["value"])


def origin_of(page: Page) -> str:
    """Read the address the page was served from.

    Args:
        page: A browser page on the app.

    Returns:
        The scheme, host, and port, such as "http://localhost:8000".
    """
    return page.url.rsplit("/", 1)[0]


def server_deck(page: Page) -> dict[str, Any]:
    """Ask the server where the page's voter stands, through a second client that shares the voter's cookie.

    Args:
        page: A browser page on the app.

    Returns:
        The JSON of GET /api/deck.
    """
    state: dict[str, Any] = page.context.request.get(f"{origin_of(page)}/api/deck").json()
    return state


def other_client_votes(page: Page, card_id: str, value: str) -> None:
    """Vote from a second client, as a second tab of the same voter would.

    Args:
        page: A browser page on the app, for the address and the cookie.
        card_id: The card's public ID.
        value: The vote value.
    """
    origin = origin_of(page)
    response = page.context.request.put(
        f"{origin}/api/votes/{card_id}", data={"value": value}, headers={"Origin": origin}
    )
    assert response.ok


def review_card_id(page: Page, title: str) -> str:
    """Find a voted card's public ID on the review page, which is where a voter's cards are listed.

    Args:
        page: A browser page on the app.
        title: The card's title.

    Returns:
        The public ID in the card's change buttons.
    """
    html = page.context.request.get(f"{origin_of(page)}/review").text()
    found = re.search(r'data-card-id="([^"]+)"', html[html.index(title) :])
    assert found is not None
    return found.group(1)


def closing_in_an_hour() -> str:
    """Write a closing time one hour from now, for a test that moves the app's clock past it.

    Returns:
        The time as UTC text, such as "2027-03-01T16:00:00Z".
    """
    return (datetime.now(UTC) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")


def script_votes(page: Page, outcomes: list[str]) -> list[str]:
    """Decide in advance what each vote request gets, in order, and let later ones through.

    Args:
        page: The browser page.
        outcomes: One entry per request: "pass", "abort" (the request never arrives), "lose" (the
            server saves it and the answer is lost), or a status such as "503" or "429:3" (status, then
            the Retry-After seconds).

    Returns:
        A list that gains one "<value> <card id>" entry for each vote request, as the browser sent it.
    """
    remaining = list(outcomes)
    seen: list[str] = []

    def handle(route: Route) -> None:
        seen.append(f"{vote_value(route)} {route.request.url.rsplit('/', 1)[1]}")
        outcome = remaining.pop(0) if remaining else "pass"
        if outcome == "pass":
            route.continue_()
        elif outcome == "abort":
            route.abort()
        elif outcome == "lose":
            route.fetch()
            route.abort()
        else:
            status, _separator, wait = outcome.partition(":")
            headers = {"Retry-After": wait} if wait else {}
            route.fulfill(status=int(status), headers=headers, content_type=JSON, body='{"error": "refused"}')

    page.route("**/api/votes/*", handle)
    return seen


def fill_picks(page: Page, count: int) -> list[str]:
    """Spend "Can't miss it" on the next cards with the Up key.

    Args:
        page: The browser page on the deck.
        count: How many to spend.

    Returns:
        The titles of the talks that were picked, in order.
    """
    picked = []
    for _pick in range(count):
        title = current_title(page)
        page.keyboard.press("ArrowUp")
        next_card_after(page, title)
        picked.append(title)
    return picked


def pick_titles(page: Page) -> list[str]:
    """Read the picks the swap dialog offers.

    Args:
        page: A browser page with the swap dialog open.

    Returns:
        The titles on its pick buttons.
    """
    return page.locator("#swap-picks button").all_inner_texts()


@pytest.fixture
def picks_app(live_app: Callable[..., LiveApp]) -> LiveApp:
    """Start the app with two "Can't miss it" votes per voter, so the dialog needs few votes to reach.

    Args:
        live_app: The app factory.

    Returns:
        The running app.
    """
    return live_app(talks=many_talks(6), numbers={"super_votes": 2})


def vote_then_review(page: Page, app: LiveApp, values: list[str]) -> list[str]:
    """Vote on the first cards, then open the review page.

    Args:
        page: The browser page.
        app: The running app.
        values: The keys to press, such as "ArrowUp".

    Returns:
        The titles voted on, in order.
    """
    begin_voting(page, app)
    titles = []
    for key in values:
        title = current_title(page)
        page.keyboard.press(key)
        next_card_after(page, title)
        titles.append(title)
    page.goto(f"{app.url}/review")
    return titles


def review_row(page: Page, title: str) -> Locator:
    """Find one voted card's row on the review page.

    Args:
        page: The review page.
        title: The card's title.

    Returns:
        The row's locator.
    """
    return page.locator("li", has=page.get_by_role("heading", name=title))


class TestSwapDialog:
    """A "Can't miss it" over the limit offers to swap with one of the picks, or to vote I'd go."""

    def test_a_sixth_pick_opens_a_dialog_with_the_five_picks(
        self, page: Page, live_app: Callable[..., LiveApp]
    ) -> None:
        app = live_app(talks=many_talks(7))
        begin_voting(page, app)
        picked = fill_picks(page, 5)
        title = current_title(page)

        page.get_by_role("button", name=CANT_MISS_IT).click()

        expect(page.get_by_role("dialog")).to_be_visible()
        assert sorted(pick_titles(page)) == sorted(picked)
        expect(page.locator("#swap-card")).to_have_text(title)

    def test_choosing_a_pick_turns_it_into_i_would_go_and_records_the_new_vote(
        self, page: Page, picks_app: LiveApp
    ) -> None:
        begin_voting(page, picks_app)
        first, second = fill_picks(page, 2)
        title = current_title(page)
        sent = script_votes(page, [])

        page.get_by_role("button", name=CANT_MISS_IT).click()
        page.locator("#swap-picks button", has_text=first).click()

        next_card_after(page, title)
        assert picks_app.recorded_votes() == {first: "yes", second: "super", title: "super"}
        assert [entry.split()[0] for entry in sent[-2:]] == ["yes", "super"]
        expect(page.get_by_role("dialog")).to_have_count(0)
        expect(page.get_by_role("button", name=CANT_MISS_IT)).to_contain_text("0 left")

    def test_vote_i_would_go_instead_records_a_yes_and_leaves_the_picks(self, page: Page, picks_app: LiveApp) -> None:
        begin_voting(page, picks_app)
        first, second = fill_picks(page, 2)
        title = current_title(page)

        page.get_by_role("button", name=CANT_MISS_IT).click()
        page.get_by_role("button", name="Vote I'd go instead").click()

        next_card_after(page, title)
        assert picks_app.recorded_votes() == {first: "super", second: "super", title: "yes"}

    @pytest.mark.parametrize("how", ["Close button", "Escape"])
    def test_closing_the_dialog_records_nothing_and_keeps_the_card(
        self, page: Page, picks_app: LiveApp, how: str
    ) -> None:
        begin_voting(page, picks_app)
        first, second = fill_picks(page, 2)
        title = current_title(page)
        opener = page.get_by_role("button", name=CANT_MISS_IT)
        opener.click()
        expect(page.get_by_role("dialog")).to_be_visible()

        if how == "Escape":
            page.keyboard.press("Escape")
        else:
            page.get_by_role("button", name="Close").click()

        expect(page.get_by_role("dialog")).to_have_count(0)
        expect(page.locator("#card-title")).to_have_text(title)
        assert picks_app.recorded_votes() == {first: "super", second: "super"}
        expect(opener).to_be_focused()

    def test_the_dialog_holds_focus_and_keys_do_not_vote(self, page: Page, picks_app: LiveApp) -> None:
        begin_voting(page, picks_app)
        first, second = fill_picks(page, 2)
        page.get_by_role("button", name=CANT_MISS_IT).click()
        expect(page.get_by_role("dialog")).to_be_visible()

        for _press in range(8):
            page.keyboard.press("Tab")
            assert page.evaluate("document.querySelector('dialog').contains(document.activeElement)")
        for _press in range(6):
            page.keyboard.press("Shift+Tab")
            assert page.evaluate("document.querySelector('dialog').contains(document.activeElement)")
        page.evaluate(COUNT_REQUESTS)
        page.keyboard.press("ArrowLeft")
        page.keyboard.press("s")

        assert page.evaluate("window.sent") == 0
        assert picks_app.recorded_votes() == {first: "super", second: "super"}

    def test_a_swipe_up_opens_the_dialog_and_closing_it_gives_focus_back_to_the_card(
        self, page: Page, picks_app: LiveApp
    ) -> None:
        begin_voting(page, picks_app)
        fill_picks(page, 2)

        page.keyboard.press("ArrowUp")
        expect(page.get_by_role("dialog")).to_be_visible()
        page.keyboard.press("Escape")

        expect(page.locator("#card")).to_be_focused()

    def test_the_second_request_is_retried_until_it_saves_and_the_dialog_says_where_things_stand(
        self, page: Page, picks_app: LiveApp
    ) -> None:
        begin_voting_on_clock(page, picks_app)
        first, second = fill_picks_on_clock(page, 2)
        title = current_title(page)
        page.get_by_role("button", name=CANT_MISS_IT).click()
        expect(page.get_by_role("dialog")).to_be_visible()
        # The swap check passes, the old pick moves, then the new vote fails twice before it saves.
        sent = script_votes(page, ["pass", "pass", "abort", "abort"])

        page.locator("#swap-picks button", has_text=first).click()

        expect(page.locator("#swap-status")).to_contain_text("Your old pick is now I'd go")
        expect(page.locator("#swap-status")).to_contain_text("is still saving")
        page.locator("#swap-status[data-retry-in='1000']").wait_for()
        assert [entry.split()[0] for entry in sent] == ["super", "yes", "super"]
        page.clock.run_for(1100)
        page.locator("#swap-status[data-retry-in='2000']").wait_for()
        page.clock.run_for(2100)

        next_card_after(page, title, ready=False)
        assert picks_app.recorded_votes() == {first: "yes", second: "super", title: "super"}

    def test_a_pick_that_changed_in_another_tab_is_never_overwritten(self, page: Page, picks_app: LiveApp) -> None:
        begin_voting(page, picks_app)
        first, second = fill_picks(page, 2)
        title = current_title(page)
        page.get_by_role("button", name=CANT_MISS_IT).click()
        expect(page.get_by_role("dialog")).to_be_visible()
        first_id = page.locator("#swap-picks button", has_text=first).get_attribute("data-pick-id")
        other_tab = page.context.new_page()
        other_tab.goto(f"{picks_app.url}/vote")
        wait_until_ready(other_tab)
        other_tab.evaluate(MOVE_TO_NO, first_id)

        page.locator("#swap-picks button", has_text=first).click()

        next_card_after(page, title)
        assert picks_app.recorded_votes() == {first: "no", second: "super", title: "super"}

    def test_picks_the_server_no_longer_lists_are_not_changed_and_the_voter_chooses_again(
        self, page: Page, picks_app: LiveApp
    ) -> None:
        begin_voting(page, picks_app)
        first, second = fill_picks(page, 2)
        page.get_by_role("button", name=CANT_MISS_IT).click()
        expect(page.get_by_role("dialog")).to_be_visible()
        second_id = page.locator("#swap-picks button", has_text=second).get_attribute("data-pick-id")
        calls = {"super": 0}

        def handle(route: Route) -> None:
            if vote_value(route) == "super":
                calls["super"] += 1
                if calls["super"] == 1:
                    route.fulfill(
                        status=409,
                        content_type=JSON,
                        body=json.dumps(
                            {
                                "error": "super_votes_spent",
                                "picks": [{"id": second_id, "title": second}],
                                "state": server_deck(page),
                            }
                        ),
                    )
                    return
            route.continue_()

        page.route("**/api/votes/*", handle)

        page.locator("#swap-picks button", has_text=first).click()

        expect(page.locator("#swap-note")).to_contain_text("changed")
        assert pick_titles(page) == [second]
        assert picks_app.recorded_votes() == {first: "super", second: "super"}


def fill_picks_on_clock(page: Page, count: int) -> list[str]:
    """Spend "Can't miss it" on the next cards while the page's clock is under the test's control.

    Args:
        page: The browser page on the deck.
        count: How many to spend.

    Returns:
        The titles of the talks that were picked, in order.
    """
    picked = []
    for _pick in range(count):
        title = current_title(page)
        page.keyboard.press("ArrowUp")
        next_card_after(page, title, ready=False)
        settle(page)
        picked.append(title)
    return picked


class TestStoppingPoint:
    """Every 20 talks, the voter can stop and come back, or keep going."""

    @pytest.fixture
    def stop_app(self, live_app: Callable[..., LiveApp]) -> LiveApp:
        """Start the app with a question, which comes first, and a stopping point after every two talks.

        Args:
            live_app: The app factory.

        Returns:
            The running app.
        """
        return live_app(talks=many_talks(6), numbers={"stop_every": 2}, questions_toml=QUESTION)

    def reach_the_stop(self, page: Page) -> None:
        """Answer the question, then vote on two talks.

        Args:
            page: The browser page on the deck.
        """
        for _card in range(2):
            title = current_title(page)
            page.keyboard.press("ArrowRight")
            next_card_after(page, title)
        page.keyboard.press("ArrowRight")
        expect(page.locator("#stop")).to_be_visible()

    def test_the_stop_thanks_the_voter_and_says_they_can_come_back(self, page: Page, stop_app: LiveApp) -> None:
        begin_voting(page, stop_app)

        self.reach_the_stop(page)

        expect(page.locator("#stop")).to_contain_text("come back on this device")
        expect(page.locator("#stop")).not_to_contain_text("Can't miss it")
        expect(page.locator("#stop-title")).to_be_focused()
        expect(page.locator("#card")).to_be_hidden()

    def test_the_question_does_not_count_toward_the_stop_and_keep_going_shows_the_next_talk(
        self, page: Page, stop_app: LiveApp
    ) -> None:
        begin_voting(page, stop_app)
        expect(page.locator("#card-title")).to_have_text("Is this your first PyTexas?")
        page.keyboard.press("ArrowRight")
        first_talk = next_card_after(page, "Is this your first PyTexas?")
        page.keyboard.press("ArrowRight")
        second_talk = next_card_after(page, first_talk)
        expect(page.locator("#stop")).to_be_hidden()
        expect(page.locator("#progress")).to_have_text("1 talk seen")

        page.keyboard.press("ArrowRight")
        expect(page.locator("#stop")).to_be_visible()
        page.get_by_role("button", name="Keep going").click()

        expect(page.get_by_text("Would you go to this talk?")).to_be_visible()
        assert current_title(page) not in {first_talk, second_talk, "Is this your first PyTexas?"}

    def test_i_am_done_shows_a_goodbye_and_coming_back_resumes_at_the_next_card(
        self, page: Page, stop_app: LiveApp
    ) -> None:
        begin_voting(page, stop_app)
        self.reach_the_stop(page)

        page.get_by_role("button", name="I'm done").click()

        goodbye = page.locator("#goodbye")
        expect(goodbye).to_be_visible()
        expect(goodbye).to_contain_text("come back on this device")
        expect(goodbye.get_by_role("link", name="Review your votes")).to_have_attribute("href", "/review")
        expect(page.locator("#stop")).to_be_hidden()
        page.evaluate(COUNT_REQUESTS)
        page.keyboard.press("ArrowRight")
        assert page.evaluate("window.sent") == 0
        assert len(stop_app.recorded_votes()) == 3

        page.reload()

        expect(page.locator("#goodbye")).to_be_hidden()
        expect(page.get_by_text("Would you go to this talk?")).to_be_visible()
        assert current_title(page) not in stop_app.recorded_votes()

    def test_an_unanswered_stop_comes_back_as_the_next_card_after_a_reload(self, page: Page, stop_app: LiveApp) -> None:
        begin_voting(page, stop_app)
        self.reach_the_stop(page)

        page.reload()

        expect(page.locator("#stop")).to_be_hidden()
        expect(page.locator("#card")).to_be_visible()


class TestBadConnections:
    """A vote that cannot be saved is retried by itself, and nothing else is sent meanwhile."""

    @pytest.fixture
    def app(self, live_app: Callable[..., LiveApp]) -> LiveApp:
        """Start the app on invented talks.

        Args:
            live_app: The app factory.

        Returns:
            The running app.
        """
        return live_app(talks=many_talks(6))

    def test_the_wait_between_tries_grows_and_exactly_one_vote_is_saved(self, page: Page, app: LiveApp) -> None:
        begin_voting_on_clock(page, app)
        title = current_title(page)
        script_votes(page, ["abort", "503"])

        page.keyboard.press("ArrowRight")

        alert = page.get_by_role("alert")
        expect(alert).to_contain_text("has not saved yet")
        expect(alert).to_contain_text("Trying again")
        page.locator("#notice[data-retry-in='1000']").wait_for()
        page.clock.run_for(900)
        assert page.evaluate("window.sent") == 1
        page.clock.run_for(200)
        page.wait_for_function("window.sent === 2")
        page.locator("#notice[data-retry-in='2000']").wait_for()
        page.clock.run_for(1900)
        assert page.evaluate("window.sent") == 2
        page.clock.run_for(200)

        next_card_after(page, title, ready=False)
        expect(page.get_by_role("alert")).to_have_count(0)
        assert app.recorded_votes() == {title: "yes"}
        assert app.vote_count() == 1

    def test_while_a_vote_is_unsaved_nothing_else_is_sent_and_undo_is_off(self, page: Page, app: LiveApp) -> None:
        begin_voting_on_clock(page, app)
        title = current_title(page)
        page.keyboard.press("ArrowRight")
        next_card_after(page, title, ready=False)
        settle(page)
        second = current_title(page)
        script_votes(page, ["abort", "abort", "abort"])
        before = page.evaluate("window.sent")

        page.keyboard.press("ArrowRight")
        page.locator("#notice[data-retry-in]").wait_for()
        for key in ("ArrowLeft", "ArrowUp", "s", "u"):
            page.keyboard.press(key)
        page.get_by_role("button", name="Not for me").click()
        expect(page.get_by_role("button", name="Undo")).to_be_disabled()

        assert page.evaluate("window.sent") == before + 1
        expect(page.locator("#card-title")).to_have_text(second)

    def test_a_lost_answer_is_resent_and_saved_once(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        title = current_title(page)
        script_votes(page, ["lose"])

        page.keyboard.press("ArrowRight")

        next_card_after(page, title)
        assert app.recorded_votes() == {title: "yes"}
        assert app.vote_count() == 1

    def test_a_429_shows_slow_down_and_waits_for_retry_after(self, page: Page, app: LiveApp) -> None:
        begin_voting_on_clock(page, app)
        title = current_title(page)
        script_votes(page, ["429:3"])

        page.keyboard.press("ArrowRight")

        expect(page.get_by_role("alert")).to_contain_text("Slow down a second")
        page.locator("#notice[data-retry-in='3000']").wait_for()
        page.clock.run_for(2900)
        assert page.evaluate("window.sent") == 1
        page.clock.run_for(200)

        next_card_after(page, title, ready=False)
        assert app.recorded_votes() == {title: "yes"}

    @pytest.mark.parametrize("status", ["403", "404", "422"])
    def test_a_refusal_is_not_retried(self, page: Page, app: LiveApp, status: str) -> None:
        begin_voting_on_clock(page, app)
        title = current_title(page)
        script_votes(page, [status])

        page.keyboard.press("ArrowRight")

        expect(page.get_by_role("alert")).to_contain_text("could not be saved")
        page.clock.run_for(120_000)
        assert page.evaluate("window.sent") == 1
        expect(page.locator("#card-title")).to_have_text(title)
        expect(page.locator("#card")).to_be_visible()
        assert app.recorded_votes() == {}

    def test_a_vote_with_no_voter_goes_back_to_the_start_page(self, page: Page, app: LiveApp) -> None:
        begin_voting_on_clock(page, app)
        script_votes(page, ["401"])

        with page.expect_request(lambda request: request.url == f"{app.url}/" and request.is_navigation_request()):
            page.keyboard.press("ArrowRight")

    def test_going_offline_and_coming_back_sends_the_vote_once(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        title = current_title(page)
        page.context.set_offline(True)

        page.keyboard.press("ArrowRight")
        expect(page.get_by_role("alert")).to_contain_text("has not saved yet")
        page.context.set_offline(False)

        next_card_after(page, title)
        assert app.recorded_votes() == {title: "yes"}
        assert app.vote_count() == 1

    def test_coming_back_from_the_back_and_forward_cache_reloads_the_page_and_votes_work(
        self, page: Page, app: LiveApp
    ) -> None:
        begin_voting(page, app)
        title = current_title(page)
        page.evaluate("window.marker = true; window.dispatchEvent(new Event('pagehide'))")

        page.evaluate("window.dispatchEvent(new PageTransitionEvent('pageshow', { persisted: false }))")
        assert page.evaluate("window.marker") is True
        with page.expect_navigation():
            page.evaluate("window.dispatchEvent(new PageTransitionEvent('pageshow', { persisted: true }))")
        wait_until_ready(page)
        assert page.evaluate("window.marker") is None
        page.keyboard.press("ArrowRight")

        next_card_after(page, title)
        assert app.recorded_votes() == {title: "yes"}

    def test_leaving_the_page_stops_the_retries(self, page: Page, app: LiveApp) -> None:
        begin_voting_on_clock(page, app)
        script_votes(page, ["abort"] * 10)

        page.keyboard.press("ArrowRight")
        page.locator("#notice[data-retry-in='1000']").wait_for()
        page.evaluate("window.dispatchEvent(new Event('pagehide'))")
        page.clock.run_for(120_000)

        assert page.evaluate("window.sent") == 1

    def test_reloading_during_a_retry_loses_only_the_unsaved_vote(self, page: Page, app: LiveApp) -> None:
        begin_voting(page, app)
        title = current_title(page)
        script_votes(page, ["abort"] * 10)

        page.keyboard.press("ArrowRight")
        expect(page.get_by_role("alert")).to_contain_text("has not saved yet")
        page.unroute("**/api/votes/*")
        page.reload()

        wait_until_ready(page)
        assert current_title(page) == title
        assert app.recorded_votes() == {}
        expect(page.get_by_role("alert")).to_have_count(0)

    def test_voting_that_closed_in_the_middle_shows_the_closed_page(
        self, page: Page, live_app: Callable[..., LiveApp]
    ) -> None:
        app = live_app(talks=many_talks(4), closes_at=closing_in_an_hour())
        begin_voting(page, app)
        app.clock.shift = timedelta(hours=2)

        page.keyboard.press("ArrowRight")

        expect(page.get_by_text("Voting has closed, thank you")).to_be_visible()


class TestReviewPage:
    """The review page changes votes through the same route, with the same care."""

    @pytest.fixture
    def app(self, live_app: Callable[..., LiveApp]) -> LiveApp:
        """Start the app with two "Can't miss it" votes per voter.

        Args:
            live_app: The app factory.

        Returns:
            The running app.
        """
        return live_app(talks=many_talks(6), numbers={"super_votes": 2})

    def test_a_vote_is_changed_and_shown_as_changed(self, page: Page, app: LiveApp) -> None:
        first, _second = vote_then_review(page, app, ["ArrowRight", "ArrowRight"])

        review_row(page, first).get_by_role("button", name="Not for me").click()

        expect(review_row(page, first).get_by_role("button", name="Not for me")).to_have_attribute(
            "aria-pressed", "true"
        )
        expect(review_row(page, first).get_by_role("button", name="I'd go")).to_have_attribute("aria-pressed", "false")
        assert app.recorded_votes()[first] == "no"

    def test_a_failed_change_is_retried_and_saved_once(self, page: Page, app: LiveApp) -> None:
        first, _second = vote_then_review(page, app, ["ArrowRight", "ArrowRight"])
        script_votes(page, ["abort"])

        review_row(page, first).get_by_role("button", name="Not for me").click()

        expect(page.get_by_role("alert")).to_contain_text("has not saved yet")
        expect(review_row(page, first).get_by_role("button", name="Not for me")).to_have_attribute(
            "aria-pressed", "true"
        )
        expect(page.get_by_role("alert")).to_have_count(0)
        assert app.recorded_votes()[first] == "no"
        assert app.vote_count() == 2

    def test_a_429_says_slow_down_and_waits(self, page: Page, app: LiveApp) -> None:
        first, _second = vote_then_review(page, app, ["ArrowRight", "ArrowRight"])
        install_clock(page)
        page.reload()
        pause_clock(page)
        page.evaluate(COUNT_REQUESTS)
        script_votes(page, ["429:3"])

        review_row(page, first).get_by_role("button", name="Not for me").click()

        expect(page.get_by_role("alert")).to_contain_text("Slow down a second")
        page.locator("#notice[data-retry-in='3000']").wait_for()
        page.clock.run_for(2900)
        assert page.evaluate("window.sent") == 1
        page.clock.run_for(200)
        expect(review_row(page, first).get_by_role("button", name="Not for me")).to_have_attribute(
            "aria-pressed", "true"
        )

    def test_the_page_says_how_many_picks_are_left_and_a_sixth_pick_opens_the_dialog(
        self, page: Page, app: LiveApp
    ) -> None:
        first, second, third = vote_then_review(page, app, ["ArrowUp", "ArrowUp", "ArrowRight"])
        expect(page.locator("#picks-left")).to_have_text("Can't miss it votes left: 0")

        review_row(page, third).get_by_role("button", name="Can't miss it").click()
        expect(page.get_by_role("dialog")).to_be_visible()
        page.locator("#swap-picks button", has_text=first).click()

        expect(review_row(page, third).get_by_role("button", name="Can't miss it")).to_have_attribute(
            "aria-pressed", "true"
        )
        expect(review_row(page, first).get_by_role("button", name="I'd go")).to_have_attribute("aria-pressed", "true")
        expect(page.locator("#picks-left")).to_have_text("Can't miss it votes left: 0")
        expect(page.get_by_role("dialog")).to_have_count(0)
        assert app.recorded_votes() == {first: "yes", second: "super", third: "super"}

    def test_i_would_go_instead_on_the_review_page_changes_only_that_vote(self, page: Page, app: LiveApp) -> None:
        first, second, third = vote_then_review(page, app, ["ArrowUp", "ArrowUp", "ArrowLeft"])

        review_row(page, third).get_by_role("button", name="Can't miss it").click()
        page.get_by_role("button", name="Vote I'd go instead").click()

        expect(review_row(page, third).get_by_role("button", name="I'd go")).to_have_attribute("aria-pressed", "true")
        assert app.recorded_votes() == {first: "super", second: "super", third: "yes"}

    def test_a_change_after_voting_closed_shows_the_closed_page(
        self, page: Page, live_app: Callable[..., LiveApp]
    ) -> None:
        app = live_app(talks=many_talks(4), closes_at=closing_in_an_hour())
        first, _second = vote_then_review(page, app, ["ArrowRight", "ArrowRight"])
        app.clock.shift = timedelta(hours=2)

        review_row(page, first).get_by_role("button", name="Not for me").click()

        expect(page.get_by_text("Voting has closed, thank you")).to_be_visible()


def answer_super_votes(page: Page, answers: list[str]) -> None:
    """Script the answers to the "Can't miss it" requests a swap sends, in order.

    The request that moves the old pick to I'd go always goes to the real server. Only requests
    for a "Can't miss it" are scripted, and any left after the list is used up go through.

    Args:
        page: The browser page, with the swap dialog open.
        answers: One entry per "Can't miss it" request: "real", a status such as "404", "closed",
            or "not_current".
    """
    remaining = list(answers)

    def handle(route: Route) -> None:
        if vote_value(route) != "super" or not remaining or (answer := remaining.pop(0)) == "real":
            route.continue_()
        elif answer == "closed":
            route.fulfill(status=403, content_type=JSON, body='{"error": "voting_closed"}')
        elif answer == "not_current":
            state = page.context.request.get(page.url.rsplit("/", 1)[0] + "/api/deck").json()
            route.fulfill(status=409, content_type=JSON, body=json.dumps({"error": "card_not_current", "state": state}))
        else:
            route.fulfill(status=int(answer), content_type=JSON, body='{"error": "refused"}')

    page.route("**/api/votes/*", handle)


class TestAfterThePickMoved:
    """Once an old pick has become I'd go, every way out tells the voter, and both pages show what changed."""

    @pytest.fixture(params=["deck", "review"])
    def where(self, request: pytest.FixtureRequest) -> str:
        """Run each test on the deck and on the review page.

        Args:
            request: Holds this run's page.

        Returns:
            "deck" or "review".
        """
        return str(request.param)

    @pytest.fixture
    def swap(self, page: Page, live_app: Callable[..., LiveApp], where: str) -> tuple[LiveApp, str, str, str]:
        """Open the swap dialog for a third card with two picks spent, on the deck or the review page.

        Args:
            page: The browser page.
            live_app: The app factory.
            where: "deck" or "review".

        Returns:
            The app, the two picked titles, and the title of the card being voted on.
        """
        app, voted, third = self.open_dialog(page, live_app, where, ["ArrowUp", "ArrowUp"])
        first, second = voted
        return app, first, second, third

    def open_dialog(
        self, page: Page, live_app: Callable[..., LiveApp], where: str, keys: list[str]
    ) -> tuple[LiveApp, list[str], str]:
        """Vote with the given keys, then open the swap dialog for the next card.

        Args:
            page: The browser page.
            live_app: The app factory.
            where: "deck" or "review".
            keys: The keys that vote on the first cards. Two voters' worth of Can't miss it fill the limit of two.

        Returns:
            The app, the titles voted on, and the title of the card the dialog is for.
        """
        app = live_app(talks=many_talks(6), numbers={"super_votes": 2})
        if where == "deck":
            begin_voting(page, app)
            voted = []
            for key in keys:
                title = current_title(page)
                page.keyboard.press(key)
                next_card_after(page, title)
                voted.append(title)
            card = current_title(page)
            page.get_by_role("button", name=CANT_MISS_IT).click()
        else:
            titles = vote_then_review(page, app, [*keys, "ArrowLeft"])
            voted, card = titles[:-1], titles[-1]
            review_row(page, card).get_by_role("button", name="Can't miss it").click()
        expect(page.get_by_role("dialog")).to_be_visible()
        return app, voted, card

    def expect_picks_left(self, page: Page, where: str, count: int) -> None:
        """Check the page's own count of "Can't miss it" votes left.

        Args:
            page: The browser page.
            where: "deck" or "review".
            count: The count that should show.
        """
        if where == "deck":
            expect(page.get_by_role("button", name=CANT_MISS_IT)).to_contain_text(f"{count} left")
        else:
            expect(page.locator("#picks-left")).to_have_text(f"Can't miss it votes left: {count}")

    def expect_review_rows(self, page: Page, where: str, rows: dict[str, str]) -> None:
        """On the review page, check which choice each row shows as pressed.

        Args:
            page: The browser page.
            where: "deck" or "review". The deck has no rows, so nothing is checked there.
            rows: The pressed choice's label, by card title.
        """
        if where == "review":
            for title, label in rows.items():
                expect(review_row(page, title).get_by_role("button", name=label, exact=True)).to_have_attribute(
                    "aria-pressed", "true"
                )

    @pytest.mark.parametrize("answer", ["404", "422", "403", "not_current"])
    def test_a_refused_new_vote_still_says_the_old_pick_changed(
        self, page: Page, swap: tuple[LiveApp, str, str, str], where: str, answer: str
    ) -> None:
        app, first, second, third = swap
        answer_super_votes(page, ["real", answer])

        page.locator("#swap-picks button", has_text=first).click()

        alert = page.get_by_role("alert")
        expect(alert).to_contain_text('Your old pick is now "I\'d go"')
        expect(alert).to_contain_text("not saved")
        assert app.recorded_votes()[first] == "yes"
        assert app.recorded_votes()[second] == "super"
        self.expect_picks_left(page, where, 1)
        self.expect_review_rows(page, where, {first: "I'd go", second: "Can't miss it", third: "Not for me"})
        expect(page.get_by_role("dialog")).to_have_count(0)

    def test_voting_that_closes_after_the_pick_moved_shows_the_server_state_and_says_nothing_false(
        self, page: Page, swap: tuple[LiveApp, str, str, str], where: str
    ) -> None:
        app, first, second, third = swap
        answer_super_votes(page, ["real", "closed"])

        with page.expect_navigation():
            page.locator("#swap-picks button", has_text=first).click()

        expect(page.get_by_role("alert")).to_have_count(0)
        assert app.recorded_votes()[first] == "yes"
        self.expect_picks_left(page, where, 1)
        self.expect_review_rows(page, where, {first: "I'd go", second: "Can't miss it"})

    def expect_count_matches_server(self, page: Page, where: str) -> None:
        """Check that the page's count of "Can't miss it" votes left is what the server says.

        Args:
            page: The browser page.
            where: "deck" or "review".
        """
        self.expect_picks_left(page, where, server_deck(page)["super_votes_left"])

    def test_closing_the_dialog_without_choosing_shows_the_servers_count(
        self, page: Page, live_app: Callable[..., LiveApp], where: str
    ) -> None:
        self.open_dialog(page, live_app, where, ["ArrowUp", "ArrowUp"])

        page.get_by_role("button", name="Close").click()

        expect(page.get_by_role("dialog")).to_have_count(0)
        self.expect_count_matches_server(page, where)

    def test_picks_changed_by_another_client_before_the_first_check_leave_the_servers_count_on_the_page(
        self, page: Page, live_app: Callable[..., LiveApp], where: str
    ) -> None:
        app, voted, _third = self.open_dialog(page, live_app, where, ["ArrowRight", "ArrowUp", "ArrowUp"])
        yes_title, first, second = voted
        first_id = page.locator("#swap-picks button", has_text=first).get_attribute("data-pick-id") or ""
        other_client_votes(page, first_id, "no")
        other_client_votes(page, review_card_id(page, yes_title), "super")

        page.locator("#swap-picks button", has_text=first).click()
        expect(page.locator("#swap-note")).to_contain_text("changed")
        page.get_by_role("button", name="Close").click()

        expect(page.get_by_role("dialog")).to_have_count(0)
        self.expect_count_matches_server(page, where)
        assert app.recorded_votes()[first] == "no"
        assert app.recorded_votes()[yes_title] == "super"
        assert app.recorded_votes()[second] == "super"

    @pytest.mark.parametrize("taken_by", ["another talk", "the same pick"])
    def test_a_slot_taken_by_another_client_ends_the_swap_and_a_second_try_works(
        self, page: Page, live_app: Callable[..., LiveApp], where: str, taken_by: str
    ) -> None:
        app, voted, third = self.open_dialog(page, live_app, where, ["ArrowRight", "ArrowUp", "ArrowUp"])
        other, first, second = voted
        first_id = page.locator("#swap-picks button", has_text=first).get_attribute("data-pick-id") or ""
        taker_id = review_card_id(page, other) if taken_by == "another talk" else first_id
        supers = {"sent": 0}

        def take_the_slot_before_the_new_vote(route: Route) -> None:
            if vote_value(route) == "super":
                supers["sent"] += 1
                if supers["sent"] == 2:
                    other_client_votes(page, taker_id, "super")
            route.continue_()

        page.route("**/api/votes/*", take_the_slot_before_the_new_vote)
        opener = (
            page.get_by_role("button", name=CANT_MISS_IT)
            if where == "deck"
            else review_row(page, third).get_by_role("button", name="Can't miss it")
        )

        page.locator("#swap-picks button", has_text=first).click()

        expect(page.get_by_role("dialog")).to_have_count(0)
        alert = page.get_by_role("alert")
        votes = app.recorded_votes()
        if taken_by == "another talk":
            expect(alert).to_contain_text('Your old pick is now "I\'d go", but another tab used the free vote')
            assert votes[first] == "yes"
            self.expect_review_rows(page, where, {first: "I'd go"})
            expected_picks = [other, second]
        else:
            expect(alert).to_contain_text("Another tab used the free vote")
            expect(alert).not_to_contain_text("Your old pick")
            assert votes[first] == "super"
            self.expect_review_rows(page, where, {first: "Can't miss it"})
            expected_picks = [first, second]
        assert votes.get(third) == ("no" if where == "review" else None)
        self.expect_count_matches_server(page, where)
        expect(opener).to_be_focused()

        opener.click()
        expect(page.get_by_role("dialog")).to_be_visible()
        assert sorted(pick_titles(page)) == sorted(expected_picks)
        page.locator("#swap-picks button", has_text=second).click()

        expect(page.get_by_role("dialog")).to_have_count(0)
        expect(page.get_by_role("alert")).to_have_count(0)
        votes = app.recorded_votes()
        assert votes[second] == "yes"
        assert votes[third] == "super"
        self.expect_count_matches_server(page, where)
