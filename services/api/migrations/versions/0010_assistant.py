"""Builder assistant threads and proposals (spec/builder-assistant, ADR-0021).

Revision ID: 0010
Revises: 0009
Create Date: 2026-11-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _base() -> list[sa.Column]:
    return [
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "workspace_id",
            sa.Uuid(),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    ]


def upgrade() -> None:
    op.create_table(
        "assistant_threads",
        *_base(),
        sa.Column(
            "agent_id", sa.Uuid(), sa.ForeignKey("agents.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("state", sa.String(20), nullable=False),
        sa.Column("messages", JSONB(), nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("agent_id", "user_id"),
    )
    op.create_table(
        "assistant_proposals",
        *_base(),
        sa.Column(
            "thread_id",
            sa.Uuid(),
            sa.ForeignKey("assistant_threads.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("base_revision", sa.Integer(), nullable=False),
        sa.Column("ops", JSONB(), nullable=False),
        sa.Column("spec", JSONB(), nullable=False),
        sa.Column("issues", JSONB(), nullable=False),
        sa.Column("summary", JSONB(), nullable=False),
        sa.Column("drafted_tools", JSONB(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("accepted_revision", sa.Integer(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("assistant_proposals")
    op.drop_table("assistant_threads")
