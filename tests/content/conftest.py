"""Fixtures that write invented talks and config files for the content tests."""

import json
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

VALID_CONFIG = """
opens_at = 2027-03-01T09:00:00-06:00
closes_at = 2027-03-15T21:00:00-05:00
super_votes = 3

[[questions]]
id = "first-timer"
text = "Is this your first PyTexas?"
after = 5

[[questions]]
id = "workshops"
text = "Would you join a workshop day?"
after = 10
detail = "A full-day, hands-on session before the conference."
"""


def valid_talks() -> list[dict[str, object]]:
    """Build a small list of invented talks.

    Returns:
        Three talk entries, the last one withdrawn.
    """
    return [
        {"code": "T-001", "title": "Testing Async Code", "description": "How to test coroutines."},
        {"code": "T-002", "title": "Packaging With uv", "description": "From pyproject to wheel."},
        {"code": "T-003", "title": "Old Idea", "description": "Pulled by its author.", "withdrawn": True},
    ]


@pytest.fixture
def write_talks(tmp_path: Path) -> Callable[[object], Path]:
    """Provide a function that writes a talks file.

    Args:
        tmp_path: Pytest's temporary directory for this test.

    Returns:
        A function that takes any JSON-serializable value and returns the path it wrote.
    """

    def write(content: object) -> Path:
        """Write the content as JSON to talks.json.

        Args:
            content: The value to serialize.

        Returns:
            The path of the written file.
        """
        path = tmp_path / "talks.json"
        path.write_text(json.dumps(content), encoding="utf-8")
        return path

    return write


@pytest.fixture
def write_config(tmp_path: Path) -> Callable[[str], Path]:
    """Provide a function that writes a config file.

    Args:
        tmp_path: Pytest's temporary directory for this test.

    Returns:
        A function that takes TOML text and returns the path it wrote.
    """

    def write(text: str) -> Path:
        """Write the text to config.toml.

        Args:
            text: The TOML text.

        Returns:
            The path of the written file.
        """
        path = tmp_path / "config.toml"
        path.write_text(text, encoding="utf-8")
        return path

    return write
