"""Browser tests for the dashboard's switch that counts flagged voters or leaves them out."""

import re
from typing import TYPE_CHECKING, Literal

import pytest
from playwright.sync_api import expect

from tests.browser.pages import many_talks
from tests.dashboard.web import basic_auth

if TYPE_CHECKING:
    from collections.abc import Callable

    from playwright.sync_api import Locator, Page

    from tests.browser.conftest import LiveApp

# Where the thumb's middle sits along the track, from 0 at the left end to 1 at the right end.
THUMB_PLACE = """
(track) => {
  const trackBox = track.getBoundingClientRect();
  const thumbBox = track.firstElementChild.getBoundingClientRect();
  return (thumbBox.left + thumbBox.width / 2 - trackBox.left) / trackBox.width;
}
"""


@pytest.fixture
def dashboard(page: Page, live_app: Callable[..., LiveApp]) -> Page:
    """Open the dashboard, sorted by title from Z to A, as an organizer who has given the password.

    Args:
        page: The browser page.
        live_app: The app factory.

    Returns:
        The page, on the dashboard.
    """
    app = live_app(talks=many_talks(4))
    page.context.set_extra_http_headers(basic_auth("not-a-real-password"))
    page.goto(f"{app.url}/dashboard?sort=title&direction=desc")
    return page


def flagged_switch(page: Page) -> Locator:
    """Find the switch by its role and name, as a screen reader does.

    Args:
        page: The browser page on the dashboard.

    Returns:
        The switch.
    """
    return page.get_by_role("switch", name="Include flagged voters")


class TestFlaggedSwitch:
    """The switch works by mouse, touch, and keyboard, and shows its state without color."""

    def test_it_starts_off_with_the_thumb_on_the_left_and_the_state_in_words(self, dashboard: Page) -> None:
        switch = flagged_switch(dashboard)

        expect(switch).to_have_attribute("aria-checked", "false")
        expect(dashboard.get_by_text("Flagged voters are left out.")).to_be_visible()
        assert switch.locator(".switch-track").evaluate(THUMB_PLACE) < 0.4

    def test_a_tap_turns_it_on_moves_the_thumb_right_and_keeps_the_sort(self, dashboard: Page) -> None:
        flagged_switch(dashboard).tap()

        switch = flagged_switch(dashboard)
        expect(switch).to_have_attribute("aria-checked", "true")
        expect(dashboard.get_by_text("Flagged voters are included.")).to_be_visible()
        expect(dashboard).to_have_url(re.compile(r"/dashboard\?sort=title&direction=desc&include_flagged=true$"))
        assert switch.locator(".switch-track").evaluate(THUMB_PLACE) > 0.6

    @pytest.mark.parametrize("key", ["Enter", "Space"])
    def test_enter_and_space_turn_it_on_and_then_off_again(
        self, dashboard: Page, key: Literal["Enter", "Space"]
    ) -> None:
        flagged_switch(dashboard).focus()
        dashboard.keyboard.press(key)
        expect(flagged_switch(dashboard)).to_have_attribute("aria-checked", "true")

        flagged_switch(dashboard).focus()
        dashboard.keyboard.press(key)

        expect(flagged_switch(dashboard)).to_have_attribute("aria-checked", "false")
        expect(dashboard).to_have_url(re.compile(r"/dashboard\?sort=title&direction=desc&include_flagged=false$"))

    def test_it_is_at_least_44_pixels_square_and_fits_a_narrow_phone(self, dashboard: Page) -> None:
        dashboard.set_viewport_size({"width": 320, "height": 568})

        box = flagged_switch(dashboard).bounding_box()

        assert box is not None
        assert box["width"] >= 44
        assert box["height"] >= 44
        assert box["x"] >= 0
        assert box["x"] + box["width"] <= 320

    def test_keyboard_focus_draws_a_ring_around_it(self, dashboard: Page) -> None:
        switch = flagged_switch(dashboard)
        for _press in range(10):
            dashboard.keyboard.press("Tab")
            if switch.evaluate("element => element === document.activeElement"):
                break

        expect(switch).to_be_focused()
        expect(switch).to_have_css("outline-style", "solid")
        expect(switch).to_have_css("outline-width", "3px")
