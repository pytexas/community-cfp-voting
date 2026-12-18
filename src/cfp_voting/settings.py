"""Settings read from the environment, and from .env in local development."""

from pathlib import Path
from typing import Annotated

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

MIN_IP_HASH_KEY_LENGTH = 32


class Settings(BaseSettings):
    """Deployment settings. The app refuses to start without the two secrets.

    Attributes:
        ip_hash_key: The HMAC key for IP hashes and public card IDs, at least 32 characters.
        dashboard_password: The one shared password for /dashboard.
        database_path: The SQLite file.
        talks_path: The talks.json file.
        config_path: The config.toml file.
        trusted_proxies: Addresses whose X-Forwarded-For header is believed, as a comma-separated list.
        log_level: The standard library logging level name.
    """

    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    ip_hash_key: SecretStr
    dashboard_password: SecretStr = Field(min_length=1)
    database_path: Path = Path("data/votes.sqlite3")
    talks_path: Path = Path("talks.json")
    config_path: Path = Path("config.toml")
    trusted_proxies: Annotated[list[str], NoDecode] = []
    log_level: str = "INFO"

    @field_validator("ip_hash_key")
    @classmethod
    def require_long_key(cls, value: SecretStr) -> SecretStr:
        """Check that the key is long enough to be a key.

        Args:
            value: The key from the environment.

        Returns:
            The same key.

        Raises:
            ValueError: When the key is shorter than 32 characters.
        """
        if len(value.get_secret_value()) < MIN_IP_HASH_KEY_LENGTH:
            raise ValueError(f"must be at least {MIN_IP_HASH_KEY_LENGTH} characters")
        return value

    @field_validator("trusted_proxies", mode="before")
    @classmethod
    def split_proxies(cls, value: str | list[str]) -> list[str]:
        """Split a comma-separated list from the environment.

        Args:
            value: The raw text, or a list when set in code.

        Returns:
            The addresses with surrounding spaces removed and blanks dropped.
        """
        if isinstance(value, str):
            return [part.strip() for part in value.split(",") if part.strip()]
        return value
