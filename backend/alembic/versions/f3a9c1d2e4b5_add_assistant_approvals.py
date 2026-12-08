"""add assistant approvals

Revision ID: f3a9c1d2e4b5
Revises: d5b2c3e4f6a7
Create Date: 2026-12-08 20:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f3a9c1d2e4b5"
down_revision: str | Sequence[str] | None = "d5b2c3e4f6a7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the server-owned assistant approval table."""
    op.create_table(
        "assistant_approvals",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("ticket_id", sa.Integer(), nullable=False),
        sa.Column("comment_body", sa.String(length=1000), nullable=False),
        sa.Column("comment_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "status",
            sa.String(length=20),
            nullable=False,
            server_default="pending",
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("comment_id", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["ticket_id"], ["tickets.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["comment_id"], ["comments.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("assistant_approvals", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_assistant_approvals_token_hash"),
            ["token_hash"],
            unique=True,
        )
        batch_op.create_index(
            batch_op.f("ix_assistant_approvals_user_id"), ["user_id"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_assistant_approvals_ticket_id"),
            ["ticket_id"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_assistant_approvals_status"), ["status"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_assistant_approvals_expires_at"),
            ["expires_at"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_assistant_approvals_comment_id"),
            ["comment_id"],
            unique=True,
        )


def downgrade() -> None:
    """Drop the assistant approval table and its indexes."""
    with op.batch_alter_table("assistant_approvals", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_assistant_approvals_comment_id"))
        batch_op.drop_index(batch_op.f("ix_assistant_approvals_expires_at"))
        batch_op.drop_index(batch_op.f("ix_assistant_approvals_status"))
        batch_op.drop_index(batch_op.f("ix_assistant_approvals_ticket_id"))
        batch_op.drop_index(batch_op.f("ix_assistant_approvals_user_id"))
        batch_op.drop_index(batch_op.f("ix_assistant_approvals_token_hash"))

    op.drop_table("assistant_approvals")
