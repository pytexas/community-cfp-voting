"""Tables for voters and their votes."""

from datetime import datetime  # noqa: TC003  (SQLAlchemy reads Mapped[datetime] at runtime)
from enum import StrEnum

from sqlalchemy import JSON, Enum, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from cfp_voting.database import Base, UtcDateTime


class CardKind(StrEnum):
    """The two kinds of card in a deck."""

    TALK = "talk"
    QUESTION = "question"


class VoteValue(StrEnum):
    """What a voter chose. Questions use YES, NO, and SUPER; talks use all four."""

    YES = "yes"
    NO = "no"
    SUPER = "super"
    SKIP = "skip"


class FlagReason(StrEnum):
    """Why a voter was flagged."""

    SHARED_IP = "shared_ip"
    SPEED = "speed"


def enum_values(enum_class: type[StrEnum]) -> list[str]:
    """List an enum's values, so the database stores "yes" and not "YES".

    Args:
        enum_class: The enum to list.

    Returns:
        The member values in definition order.
    """
    return [member.value for member in enum_class]


class Voter(Base):
    """One voter, known only by the hash of a random token.

    Attributes:
        id: The row ID.
        token_hash: The SHA-256 of the cookie token. The token itself is never stored.
        ip_hash: The keyed hash of the voter's address, or None once deleted.
        flag_reason: Why the voter is flagged, or None.
        card_order: The talk codes in the order this voter sees them, set once at Start.
        position: An index into card_order.
        created_at: When the voter started.
        last_seen_at: When the voter last made a request that counts.
    """

    __tablename__ = "voters"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    ip_hash: Mapped[str | None] = mapped_column(String(64), index=True, default=None)
    flag_reason: Mapped[FlagReason | None] = mapped_column(
        Enum(FlagReason, native_enum=False, length=16, values_callable=enum_values), default=None
    )
    card_order: Mapped[list[str]] = mapped_column(JSON)
    position: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime)
    last_seen_at: Mapped[datetime] = mapped_column(UtcDateTime)


class Vote(Base):
    """One voter's answer to one card.

    Attributes:
        id: The row ID.
        voter_id: The voter who answered.
        card_kind: Whether the card is a talk or a question.
        card_id: The talk code or the question ID.
        value: The answer.
        created_at: When the voter first answered the card.
        updated_at: When the answer last changed.
    """

    __tablename__ = "votes"
    __table_args__ = (UniqueConstraint("voter_id", "card_kind", "card_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    voter_id: Mapped[int] = mapped_column(ForeignKey("voters.id"))
    card_kind: Mapped[CardKind] = mapped_column(
        Enum(CardKind, native_enum=False, length=16, values_callable=enum_values)
    )
    card_id: Mapped[str] = mapped_column(String(255))
    value: Mapped[VoteValue] = mapped_column(Enum(VoteValue, native_enum=False, length=16, values_callable=enum_values))
    created_at: Mapped[datetime] = mapped_column(UtcDateTime)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime)
