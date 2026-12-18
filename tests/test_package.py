"""Smoke test that gives pytest something to collect."""

from importlib.metadata import version


def test_package_version_is_readable() -> None:
    """The installed distribution reports a version string."""
    assert version("cfp-voting")
