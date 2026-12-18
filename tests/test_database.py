"""Tests for the database engine, the UTC time type, and the migrations."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from sqlalchemy import func, inspect, select
from sqlalchemy.exc import OperationalError, StatementError
from sqlalchemy.orm import Session

from cfp_voting.dashboard.models import TalkGroup, TalkGroupMember
from cfp_voting.database import Base, create_database_engine
from cfp_voting.voting.models import CardKind, Vote, Voter, VoteValue

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from sqlalchemy.ext.asyncio import AsyncSession
    from sqlalchemy.orm import sessionmaker

    from cfp_voting.database import Database
    from tests.conftest import Clock

REPO_ROOT = Path(__file__).parents[1]


class TestUtcDateTime:
    """The UTC time column type."""

    def test_aware_utc_datetime_round_trips_with_microseconds(
        self, session_factory: sessionmaker[Session], clock: Clock
    ) -> None:
        """A time saved with microseconds comes back as the same aware UTC time."""
        saved_time = datetime(2027, 3, 1, 15, 0, 1, 123456, tzinfo=UTC)
        with session_factory() as writer:
            writer.add(Voter(token_hash="a" * 64, card_order=[], created_at=saved_time, last_seen_at=clock.now()))
            writer.commit()

        with session_factory() as reader:
            loaded = reader.scalars(select(Voter)).one()

        assert loaded.created_at == saved_time
        assert loaded.created_at.microsecond == 123456
        assert loaded.created_at.tzinfo is not None
        assert loaded.created_at.utcoffset() == timedelta(0)

    def test_other_offsets_are_stored_as_the_same_moment_in_utc(
        self, session_factory: sessionmaker[Session], clock: Clock
    ) -> None:
        """A time with a US Central offset comes back as the same moment, in UTC."""
        central_time = datetime(2027, 3, 1, 9, 0, tzinfo=timezone(timedelta(hours=-6)))
        with session_factory() as writer:
            writer.add(Voter(token_hash="a" * 64, card_order=[], created_at=central_time, last_seen_at=clock.now()))
            writer.commit()

        with session_factory() as reader:
            loaded = reader.scalars(select(Voter)).one()

        assert loaded.created_at == central_time
        assert loaded.created_at.utcoffset() == timedelta(0)
        assert loaded.created_at.hour == 15

    async def test_naive_datetime_is_refused(self, session: AsyncSession, clock: Clock) -> None:
        """Saving a time with no UTC offset raises, so a local time is never stored by mistake."""
        session.add(
            Voter(token_hash="a" * 64, card_order=[], created_at=datetime(2027, 3, 1, 9, 0), last_seen_at=clock.now())
        )

        with pytest.raises(StatementError, match="UTC offset"):
            await session.flush()


class TestEngine:
    """The engine's connection and transaction behavior."""

    async def test_writes_go_through_the_write_ahead_log(
        self, session: AsyncSession, make_voter: Callable[..., Awaitable[Voter]], database_path: Path
    ) -> None:
        """Connections run in WAL mode, so a write leaves a -wal file beside the database."""
        await make_voter(session)
        await session.commit()

        assert database_path.with_name(f"{database_path.name}-wal").exists()

    async def test_a_read_session_refuses_to_write(
        self, database: Database, make_voter: Callable[..., Awaitable[Voter]]
    ) -> None:
        """A route that takes a read session cannot save a change by accident: the database refuses it."""
        async with database.read_session() as reader:
            with pytest.raises(OperationalError, match="readonly"):
                await make_voter(reader)

    async def test_a_read_session_does_not_see_the_write_lock(
        self, database: Database, make_voter: Callable[..., Awaitable[Voter]]
    ) -> None:
        """A reader answers while a writer holds the write lock, because a read begins without taking it."""
        async with database.write_session() as writer:
            await make_voter(writer)
            async with database.read_session() as reader:
                assert await reader.scalar(select(func.count()).select_from(Voter)) == 0

    def test_two_threads_reading_then_writing_one_voter_both_succeed(
        self, session_factory: sessionmaker[Session], seed_voter: Callable[..., Voter]
    ) -> None:
        """Two read-then-write transactions on one voter run one after the other, with no lock error.

        The first thread reads and then waits, so the second thread reaches the database while the
        first holds its place. A file database is used because an in-memory one hides lock errors.
        """
        with session_factory() as setup:
            voter_id = seed_voter(setup).id
            setup.commit()

        first_has_read = threading.Event()

        def bump_position(wait_after_read: bool) -> None:
            """Read the voter's position and write it back plus one, in one transaction.

            Args:
                wait_after_read: True for the thread that pauses between its read and its write.

            Raises:
                TimeoutError: When the first thread never signals that it has read.
            """
            if not wait_after_read and not first_has_read.wait(timeout=10):
                raise TimeoutError("first thread never read")
            with session_factory() as worker:
                voter = worker.get_one(Voter, voter_id)
                position = voter.position
                if wait_after_read:
                    first_has_read.set()
                    time.sleep(0.3)
                voter.position = position + 1
                worker.commit()

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(bump_position, True), pool.submit(bump_position, False)]
            for future in futures:
                future.result(timeout=30)

        with session_factory() as reader:
            assert reader.get_one(Voter, voter_id).position == 2


class TestMigrations:
    """The Alembic migrations."""

    def test_alembic_upgrade_produces_the_models_schema(self, tmp_path: Path) -> None:
        """`alembic upgrade head` on an empty file builds exactly the tables the models declare."""
        database_path = tmp_path / "migrated.sqlite3"
        alembic_config = Config(str(REPO_ROOT / "alembic.ini"))
        alembic_config.set_main_option("sqlalchemy.url", f"sqlite:///{database_path}")

        command.upgrade(alembic_config, "head")

        migrated_engine = create_database_engine(database_path)
        try:
            with migrated_engine.connect() as connection:
                differences = compare_metadata(MigrationContext.configure(connection), Base.metadata)
        finally:
            migrated_engine.dispose()
        assert differences == []

    def test_the_group_migration_downgrades_to_the_voting_tables_and_upgrades_again(self, tmp_path: Path) -> None:
        """Downgrading 0002 drops only the group tables, and upgrading builds them again."""
        database_path = tmp_path / "migrated.sqlite3"
        alembic_config = Config(str(REPO_ROOT / "alembic.ini"))
        alembic_config.set_main_option("sqlalchemy.url", f"sqlite:///{database_path}")

        def table_names() -> set[str]:
            """List the tables the file holds now.

            Returns:
                The table names, including alembic's own.
            """
            checked_engine = create_database_engine(database_path)
            try:
                return set(inspect(checked_engine).get_table_names())
            finally:
                checked_engine.dispose()

        command.upgrade(alembic_config, "head")
        assert {"talk_groups", "talk_group_members"} <= table_names()

        command.downgrade(alembic_config, "0001")
        assert table_names() == {"alembic_version", "voters", "votes"}

        command.upgrade(alembic_config, "head")
        assert {"talk_groups", "talk_group_members"} <= table_names()

    def test_the_group_migration_keeps_voters_and_votes_through_a_downgrade_and_upgrade(self, tmp_path: Path) -> None:
        """Voters and votes saved before 0002 survive it, and a group saved after it goes with the downgrade."""
        database_path = tmp_path / "migrated.sqlite3"
        alembic_config = Config(str(REPO_ROOT / "alembic.ini"))
        alembic_config.set_main_option("sqlalchemy.url", f"sqlite:///{database_path}")
        moment = datetime(2027, 3, 2, tzinfo=UTC)
        command.upgrade(alembic_config, "0001")
        migrated_engine = create_database_engine(database_path)
        try:
            with Session(migrated_engine) as session:
                voter = Voter(token_hash="a" * 64, card_order=["ZQ-001"], created_at=moment, last_seen_at=moment)
                session.add(voter)
                session.flush()
                session.add(
                    Vote(
                        voter_id=voter.id,
                        card_kind=CardKind.TALK,
                        card_id="ZQ-001",
                        value=VoteValue.YES,
                        created_at=moment,
                        updated_at=moment,
                    )
                )
                session.commit()

            def rows() -> list[tuple[object, ...]]:
                """Read every column of every voter and vote in the file now.

                Returns:
                    One tuple per row, voters first, so any changed value shows up in a comparison.
                """
                with Session(migrated_engine) as reader:
                    voters = reader.execute(select(*Voter.__table__.c).order_by(Voter.id))
                    votes = reader.execute(select(*Vote.__table__.c).order_by(Vote.id))
                    return [tuple(row) for row in [*voters, *votes]]

            before = rows()
            assert len(before) == 2

            command.upgrade(alembic_config, "head")
            with Session(migrated_engine) as session:
                session.add(TalkGroup(name="Pair", members=[TalkGroupMember(talk_code="ZQ-001")]))
                session.commit()
            assert rows() == before

            command.downgrade(alembic_config, "0001")
            assert rows() == before

            command.upgrade(alembic_config, "head")
            assert rows() == before
            with Session(migrated_engine) as session:
                assert session.scalar(select(func.count()).select_from(TalkGroup)) == 0
        finally:
            migrated_engine.dispose()
