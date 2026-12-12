"""Add single-use administrator password reset tokens.

Revision ID: 4c8e2a6b1d90
Revises: 2f7a9c1d4e60
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "4c8e2a6b1d90"
down_revision: Union[str, Sequence[str], None] = "2f7a9c1d4e60"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "admin_password_reset_tokens",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("admin_id", sa.Integer(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["admin_id"], ["admin_users.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("token_hash", name="uq_admin_password_reset_tokens_hash"),
    )
    op.create_index("ix_admin_password_reset_admin_created", "admin_password_reset_tokens", ["admin_id", "created_at"])
    op.create_index("ix_admin_password_reset_expiry", "admin_password_reset_tokens", ["expires_at"])


def downgrade() -> None:
    op.drop_index("ix_admin_password_reset_expiry", table_name="admin_password_reset_tokens")
    op.drop_index("ix_admin_password_reset_admin_created", table_name="admin_password_reset_tokens")
    op.drop_table("admin_password_reset_tokens")
