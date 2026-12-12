"""Add user notification preferences for optional transactional emails.

Revision ID: 2f7a9c1d4e60
Revises: f3c8a91d2e70
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "2f7a9c1d4e60"
down_revision: Union[str, Sequence[str], None] = "3a9c7e1b5d20"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "notification_preferences",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column(
            "salary_received_email_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
        sa.Column(
            "successful_disbursement_email_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
        sa.Column(
            "monthly_split_summary_email_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("user_id", name="uq_notification_preferences_user"),
    )


def downgrade() -> None:
    op.drop_table("notification_preferences")
