"""The database engine, the declarative base, and the UTC time column type."""

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, Engine, create_engine, event
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.types import TypeDecorator

if TYPE_CHECKING:
    import sqlite3
    from pathlib import Path

    from sqlalchemy.engine import Connection
    from sqlalchemy.engine.interfaces import Dialect
    from sqlalchemy.pool import ConnectionPoolEntry

BUSY_TIMEOUT_MILLISECONDS = 5000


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


def create_database_engine(path: Path | str) -> Engine:
    """Create the engine that the app, the tests, and the migrations all use.

    Every connection runs in WAL mode with foreign keys on and a 5 second busy timeout.
    Every transaction starts with BEGIN IMMEDIATE, so a transaction that reads and then writes
    takes the write lock first and waits its turn, instead of failing with "database is locked"
    when another writer commits in between.

    Args:
        path: The SQLite file.

    Returns:
        A new engine. The caller disposes of it.
    """
    engine = create_engine(f"sqlite:///{path}")

    # This function holds the only SQL text in the app: the connection PRAGMAs and BEGIN IMMEDIATE.
    # The ORM has no way to ask for either.
    @event.listens_for(engine, "connect")
    def configure_connection(dbapi_connection: sqlite3.Connection, connection_record: ConnectionPoolEntry) -> None:
        """Set the SQLite modes on a new connection.

        Setting isolation_level to None stops the sqlite3 module from opening transactions
        on its own, so the begin listener below is the only thing that does.

        Args:
            dbapi_connection: The new sqlite3 connection.
            connection_record: The pool's record for the connection.
        """
        dbapi_connection.isolation_level = None
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MILLISECONDS}")
        cursor.close()

    @event.listens_for(engine, "begin")
    def begin_immediate(connection: Connection) -> None:
        """Start each transaction by taking the write lock.

        Args:
            connection: The connection beginning a transaction.
        """
        connection.exec_driver_sql("BEGIN IMMEDIATE")

    return engine
