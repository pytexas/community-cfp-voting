"""Abuse controls: address hashes, the two flags, and deleting hashes after voting.

Flagged voters can still vote and see no difference. A flag only tells organizers which
voters to leave out of the results by default.
"""

import hashlib
import hmac
import ipaddress
import logging
from datetime import timedelta
from statistics import median
from typing import TYPE_CHECKING

from sqlalchemy import func, select, update

from cfp_voting.voting.models import FlagReason, Voter

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

    from sqlalchemy.ext.asyncio import AsyncSession

    from cfp_voting.content.models import VotingConfig

logger = logging.getLogger(__name__)

IPV6_PREFIX_LENGTH = 64
SPEED_MIN_CARDS = 20
SPEED_MAX_MEDIAN_GAP_SECONDS = 1.0


def hash_address(address: str, key: str) -> str:
    """Hash a client address, because the app never stores or logs one in the clear.

    An IPv6 address is cut to its /64 first, because one home network gets a whole /64 and
    its devices would otherwise look like different people. An IPv4-mapped IPv6 address
    (::ffff:192.0.2.10) is read as its IPv4 address. The server sends a string, so an address
    that does not parse is hashed as raw text instead of raising: a bad header must not crash
    a vote, and the text is never stored or logged.

    The key also makes public card IDs, so the hashed text starts with "ip:" to keep the two
    uses of the key apart.

    Args:
        address: The client address as text.
        key: The app's secret key, IP_HASH_KEY.

    Returns:
        An HMAC-SHA-256 of the address, as 64 hex characters.
    """
    try:
        parsed = ipaddress.ip_address(address)
    except ValueError:
        text = address
    else:
        if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped is not None:
            parsed = parsed.ipv4_mapped
        if isinstance(parsed, ipaddress.IPv6Address):
            text = str(ipaddress.IPv6Network((int(parsed), IPV6_PREFIX_LENGTH), strict=False))
        else:
            text = str(parsed)

    return hmac.new(key.encode(), f"ip:{text}".encode(), hashlib.sha256).hexdigest()


async def shared_ip_flag(session: AsyncSession, ip_hash: str, limit: int) -> FlagReason | None:
    """Decide whether a new voter on this address is one too many.

    The first `limit` voters per address hash count normally, so the new voter is flagged when
    `limit` voters are already stored with the same hash. Voters whose hashes were deleted have
    no hash, and an empty hash is not an address, so it never counts as sharing one.

    Args:
        session: The database session.
        ip_hash: The new voter's address hash.
        limit: How many voters per address count normally, voters_per_ip in the config.

    Returns:
        FlagReason.SHARED_IP when the address is full, else None.
    """
    if not ip_hash:
        return None

    stored = await session.scalar(select(func.count()).select_from(Voter).where(Voter.ip_hash == ip_hash)) or 0
    return FlagReason.SHARED_IP if stored >= limit else None


def speed_flag(vote_times: Sequence[datetime]) -> FlagReason | None:
    """Decide whether a voter answered cards faster than a person can read them.

    A voter is flagged when they answered 20 or more cards and the median gap between answers
    is under one second. The median, not the mean, so a few long breaks do not hide fast voting.
    A card is a talk, a question, or a skip alike.

    Args:
        vote_times: When the voter first answered each card, oldest first. A changed answer is
            not a new time, so changing an old vote makes no gap.

    Returns:
        FlagReason.SPEED when the rule holds, else None.
    """
    if len(vote_times) < SPEED_MIN_CARDS:
        return None

    gaps = [(later - earlier).total_seconds() for earlier, later in zip(vote_times, vote_times[1:], strict=False)]
    return FlagReason.SPEED if median(gaps) < SPEED_MAX_MEDIAN_GAP_SECONDS else None


def retention_over(config: VotingConfig, now: datetime) -> bool:
    """Say whether the retention period after closing is over, so address hashes are due to be cleared.

    Args:
        config: The voting config, for closes_at and delete_ip_hashes_after_days.
        now: The current time, with a UTC offset.

    Returns:
        False when closes_at is blank, because voting never ends, else whether the period has passed.
    """
    return config.closes_at is not None and now >= config.closes_at + timedelta(days=config.delete_ip_hashes_after_days)


async def delete_expired_ip_hashes(session: AsyncSession, config: VotingConfig, now: datetime) -> int:
    """Clear every voter's address hash once the retention period after closing is over.

    The privacy note promises this: address hashes are deleted `delete_ip_hashes_after_days`
    days after voting closes. Flags, votes, and voters stay. Nothing is deleted when
    `closes_at` is blank, because voting never ends. The health check calls this every minute once
    the period is over, so a run with nothing to clear sends no UPDATE. The caller commits.

    Args:
        session: The database session.
        config: The voting config, for closes_at and delete_ip_hashes_after_days.
        now: The current time, with a UTC offset.

    Returns:
        The number of hashes cleared.
    """
    if not retention_over(config, now):
        return 0

    # Count first, so a run with nothing to clear sends no UPDATE.
    has_hash = Voter.ip_hash.is_not(None)
    cleared = await session.scalar(select(func.count()).select_from(Voter).where(has_hash)) or 0
    if cleared == 0:
        return 0

    await session.execute(update(Voter).where(has_hash).values(ip_hash=None))
    logger.info("cleared %d address hashes after voting closed", cleared)
    return cleared
