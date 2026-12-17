"""Create talk groups

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-17 09:30:00
"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the talk_groups and talk_group_members tables."""
    op.create_table(
        "talk_groups",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "talk_group_members",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("group_id", sa.Integer(), nullable=False),
        sa.Column("talk_code", sa.String(length=255), nullable=False),
        sa.ForeignKeyConstraint(["group_id"], ["talk_groups.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("talk_code"),
    )


def downgrade() -> None:
    """Drop the talk_group_members and talk_groups tables."""
    op.drop_table("talk_group_members")
    op.drop_table("talk_groups")
