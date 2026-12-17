"""Constants and helpers shared by the tests that drive the web app."""

from email.utils import parsedate_to_datetime
from http.cookies import SimpleCookie
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import datetime

    from httpx2 import Response

KEY = "k" * 32
SAME_ORIGIN = {"Origin": "https://testserver"}
OTHER_ORIGIN = {"Origin": "https://other.example.org"}
CLIENT_ADDRESS = ("203.0.113.5", 50000)
COOKIE_NAME = "cfp_voter"
TALK_CODES = [f"ZQ-{number:03d}" for number in range(1, 9)]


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
