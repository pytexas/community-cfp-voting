"""Tests for the command that checks the content files before they are pushed."""

from typing import TYPE_CHECKING

from cfp_voting.content import check
from tests.content.conftest import VALID_CONFIG, valid_talks

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    import pytest


class TestCheck:
    """The exit code says whether the files can be pushed."""

    def test_valid_files_exit_0(
        self,
        write_talks: Callable[[object], Path],
        write_config: Callable[[str], Path],
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        talks_path = write_talks(valid_talks())
        config_path = write_config(VALID_CONFIG)

        exit_code = check.main(["--talks", str(talks_path), "--config", str(config_path)])

        assert exit_code == 0
        assert "OK" in capsys.readouterr().out

    def test_invalid_talks_exit_1_and_name_the_problem(
        self,
        write_talks: Callable[[object], Path],
        write_config: Callable[[str], Path],
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        talks_path = write_talks([{"code": "T-001", "title": "One", "description": "Text", "speakers": "Nobody"}])
        config_path = write_config(VALID_CONFIG)

        exit_code = check.main(["--talks", str(talks_path), "--config", str(config_path)])

        assert exit_code == 1
        assert "unknown field" in capsys.readouterr().err

    def test_invalid_config_exit_1(
        self,
        write_talks: Callable[[object], Path],
        write_config: Callable[[str], Path],
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        talks_path = write_talks(valid_talks())
        config_path = write_config("super_vots = 3\n")

        exit_code = check.main(["--talks", str(talks_path), "--config", str(config_path)])

        assert exit_code == 1
        assert "super_vots" in capsys.readouterr().err
