"""Constants and helpers shared by the tests that drive the web app."""

import json
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from http.cookies import SimpleCookie
from typing import TYPE_CHECKING

from fastapi import FastAPI
from sqlalchemy import func, select

from cfp_voting.voting.models import Voter

if TYPE_CHECKING:
    from datetime import datetime
    from pathlib import Path

    from httpx2 import Response
    from sqlalchemy.orm import Session, sessionmaker
    from starlette.testclient import TestClient

KEY = "k" * 32
DASHBOARD_PASSWORD = "not-a-real-password"
SAME_ORIGIN = {"Origin": "https://testserver"}
OTHER_ORIGIN = {"Origin": "https://other.example.org"}
CLIENT_ADDRESS = ("203.0.113.5", 50000)
COOKIE_NAME = "cfp_voter"
TALK_CODES = [f"ZQ-{number:03d}" for number in range(1, 9)]
KEEP_UNDER_LIMITS = {"votes_per_minute": 1_000_000, "requests_per_minute": 1_000_000, "starts_per_hour": 1_000_000}


class PageParts(HTMLParser):
    """Collect what a test needs to know about a page: its text, its links, and its controls.

    Attributes:
        text: Every piece of visible text, with character references decoded.
        tags: Each opening tag as its name and its attributes, in page order.
        buttons: Each button as its attributes and its text, in page order.
        inline_scripts: How many script tags have no src.
    """

    def __init__(self) -> None:
        """Start with nothing collected."""
        super().__init__()
        self.text: list[str] = []
        self.tags: list[tuple[str, dict[str, str | None]]] = []
        self.buttons: list[tuple[dict[str, str | None], str]] = []
        self.inline_scripts = 0
        self._open_button: tuple[dict[str, str | None], list[str]] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Record an opening tag.

        Args:
            tag: The tag name.
            attrs: The tag's attributes.
        """
        attributes = dict(attrs)
        self.tags.append((tag, attributes))
        if tag == "script" and "src" not in attributes:
            self.inline_scripts += 1
        if tag == "button":
            self._open_button = (attributes, [])

    def handle_endtag(self, tag: str) -> None:
        """Close the open button, if this ends one.

        Args:
            tag: The tag name.
        """
        if tag == "button" and self._open_button is not None:
            attributes, pieces = self._open_button
            self.buttons.append((attributes, " ".join(pieces)))
            self._open_button = None

    def handle_data(self, data: str) -> None:
        """Record a piece of text.

        Args:
            data: The text, already decoded.
        """
        if data.strip():
            self.text.append(data.strip())
            if self._open_button is not None:
                self._open_button[1].append(data.strip())


def parse_page(html: str) -> PageParts:
    """Parse a page for the checks tests make.

    Args:
        html: The page source.

    Returns:
        The parts collected from it.
    """
    parts = PageParts()
    parts.feed(html)
    return parts


def voter_count(session_factory: sessionmaker[Session]) -> int:
    """Count the voters in the database.

    Args:
        session_factory: The factory for the test database.

    Returns:
        The number of voter rows.
    """
    with session_factory() as session:
        return session.scalar(select(func.count()).select_from(Voter)) or 0


def cookie_expiry(response: Response) -> datetime:
    """Read the expiry of the voter cookie a response sets.

    Args:
        response: A response that carries a Set-Cookie header for the voter cookie.

    Returns:
        The cookie's Expires time, with a UTC offset.

    Raises:
        KeyError: When the response does not set the voter cookie.
    """
    cookie: SimpleCookie = SimpleCookie()
    cookie.load(response.headers["set-cookie"])
    return parsedate_to_datetime(cookie[COOKIE_NAME]["expires"])


def cast_current(client: TestClient, value: str) -> tuple[str, str]:
    """Vote on the voter's current card, as the interface would.

    Args:
        client: A client that holds a voter cookie.
        value: The vote value: yes, no, super, or skip.

    Returns:
        The public ID and the title of the card that was voted on.
    """
    card = client.get("/api/deck").json()["card"]
    client.put(f"/api/votes/{card['id']}", json={"value": value}, headers=SAME_ORIGIN).raise_for_status()
    return card["id"], card["title"]


def is_organizer_path(path: str) -> bool:
    """Tell whether a route belongs to the organizer dashboard.

    Args:
        path: A route path from the OpenAPI schema.

    Returns:
        True for /dashboard and everything under it.
    """
    return path == "/dashboard" or path.startswith("/dashboard/")


def app_paths(client: TestClient) -> dict[str, set[str]]:
    """List every route the app has, with the methods each answers.

    Args:
        client: A client on the real app.

    Returns:
        Each path from the OpenAPI schema with its upper-case methods.

    Raises:
        TypeError: When the client's app is not the FastAPI app.
    """
    app = client.app
    if not isinstance(app, FastAPI):
        raise TypeError("the client does not run the FastAPI app")
    return {path: {method.upper() for method in operations} for path, operations in app.openapi()["paths"].items()}


def public_paths(client: TestClient) -> list[str]:
    """List the app's own pages and read-only API paths, so a route added later is covered.

    The list comes from the app's OpenAPI schema, which FastAPI builds from its routes (the
    route objects themselves are private to FastAPI). Only GET routes with no path parameter
    are listed, because a test can ask for those without knowing what to put in a parameter.
    The health check is left out: it is not a page. So are the /dashboard routes, which are
    for organizers and are checked by their own test in test_no_leaks.py.

    Args:
        client: A client on the real app.

    Returns:
        The paths, in the order the app registered them.

    Raises:
        TypeError: When the client's app is not the FastAPI app.
    """
    app = client.app
    if not isinstance(app, FastAPI):
        raise TypeError("the client does not run the FastAPI app")
    return [
        path
        for path, operations in app.openapi()["paths"].items()
        if "get" in operations and "{" not in path and path != "/health" and not is_organizer_path(path)
    ]


def write_data_files(
    directory: Path,
    opens_at: str,
    closes_at: str,
    talks: list[dict[str, object]] | None,
    questions_toml: str,
    numbers: dict[str, int] | None,
) -> tuple[Path, Path]:
    """Write talks.json and config.toml for an app under test.

    Args:
        directory: Where to write the two files.
        opens_at: The opening time as text, or an empty string for blank.
        closes_at: The closing time as text, or an empty string for blank.
        talks: The talk entries, or None for eight invented talks coded ZQ-001 and up.
        questions_toml: Extra TOML, normally [[questions]] tables, added to the config.
        numbers: Config keys with whole-number values. The three rate limits default to
            KEEP_UNDER_LIMITS, so tests that make many requests from one address are never refused.

    Returns:
        The path of talks.json and the path of config.toml.
    """
    entries = talks or [
        {"code": code, "title": f"Invented Talk {number}", "description": f"About topic {number}."}
        for number, code in enumerate(TALK_CODES, start=1)
    ]
    talks_path = directory / "talks.json"
    talks_path.write_text(json.dumps(entries), encoding="utf-8")
    config_path = directory / "config.toml"
    number_lines = "".join(f"{key} = {value}\n" for key, value in {**KEEP_UNDER_LIMITS, **(numbers or {})}.items())
    config_path.write_text(
        f'opens_at = "{opens_at}"\ncloses_at = "{closes_at}"\n{number_lines}{questions_toml}', encoding="utf-8"
    )
    return talks_path, config_path
