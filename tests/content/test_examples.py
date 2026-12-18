"""Tests that the example files in the repo load."""

from pathlib import Path

from cfp_voting.content.service import load_content, render_description

REPO_ROOT = Path(__file__).parents[2]


class TestExampleFiles:
    """The example files shipped in the repo."""

    def test_example_files_load(self) -> None:
        """config.example.toml and talks.example.json load without error, and cover the documented cases."""
        content = load_content(REPO_ROOT / "talks.example.json", REPO_ROOT / "config.example.toml")

        assert len(content.talks) == 30
        assert sum(talk.withdrawn for talk in content.talks) == 1
        assert len(content.config.questions) == 2
        assert any("<strong>" in render_description(talk.description) for talk in content.talks)
