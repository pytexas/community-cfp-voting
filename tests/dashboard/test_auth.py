"""Tests for the dashboard password and the failure limit."""

import base64
import logging
from datetime import timedelta
from typing import TYPE_CHECKING

import pytest

from tests.dashboard.web import basic_auth
from tests.voting.web import CLIENT_ADDRESS, DASHBOARD_PASSWORD, voter_count

if TYPE_CHECKING:
    from collections.abc import Callable

    from sqlalchemy.orm import Session, sessionmaker
    from starlette.testclient import TestClient

    from tests.conftest import Clock

WRONG = basic_auth("not-the-password")


def encode(raw: bytes) -> str:
    """Encode bytes the way a Basic header does.

    Args:
        raw: The bytes to encode.

    Returns:
        The base64 text.
    """
    return base64.b64encode(raw).decode("ascii")


class TestPassword:
    """Only the shared password opens the dashboard."""

    def test_no_password_is_a_401_with_a_basic_challenge(self, make_client: Callable[..., TestClient]) -> None:
        response = make_client().get("/dashboard")

        assert response.status_code == 401
        assert response.headers["www-authenticate"].startswith("Basic ")

    def test_a_wrong_password_is_a_401_with_a_basic_challenge(self, make_client: Callable[..., TestClient]) -> None:
        response = make_client().get("/dashboard", headers=WRONG)

        assert response.status_code == 401
        assert response.headers["www-authenticate"].startswith("Basic ")

    @pytest.mark.parametrize("username", ["organizer", "", "someone-else"])
    def test_the_right_password_works_with_any_username(
        self, make_client: Callable[..., TestClient], username: str
    ) -> None:
        response = make_client().get("/dashboard", headers=basic_auth(DASHBOARD_PASSWORD, username))

        assert response.status_code == 200

    def test_a_password_with_non_ascii_characters_works_and_a_wrong_one_is_a_401(
        self, make_client: Callable[..., TestClient]
    ) -> None:
        client = make_client(dashboard_password="pässwörd-日本")

        assert client.get("/dashboard", headers=basic_auth("pässwörd-日本")).status_code == 200
        assert client.get("/dashboard", headers=basic_auth("passwörd-日本")).status_code == 401

    @pytest.mark.parametrize(
        "header",
        [
            "",
            "Basic",
            "Basic !!!not base64!!!",
            f"Basic {encode(b'no-colon-here')}",
            f"Basic {encode(b'organizer:\xff\xfe')}",
            f"Bearer {encode(f'organizer:{DASHBOARD_PASSWORD}'.encode())}",
            f"Digest {encode(f'organizer:{DASHBOARD_PASSWORD}'.encode())}",
            "Basic a b c",
            b"Basic \xc3\xa9",
            b"Basic \xff\xfe",
            b"basic \x80",
        ],
    )
    def test_a_missing_malformed_or_other_scheme_header_is_a_401_never_a_500(
        self, make_client: Callable[..., TestClient], header: str | bytes
    ) -> None:
        client = make_client(raise_server_exceptions=False)

        raw = header if isinstance(header, bytes) else header.encode()

        response = client.get("/dashboard", headers=[(b"Authorization", raw)])

        assert response.status_code == 401

    def test_the_scheme_name_is_not_case_sensitive(self, make_client: Callable[..., TestClient]) -> None:
        header = {"Authorization": f"basic {encode(f'organizer:{DASHBOARD_PASSWORD}'.encode())}"}

        assert make_client().get("/dashboard", headers=header).status_code == 200

    def test_a_password_that_holds_a_colon_works(self, make_client: Callable[..., TestClient]) -> None:
        client = make_client(dashboard_password="one:two:three")

        assert client.get("/dashboard", headers=basic_auth("one:two:three")).status_code == 200

    def test_every_answer_says_not_to_cache_it(self, make_client: Callable[..., TestClient]) -> None:
        client = make_client(numbers={"dashboard_failures_per_minute": 1})
        right = client.get("/dashboard", headers=basic_auth(DASHBOARD_PASSWORD))
        missing = client.get("/dashboard")
        wrong = client.get("/dashboard", headers=WRONG)
        refused = client.get("/dashboard", headers=WRONG)

        assert [response.status_code for response in (right, missing, wrong, refused)] == [200, 401, 401, 429]
        for response in (right, missing, wrong, refused):
            assert response.headers["cache-control"] == "no-store"

    def test_a_422_a_404_and_a_403_say_not_to_cache_them_too(self, make_client: Callable[..., TestClient]) -> None:
        client = make_client()
        login = basic_auth(DASHBOARD_PASSWORD)
        same_origin = {"Origin": "https://testserver"}

        bad_query = client.get("/dashboard?sort=x", headers=login)
        no_such_group = client.post("/dashboard/groups/9/delete", headers={**login, **same_origin})
        no_origin = client.post("/dashboard/groups", headers=login)
        no_such_page = client.get("/dashboard/nope", headers=login)

        assert [r.status_code for r in (bad_query, no_such_group, no_origin, no_such_page)] == [422, 404, 403, 404]
        for response in (bad_query, no_such_group, no_origin, no_such_page):
            assert response.headers["cache-control"] == "no-store"

    def test_pages_outside_the_dashboard_are_left_alone(self, make_client: Callable[..., TestClient]) -> None:
        response = make_client().get("/health")

        assert "cache-control" not in response.headers


class TestFailureLimit:
    """An address gets 10 wrong passwords a minute, and then nothing, even the right one."""

    def test_the_eleventh_wrong_password_in_a_minute_is_a_429_with_retry_after(
        self, make_client: Callable[..., TestClient]
    ) -> None:
        client = make_client()

        statuses = [client.get("/dashboard", headers=WRONG).status_code for _attempt in range(11)]

        assert statuses == [401] * 10 + [429]
        assert int(client.get("/dashboard", headers=WRONG).headers["retry-after"]) >= 1

    def test_the_limit_comes_from_the_config(self, make_client: Callable[..., TestClient]) -> None:
        client = make_client(numbers={"dashboard_failures_per_minute": 2})

        statuses = [client.get("/dashboard", headers=WRONG).status_code for _attempt in range(3)]

        assert statuses == [401, 401, 429]

    def test_a_correct_password_in_between_does_not_count_as_a_failure(
        self, make_client: Callable[..., TestClient]
    ) -> None:
        client = make_client(numbers={"dashboard_failures_per_minute": 3})
        right = basic_auth(DASHBOARD_PASSWORD)

        statuses = [client.get("/dashboard", headers=header).status_code for header in (WRONG, right, WRONG, right)]
        # If the right ones had counted, the third wrong one would already be refused.
        statuses += [
            client.get("/dashboard", headers=WRONG).status_code,
            client.get("/dashboard", headers=WRONG).status_code,
        ]

        assert statuses == [401, 200, 401, 200, 401, 429]

    def test_once_over_the_limit_the_right_password_is_refused_too(
        self, make_client: Callable[..., TestClient]
    ) -> None:
        """Otherwise the limit would tell a guesser which try was right."""
        client = make_client(numbers={"dashboard_failures_per_minute": 2})
        for _attempt in range(3):
            client.get("/dashboard", headers=WRONG)

        response = client.get("/dashboard", headers=basic_auth(DASHBOARD_PASSWORD))

        assert response.status_code == 429
        assert int(response.headers["retry-after"]) >= 1

    def test_requests_with_no_password_are_not_failures(self, make_client: Callable[..., TestClient]) -> None:
        client = make_client(numbers={"dashboard_failures_per_minute": 2})
        for _attempt in range(5):
            assert client.get("/dashboard").status_code == 401

        assert client.get("/dashboard", headers=basic_auth(DASHBOARD_PASSWORD)).status_code == 200

    def test_the_password_works_again_when_the_minute_is_over(
        self, make_client: Callable[..., TestClient], clock: Clock
    ) -> None:
        client = make_client(numbers={"dashboard_failures_per_minute": 2})
        for _attempt in range(3):
            client.get("/dashboard", headers=WRONG)
        clock.advance(timedelta(seconds=61))

        assert client.get("/dashboard", headers=basic_auth(DASHBOARD_PASSWORD)).status_code == 200

    def test_each_address_has_its_own_count(self, make_client: Callable[..., TestClient]) -> None:
        client = make_client(numbers={"dashboard_failures_per_minute": 1}, trusted_proxies=[CLIENT_ADDRESS[0]])
        first = {"X-Forwarded-For": "198.51.100.1"}
        second = {"X-Forwarded-For": "198.51.100.2"}

        client.get("/dashboard", headers={**WRONG, **first})

        assert client.get("/dashboard", headers={**WRONG, **first}).status_code == 429
        assert client.get("/dashboard", headers={**basic_auth(DASHBOARD_PASSWORD), **second}).status_code == 200


class TestNothingLeaks:
    """The password and the header stay out of the logs, and the dashboard makes no voter."""

    def test_the_log_never_holds_the_password_or_the_header(
        self, make_client: Callable[..., TestClient], caplog: pytest.LogCaptureFixture
    ) -> None:
        guess = basic_auth("a-distinctive-wrong-password")
        client = make_client(numbers={"dashboard_failures_per_minute": 1})
        with caplog.at_level(logging.DEBUG):
            client.get("/dashboard", headers=guess)
            client.get("/dashboard", headers=guess)
            client.get("/dashboard", headers=basic_auth(DASHBOARD_PASSWORD))

        assert "a-distinctive-wrong-password" not in caplog.text
        assert guess["Authorization"] not in caplog.text
        assert DASHBOARD_PASSWORD not in caplog.text
        assert "Basic" not in caplog.text

    def test_opening_the_dashboard_sets_no_cookie_and_makes_no_voter(
        self, make_client: Callable[..., TestClient], session_factory: sessionmaker[Session]
    ) -> None:
        client = make_client()

        response = client.get("/dashboard", headers=basic_auth(DASHBOARD_PASSWORD))

        assert response.status_code == 200
        assert "set-cookie" not in response.headers
        assert voter_count(session_factory) == 0
