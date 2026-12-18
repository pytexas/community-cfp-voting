"""Tests for deleting address hashes after voting."""

import logging
from datetime import timedelta
from typing import TYPE_CHECKING

from sqlalchemy import event, select

from cfp_voting.abuse.service import delete_expired_ip_hashes
from cfp_voting.voting.models import CardKind, FlagReason, Vote, Voter, VoteValue
from tests.conftest import START_TIME

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import pytest
    from sqlalchemy import Connection, Engine
    from sqlalchemy.engine.interfaces import DBAPICursor, ExecutionContext
    from sqlalchemy.ext.asyncio import AsyncSession

    from cfp_voting.content.models import Content

HASH = "a" * 64
CLOSES_AT = START_TIME + timedelta(days=30)
DELETE_AT = CLOSES_AT + timedelta(days=7)


def closed_content(make_content: Callable[..., Content], days: int = 7) -> Content:
    """Build content whose voting closes at CLOSES_AT.

    Args:
        make_content: The content factory.
        days: The days after closing before hashes are deleted.

    Returns:
        The content.
    """
    content = make_content()
    content.config.closes_at = CLOSES_AT
    content.config.delete_ip_hashes_after_days = days
    return content


class TestDeleteExpiredIpHashes:
    """Address hashes are cleared 7 days after voting closes, and nothing else changes."""

    async def test_nothing_is_deleted_before_closing_plus_the_delay(
        self, session: AsyncSession, make_content: Callable[..., Content], make_voter: Callable[..., Awaitable[Voter]]
    ) -> None:
        """One second early is still early."""
        voter = await make_voter(session, ip_hash=HASH)

        cleared = await delete_expired_ip_hashes(
            session, closed_content(make_content).config, DELETE_AT - timedelta(seconds=1)
        )

        assert cleared == 0
        assert voter.ip_hash == HASH

    async def test_at_that_moment_every_hash_becomes_empty(
        self, session: AsyncSession, make_content: Callable[..., Content], make_voter: Callable[..., Awaitable[Voter]]
    ) -> None:
        """The deadline itself is the first moment they go."""
        voters = [await make_voter(session, ip_hash=HASH) for _voter in range(3)]
        voters.append(await make_voter(session, ip_hash="b" * 64))

        cleared = await delete_expired_ip_hashes(session, closed_content(make_content).config, DELETE_AT)
        await session.commit()

        assert cleared == 4
        assert all(voter.ip_hash is None for voter in voters)
        assert not (await session.scalars(select(Voter).where(Voter.ip_hash.is_not(None)))).all()

    async def test_the_delay_comes_from_the_config(
        self, session: AsyncSession, make_content: Callable[..., Content], make_voter: Callable[..., Awaitable[Voter]]
    ) -> None:
        """Three days means three days."""
        voter = await make_voter(session, ip_hash=HASH)
        content = closed_content(make_content, days=3)

        assert (
            await delete_expired_ip_hashes(
                session, content.config, CLOSES_AT + timedelta(days=3) - timedelta(seconds=1)
            )
            == 0
        )
        assert await delete_expired_ip_hashes(session, content.config, CLOSES_AT + timedelta(days=3)) == 1
        assert voter.ip_hash is None

    async def test_flags_votes_and_voters_stay(
        self, session: AsyncSession, make_content: Callable[..., Content], make_voter: Callable[..., Awaitable[Voter]]
    ) -> None:
        """Only the hash goes."""
        voter = await make_voter(session, ip_hash=HASH)
        voter.flag_reason = FlagReason.SHARED_IP
        session.add(
            Vote(
                voter_id=voter.id,
                card_kind=CardKind.TALK,
                card_id="T-001",
                value=VoteValue.YES,
                created_at=START_TIME,
                updated_at=START_TIME,
            )
        )
        await session.commit()

        await delete_expired_ip_hashes(session, closed_content(make_content).config, DELETE_AT)
        await session.commit()

        assert (await session.scalars(select(Voter))).one().flag_reason is FlagReason.SHARED_IP
        assert len((await session.scalars(select(Vote))).all()) == 1

    async def test_nothing_is_deleted_when_closes_at_is_blank(
        self, session: AsyncSession, make_content: Callable[..., Content], make_voter: Callable[..., Awaitable[Voter]]
    ) -> None:
        """Voting that never closes never expires."""
        voter = await make_voter(session, ip_hash=HASH)

        cleared = await delete_expired_ip_hashes(session, make_content().config, DELETE_AT + timedelta(days=3650))

        assert cleared == 0
        assert voter.ip_hash == HASH

    async def test_running_it_twice_is_harmless_and_the_second_run_changes_no_rows(
        self,
        session: AsyncSession,
        engine: Engine,
        make_content: Callable[..., Content],
        make_voter: Callable[..., Awaitable[Voter]],
    ) -> None:
        """The second run clears nothing and sends no UPDATE at all."""
        await make_voter(session, ip_hash=HASH)
        content = closed_content(make_content)
        assert await delete_expired_ip_hashes(session, content.config, DELETE_AT) == 1
        await session.commit()
        statements: list[str] = []

        @event.listens_for(engine, "before_cursor_execute")
        def record(
            connection: Connection,
            cursor: DBAPICursor,
            statement: str,
            parameters: object,
            context: ExecutionContext | None,
            executemany: bool,  # noqa: FBT001  (SQLAlchemy's event signature)
        ) -> None:
            """Remember each statement the database is sent.

            Args:
                connection: The connection running the statement.
                cursor: The DBAPI cursor.
                statement: The SQL text.
                parameters: The bound values.
                context: The execution context.
                executemany: Whether the statement runs for many rows.
            """
            statements.append(statement)

        cleared = await delete_expired_ip_hashes(session, content.config, DELETE_AT + timedelta(days=1))

        assert cleared == 0
        assert not [statement for statement in statements if statement.lstrip().upper().startswith("UPDATE")]

    async def test_the_count_is_logged_only_when_it_is_above_zero_and_never_the_hash(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        make_voter: Callable[..., Awaitable[Voter]],
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """A clean run is silent, and a real one says how many."""
        await make_voter(session, ip_hash=HASH)
        content = closed_content(make_content)

        with caplog.at_level(logging.INFO):
            await delete_expired_ip_hashes(session, content.config, DELETE_AT)
            await delete_expired_ip_hashes(session, content.config, DELETE_AT)

        assert len(caplog.records) == 1
        assert "1" in caplog.text
        assert HASH not in caplog.text
