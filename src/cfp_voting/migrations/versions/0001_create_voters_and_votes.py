"""Create voters and votes

Revision ID: 0001
Revises:
Create Date: 2026-12-16 18:41:46
"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the voters and votes tables."""
    op.create_table(
        "voters",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("ip_hash", sa.String(length=64), nullable=True),
        sa.Column(
            "flag_reason",
            sa.Enum("shared_ip", "speed", name="flagreason", native_enum=False, length=16),
            nullable=True,
        ),
        sa.Column("card_order", sa.JSON(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash"),
    )
    op.create_index(op.f("ix_voters_ip_hash"), "voters", ["ip_hash"], unique=False)
    op.create_table(
        "votes",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("voter_id", sa.Integer(), nullable=False),
        sa.Column(
            "card_kind", sa.Enum("talk", "question", name="cardkind", native_enum=False, length=16), nullable=False
        ),
        sa.Column("card_id", sa.String(length=255), nullable=False),
        sa.Column(
            "value",
            sa.Enum("yes", "no", "super", "skip", name="votevalue", native_enum=False, length=16),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["voter_id"], ["voters.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("voter_id", "card_kind", "card_id"),
    )


def downgrade() -> None:
    """Drop the voters and votes tables."""
    op.drop_table("votes")
    op.drop_index(op.f("ix_voters_ip_hash"), table_name="voters")
    op.drop_table("voters")
