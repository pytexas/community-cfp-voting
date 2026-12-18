"""Tests for the look every page shares: the PyTexas logo, the device's color setting, and no cookie banner."""

from pathlib import Path
from typing import TYPE_CHECKING

from tests.dashboard.web import basic_auth
from tests.voting.web import DASHBOARD_PASSWORD, SAME_ORIGIN, parse_page

if TYPE_CHECKING:
    from collections.abc import Callable

    from starlette.testclient import TestClient

STYLES = Path(__file__).resolve().parents[1] / "src" / "cfp_voting" / "static" / "app.css"
LOGO = "/static/pytexas2027_logo.svg"


class TestLogo:
    """The logo is copied into the repo and shown on the pages."""

    def test_the_logo_is_served_from_this_app(self, make_client: Callable[..., TestClient]) -> None:
        response = make_client().get(LOGO)

        assert response.status_code == 200
        assert response.headers["content-type"].startswith("image/svg")

    def test_the_start_page_and_the_deck_show_it(self, make_client: Callable[..., TestClient]) -> None:
        client = make_client()
        start = client.get("/")
        client.post("/start", headers=SAME_ORIGIN)
        deck = client.get("/vote")

        for page in (start, deck):
            images = [attributes.get("src") for tag, attributes in parse_page(page.text).tags if tag == "img"]
            assert LOGO in images

    def test_the_dashboard_shows_it(self, make_client: Callable[..., TestClient]) -> None:
        page = make_client().get("/dashboard", headers=basic_auth(DASHBOARD_PASSWORD))

        images = [attributes.get("src") for tag, attributes in parse_page(page.text).tags if tag == "img"]
        assert LOGO in images


class TestColorScheme:
    """The styles follow the device's light or dark setting."""

    def test_the_styles_change_colors_under_the_devices_dark_setting(self) -> None:
        assert "@media (prefers-color-scheme: dark)" in STYLES.read_text()


class TestNoCookieBanner:
    """The only cookie is the one voting needs, so a visitor is never asked about cookies."""

    def test_the_start_page_has_one_button_and_does_not_mention_cookies(
        self, make_client: Callable[..., TestClient]
    ) -> None:
        parts = parse_page(make_client().get("/").text)

        assert [text for _attributes, text in parts.buttons] == ["Start"]
        assert not any("cookie" in text.lower() for text in parts.text)
