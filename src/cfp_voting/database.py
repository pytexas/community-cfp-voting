"""The database engine, the declarative base, and the UTC time column type."""

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, Engine, create_engine, event
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.pool import AsyncAdaptedQueuePool
from sqlalchemy.types import TypeDecorator

if TYPE_CHECKING:
    import sqlite3
    from pathlib import Path

    from sqlalchemy.engine import Connection
    from sqlalchemy.engine.interfaces import Dialect
    from sqlalchemy.pool import ConnectionPoolEntry

BUSY_TIMEOUT_MILLISECONDS = 5000

# SQLite lets one transaction write at a time, so the writing pool holds one connection. A request that
# wants to write waits for it in the event loop, where waiting costs nothing, and never in SQLite's busy
# handler, which holds a thread and gives up after the busy timeout. Reads never wait for a writer in WAL
# mode, so the reading pool is sized for the reads that overlap, not for the voters. A request that finds
# its pool empty waits up to POOL_TIMEOUT_SECONDS for a connection, so a burst of voters queues and does
# not fail. Each connection is one thread inside aiosqlite.
WRITE_POOL_SIZE = 1
READ_POOL_SIZE = 8
POOL_TIMEOUT_SECONDS = 30


class Base(DeclarativeBase):
    """The declarative base every table inherits from."""


class UtcDateTime(TypeDecorator[datetime]):
    """A time column that always holds, and returns, an aware UTC datetime.

    SQLite drops timezones, so values are converted to UTC on the way in and tagged as UTC
    on the way out. A naive value is refused, because it could be local time.
    """

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        """Convert a time to UTC before it is stored.

        Args:
            value: The time to store, or None.
            dialect: The database dialect in use.

        Returns:
            The same moment in UTC, or None.

        Raises:
            ValueError: When the time has no UTC offset.
        """
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("a time without a UTC offset cannot be stored; attach a timezone first")
        return value.astimezone(UTC)

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        """Tag a stored time as UTC when it is read back.

        Args:
            value: The naive time SQLite returned, or None.
            dialect: The database dialect in use.

        Returns:
            The same time as an aware UTC datetime, or None.
        """
        return None if value is None else value.replace(tzinfo=UTC)


def install_connection_settings(sync_engine: Engine, *, read_only: bool) -> None:
    """Set the SQLite modes on every connection of an engine, for the sync and the async engines alike.

    This is the one place that holds SQL text in the app: the connection PRAGMAs and the BEGIN
    statements. The ORM has no way to ask for either.

    Every connection runs in WAL mode with foreign keys on, a 5 second busy timeout, and secure
    delete on, so a deleted or changed value is zeroed in the file and not left in free space.
    A writing engine starts every transaction with BEGIN IMMEDIATE, so a transaction that reads
    and then writes takes the write lock first and waits its turn, instead of failing at once with
    a busy-snapshot error when another writer commits in between. A read-only engine starts with a
    plain BEGIN, which never takes the write lock, and its connections have query_only on, so a
    write through one fails with an error and can never be saved.

    Args:
        sync_engine: The engine to configure. For an async engine, its sync_engine.
        read_only: True for the engine that serves reads.
    """

    @event.listens_for(sync_engine, "connect")
    def configure_connection(dbapi_connection: sqlite3.Connection, connection_record: ConnectionPoolEntry) -> None:
        """Set the SQLite modes on a new connection.

        Setting isolation_level to None stops the driver from opening transactions on its own,
        so the begin listener below is the only thing that does.

        Args:
            dbapi_connection: The new connection, from sqlite3 or aiosqlite.
            connection_record: The pool's record for the connection.
        """
        dbapi_connection.isolation_level = None
        cursor = dbapi_connection.cursor()
        cursor.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MILLISECONDS}")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA secure_delete=ON")
        if read_only:
            cursor.execute("PRAGMA query_only=ON")
        cursor.close()

    @event.listens_for(sync_engine, "begin")
    def begin_transaction(connection: Connection) -> None:
        """Start each transaction in the mode the engine was made for.

        Args:
            connection: The connection beginning a transaction.
        """
        connection.exec_driver_sql("BEGIN" if read_only else "BEGIN IMMEDIATE")


def create_database_engine(path: Path | str) -> Engine:
    """Create the synchronous engine that the migrations, the backup, the content check, and the tests use.

    It writes, so every transaction starts with BEGIN IMMEDIATE. The app itself uses Database.

    Args:
        path: The SQLite file.

    Returns:
        A new engine. The caller disposes of it.
    """
    engine = create_engine(f"sqlite:///{path}")
    install_connection_settings(engine, read_only=False)
    return engine


class Database:
    """The app's database: one engine for reads and one for writes, both async.

    A request opens one session from one of them and holds it for the whole request. A write
    session is for any request that changes a row, a read session for any request that does not.
    The two have separate pools, so a read never waits behind a writer.
    """

    def __init__(self, path: Path | str) -> None:
        """Create both engines. No connection opens until the first query.

        Args:
            path: The SQLite file.
        """
        url = f"sqlite+aiosqlite:///{path}"
        self._readers = self._build_engine(url, read_only=True, pool_size=READ_POOL_SIZE)
        self._writers = self._build_engine(url, read_only=False, pool_size=WRITE_POOL_SIZE)
        self._read_factory = async_sessionmaker(self._readers, expire_on_commit=False)
        self._write_factory = async_sessionmaker(self._writers, expire_on_commit=False)

    @staticmethod
    def _build_engine(url: str, *, read_only: bool, pool_size: int) -> AsyncEngine:
        """Build one engine with a fixed pool size, which never grows past it.

        Args:
            url: The database URL.
            read_only: True for the engine that serves reads.
            pool_size: How many connections the pool holds.

        Returns:
            The engine.
        """
        engine = create_async_engine(
            url,
            poolclass=AsyncAdaptedQueuePool,
            pool_size=pool_size,
            max_overflow=0,
            pool_timeout=POOL_TIMEOUT_SECONDS,
        )
        install_connection_settings(engine.sync_engine, read_only=read_only)
        return engine

    def read_session(self) -> AsyncSession:
        """Make a session that can read and cannot write.

        Returns:
            A session, to use as `async with`. It is closed, and its transaction rolled back, on exit.
        """
        return self._read_factory()

    def write_session(self) -> AsyncSession:
        """Make a session that can read and write, and holds the write lock from its first query.

        Returns:
            A session, to use as `async with`. Commit before the block ends, or the work is rolled back.
        """
        return self._write_factory()

    async def dispose(self) -> None:
        """Close every connection."""
        await self._readers.dispose()
        await self._writers.dispose()
