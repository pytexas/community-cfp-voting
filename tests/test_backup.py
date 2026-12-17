"""Tests for the database backup command."""

import sqlite3
from typing import TYPE_CHECKING

import pytest

from cfp_voting import backup

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


@pytest.fixture
def live_database(tmp_path: Path) -> Iterator[Path]:
    """Provide a WAL database with an open writer and rows that are still in the WAL file.

    Args:
        tmp_path: Pytest's temporary directory for this test.

    Yields:
        The database path, with the writer connection still open.
    """
    path = tmp_path / "votes.sqlite3"
    writer = sqlite3.connect(path)
    writer.execute("PRAGMA journal_mode=WAL")
    # Keep SQLite from moving the WAL into the main file on its own, so the rows stay in the WAL.
    writer.execute("PRAGMA wal_autocheckpoint=0")
    writer.execute("CREATE TABLE votes (id INTEGER PRIMARY KEY, value TEXT)")
    writer.executemany("INSERT INTO votes (value) VALUES (?)", [("yes",), ("no",), ("super",)])
    writer.commit()
    yield path
    writer.close()


class TestBackup:
    """A backup is complete, never overwrites, and says what went wrong."""

    def test_backup_with_an_open_writer_is_complete_and_passes_the_integrity_check(
        self, live_database: Path, tmp_path: Path
    ) -> None:
        output = tmp_path / "copy.sqlite3"

        exit_code = backup.main(["--database", str(live_database), "--output", str(output)])

        assert exit_code == 0
        copy = sqlite3.connect(output)
        try:
            assert copy.execute("PRAGMA integrity_check").fetchone() == ("ok",)
            assert copy.execute("SELECT count(*) FROM votes").fetchone() == (3,)
        finally:
            copy.close()

    def test_backup_includes_rows_that_are_still_in_the_wal_file(self, live_database: Path, tmp_path: Path) -> None:
        wal = live_database.with_name(live_database.name + "-wal")
        assert wal.stat().st_size > 0
        output = tmp_path / "copy.sqlite3"

        backup.main(["--database", str(live_database), "--output", str(output)])

        copy = sqlite3.connect(output)
        try:
            assert copy.execute("SELECT value FROM votes ORDER BY id").fetchall() == [("yes",), ("no",), ("super",)]
        finally:
            copy.close()

    def test_an_existing_output_file_is_refused_and_left_alone(
        self, live_database: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        output = tmp_path / "copy.sqlite3"
        output.write_text("keep me", encoding="utf-8")

        exit_code = backup.main(["--database", str(live_database), "--output", str(output)])

        assert exit_code == 1
        assert "already exists" in capsys.readouterr().err
        assert output.read_text(encoding="utf-8") == "keep me"

    def test_a_missing_database_exits_1_with_a_message_and_creates_nothing(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        missing = tmp_path / "nope.sqlite3"
        output = tmp_path / "copy.sqlite3"

        exit_code = backup.main(["--database", str(missing), "--output", str(output)])

        assert exit_code == 1
        assert "no database" in capsys.readouterr().err
        assert not missing.exists()
        assert not output.exists()
