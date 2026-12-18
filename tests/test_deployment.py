"""Tests for the deployment files: the compose service, the data mounts, and the Docker image."""

import re
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parents[1]
COMPOSE = (REPOSITORY / "docker-compose.yml").read_text()
DOCKERFILE = (REPOSITORY / "Dockerfile").read_text()
JUSTFILE = (REPOSITORY / "justfile").read_text()


def recipe(name: str) -> str:
    """Read one justfile recipe.

    Args:
        name: The recipe name.

    Returns:
        The recipe's lines, from its name to the next blank line.
    """
    match = re.search(rf"^{name}:.*?(?=\n\n|\Z)", JUSTFILE, re.DOTALL | re.MULTILINE)
    assert match is not None
    return match.group(0)


class TestCompose:
    """The service is named so it fits the shared project, and the data stays where the spec says."""

    def test_the_service_is_named_voting_and_not_web(self) -> None:
        services = COMPOSE.split("\nvolumes:")[0]

        assert re.search(r"^  voting:$", services, re.MULTILINE)
        assert not re.search(r"^  web:$", services, re.MULTILINE)

    def test_the_database_is_on_a_named_volume(self) -> None:
        assert "- voting_data:/data" in COMPOSE
        assert re.search(r"^volumes:\n  voting_data:", COMPOSE, re.MULTILINE)

    def test_the_talks_and_the_config_are_mounted_read_only_and_nothing_else_of_the_repo_is(self) -> None:
        mounts = re.findall(r"^\s+- (\S+:\S+)$", COMPOSE, re.MULTILINE)

        assert "./data/anonymized/talks.json:/config/talks.json:ro" in mounts
        assert "./data/config.toml:/config/config.toml:ro" in mounts
        assert sorted(mount for mount in mounts if mount.startswith(".")) == [
            "./data/anonymized/talks.json:/config/talks.json:ro",
            "./data/config.toml:/config/config.toml:ro",
        ]


class TestImage:
    """The image migrates before it serves, runs as a plain user, and carries what WeasyPrint needs."""

    def test_migrations_run_before_the_app_starts(self) -> None:
        command = re.search(r"^CMD (.*)$", DOCKERFILE, re.MULTILINE)

        assert command is not None
        assert command.group(1).index("alembic upgrade head") < command.group(1).index("python -m cfp_voting")

    def test_the_image_installs_the_pango_libraries(self) -> None:
        for package in ("libpango-1.0-0", "libpangoft2-1.0-0", "libharfbuzz-subset0"):
            assert package in DOCKERFILE

    def test_the_image_installs_fonts_for_emoji_and_cjk_characters(self) -> None:
        for package in ("fonts-noto-color-emoji", "fonts-noto-cjk"):
            assert package in DOCKERFILE

    def test_the_app_does_not_run_as_root(self) -> None:
        assert re.search(r"^USER voting$", DOCKERFILE, re.MULTILINE)


class TestPushData:
    """The push copies the two files and nothing else."""

    def test_it_copies_exactly_talks_json_and_config_toml(self) -> None:
        copies = re.findall(r"^\s+scp (\S+) ", recipe("push-data"), re.MULTILINE)

        assert copies == ["data/anonymized/talks.json", "data/config.toml"]
