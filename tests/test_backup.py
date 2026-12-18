"""Tests for the database backup command."""

import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import update
from sqlalchemy.orm import Session

from cfp_voting import backup
from cfp_voting.database import Base, create_database_engine
from cfp_voting.voting.models import CardKind, FlagReason, Vote, Voter, VoteValue

if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlalchemy import Engine

MOMENT = datetime(2027, 3, 1, 15, 0, tzinfo=UTC)
HASHES = [f"{number:02x}" * 32 for number in range(1, 4)]


def add_voters(session: Session) -> None:
    """Save three voters with address hashes, one of them flagged, and a vote each.

    Args:
        session: The session to save in. It commits.
    """
    for number, ip_hash in enumerate(HASHES):
        voter = Voter(
            token_hash=f"{number:064d}",
            ip_hash=ip_hash,
            flag_reason=FlagReason.SHARED_IP if number == 0 else None,
            card_order=["ZQ-001"],
            created_at=MOMENT,
            last_seen_at=MOMENT,
        )
        session.add(voter)
        session.flush()
        session.add(
            Vote(
                voter_id=voter.id,
                card_kind=CardKind.TALK,
                card_id="ZQ-001",
                value=VoteValue.YES,
                created_at=MOMENT,
                updated_at=MOMENT,
            )
        )
    session.commit()


@pytest.fixture
def live_engine(tmp_path: Path) -> Iterator[Engine]:
    """Provide the app's database with voters whose rows are still in the WAL file.

    Args:
        tmp_path: Pytest's temporary directory for this test.

    Yields:
        The engine, which stays open, so the app is still writing.
    """
    engine = create_database_engine(tmp_path / "votes.sqlite3")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        add_voters(session)
    yield engine
    engine.dispose()


@pytest.fixture
def live_database(live_engine: Engine) -> Path:
    """Provide the path of the live database.

    Args:
        live_engine: The open database.

    Returns:
        The database file.
    """
    return Path(live_engine.url.database or "")


def read_copy(output: Path, query: str) -> list[tuple[object, ...]]:
    """Read a finished backup on its own, with no WAL file beside it.

    Args:
        output: The backup file.
        query: The query to run.

    Returns:
        The rows.
    """
    copy = sqlite3.connect(f"{output.resolve().as_uri()}?mode=ro", uri=True)
    try:
        return copy.execute(query).fetchall()
    finally:
        copy.close()


class TestBackup:
    """A backup is complete, never overwrites, and says what went wrong."""

    def test_backup_with_an_open_writer_is_complete_and_passes_the_integrity_check(
        self, live_database: Path, tmp_path: Path
    ) -> None:
        output = tmp_path / "copy.sqlite3"

        exit_code = backup.main(["--database", str(live_database), "--output", str(output)])

        assert exit_code == 0
        assert read_copy(output, "PRAGMA integrity_check") == [("ok",)]
        assert read_copy(output, "SELECT count(*) FROM votes") == [(3,)]

    def test_backup_includes_rows_that_are_still_in_the_wal_file(
        self, live_engine: Engine, live_database: Path, tmp_path: Path
    ) -> None:
        with Session(live_engine) as session:
            session.add(Voter(token_hash="f" * 64, card_order=[], created_at=MOMENT, last_seen_at=MOMENT))
            session.commit()
        output = tmp_path / "copy.sqlite3"

        backup.main(["--database", str(live_database), "--output", str(output)])

        assert read_copy(output, "SELECT count(*) FROM voters") == [(4,)]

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

    def test_a_missing_output_folder_exits_1_and_names_the_folder(
        self, live_database: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        folder = tmp_path / "nodir"

        exit_code = backup.main(["--database", str(live_database), "--output", str(folder / "copy.sqlite3")])

        error = capsys.readouterr().err
        assert exit_code == 1
        assert f"{folder}: no such folder" in error
        assert ".backup-" not in error
        assert not folder.exists()


class TestAddressHashes:
    """The copy holds no address hash, in its rows or anywhere in its bytes."""

    def test_the_copy_has_no_address_hashes_and_keeps_the_flags_and_votes(
        self, live_database: Path, tmp_path: Path
    ) -> None:
        output = tmp_path / "copy.sqlite3"

        backup.main(["--database", str(live_database), "--output", str(output)])

        assert read_copy(output, "SELECT count(*) FROM voters WHERE ip_hash IS NOT NULL") == [(0,)]
        assert read_copy(output, "SELECT flag_reason FROM voters ORDER BY id") == [("shared_ip",), (None,), (None,)]
        assert read_copy(output, "SELECT count(*) FROM votes") == [(3,)]

    def test_no_address_hash_is_left_in_the_bytes_of_the_file(self, live_database: Path, tmp_path: Path) -> None:
        output = tmp_path / "copy.sqlite3"

        backup.main(["--database", str(live_database), "--output", str(output)])

        data = output.read_bytes()
        for ip_hash in HASHES:
            assert ip_hash.encode() not in data

    def test_hashes_the_live_database_already_deleted_are_not_in_the_copy(
        self, live_engine: Engine, live_database: Path, tmp_path: Path
    ) -> None:
        with Session(live_engine) as session:
            session.execute(update(Voter).values(ip_hash=None))
            session.commit()
        output = tmp_path / "copy.sqlite3"

        backup.main(["--database", str(live_database), "--output", str(output)])

        data = output.read_bytes()
        for ip_hash in HASHES:
            assert ip_hash.encode() not in data

    def test_nothing_is_left_beside_the_copy_and_a_failed_clean_leaves_no_output(
        self, live_database: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        output_folder = tmp_path / "out"
        output_folder.mkdir()
        output = output_folder / "copy.sqlite3"
        backup.main(["--database", str(live_database), "--output", str(output)])
        assert [path.name for path in output_folder.iterdir()] == ["copy.sqlite3"]
        output.unlink()

        def fail(*arguments: object) -> None:
            raise RuntimeError("the clean step failed")

        monkeypatch.setattr(backup, "clear_address_hashes", fail)

        with pytest.raises(RuntimeError, match="clean step"):
            backup.back_up(live_database, output)

        assert list(output_folder.iterdir()) == []
