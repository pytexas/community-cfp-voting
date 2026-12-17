"""Tests for the environment settings."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from cfp_voting.settings import Settings

GOOD_KEY = "k" * 32


def load_settings() -> Settings:
    """Build Settings from the environment alone, ignoring any .env file.

    Returns:
        The settings.

    Raises:
        ValidationError: When a setting is missing or invalid.
    """
    # mypy cannot see that pydantic-settings fills the required fields from the environment,
    # and the canonical mypy config has no pydantic plugin.
    return Settings(_env_file=None)  # type: ignore[call-arg]


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every setting from the environment, so each test starts from nothing.

    Args:
        monkeypatch: Pytest's environment patcher.
    """
    for name in (
        "IP_HASH_KEY",
        "DASHBOARD_PASSWORD",
        "DATABASE_PATH",
        "TALKS_PATH",
        "CONFIG_PATH",
        "TRUSTED_PROXIES",
        "LOG_LEVEL",
    ):
        monkeypatch.delenv(name, raising=False)


class TestSettings:
    """Settings read from the environment."""

    def test_settings_load_from_the_environment(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Every setting comes from its upper-case environment variable."""
        monkeypatch.setenv("IP_HASH_KEY", GOOD_KEY)
        monkeypatch.setenv("DASHBOARD_PASSWORD", "shared-secret")
        monkeypatch.setenv("DATABASE_PATH", "/data/votes.sqlite3")
        monkeypatch.setenv("TALKS_PATH", "/etc/talks.json")
        monkeypatch.setenv("CONFIG_PATH", "/etc/config.toml")
        monkeypatch.setenv("TRUSTED_PROXIES", "127.0.0.1, 10.0.0.0/8")
        monkeypatch.setenv("LOG_LEVEL", "DEBUG")

        settings = load_settings()

        assert settings.ip_hash_key.get_secret_value() == GOOD_KEY
        assert settings.dashboard_password.get_secret_value() == "shared-secret"
        assert settings.database_path == Path("/data/votes.sqlite3")
        assert settings.talks_path == Path("/etc/talks.json")
        assert settings.config_path == Path("/etc/config.toml")
        assert settings.trusted_proxies == ["127.0.0.1", "10.0.0.0/8"]
        assert settings.log_level == "DEBUG"

    def test_optional_settings_have_defaults(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Only the two secrets are required."""
        monkeypatch.setenv("IP_HASH_KEY", GOOD_KEY)
        monkeypatch.setenv("DASHBOARD_PASSWORD", "shared-secret")

        settings = load_settings()

        assert settings.database_path == Path("data/votes.sqlite3")
        assert settings.talks_path == Path("talks.json")
        assert settings.config_path == Path("config.toml")
        assert settings.trusted_proxies == []
        assert settings.log_level == "INFO"

    def test_missing_secrets_are_refused(self) -> None:
        """The app refuses to start without IP_HASH_KEY and DASHBOARD_PASSWORD."""
        with pytest.raises(ValidationError) as raised:
            load_settings()

        message = str(raised.value)
        assert "ip_hash_key" in message
        assert "dashboard_password" in message

    def test_short_key_is_refused_without_echoing_it(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A key under 32 characters is refused, and the error never prints it."""
        monkeypatch.setenv("IP_HASH_KEY", "too-short-key")
        monkeypatch.setenv("DASHBOARD_PASSWORD", "shared-secret")

        with pytest.raises(ValidationError, match="at least 32 characters") as raised:
            load_settings()

        assert "too-short-key" not in str(raised.value)

    def test_empty_password_is_refused(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """An empty dashboard password is refused."""
        monkeypatch.setenv("IP_HASH_KEY", GOOD_KEY)
        monkeypatch.setenv("DASHBOARD_PASSWORD", "")

        with pytest.raises(ValidationError, match="dashboard_password"):
            load_settings()
