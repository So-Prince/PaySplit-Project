"""add verified incoming payment event records

Revision ID: 4c8f2a91d6b3
Revises: c7a91e4b2d60
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "4c8f2a91d6b3"
down_revision: Union[str, Sequence[str], None] = "c7a91e4b2d60"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "incoming_payment_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("provider_name", sa.String(length=100), nullable=False),
        sa.Column("event_reference", sa.String(length=150), nullable=False),
        sa.Column("event_type", sa.String(length=100), nullable=False),
        sa.Column("payment_reference", sa.String(length=150), nullable=False),
        sa.Column("account_reference", sa.String(length=150), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency_code", sa.String(length=3), nullable=False),
        sa.Column("settlement_status", sa.String(length=7), nullable=False),
        sa.Column("payment_category", sa.String(length=7), nullable=False),
        sa.Column("processing_status", sa.String(length=11), nullable=False),
        sa.Column("salary_account_id", sa.Integer(), nullable=True),
        sa.Column("journal_transaction_id", sa.Integer(), nullable=True),
        sa.Column("payload_sha256", sa.String(length=64), nullable=False),
        sa.Column("processing_error", sa.String(length=300), nullable=True),
        sa.Column("settled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("amount_minor > 0", name="ck_incoming_payment_amount_positive"),
        sa.CheckConstraint("length(currency_code) = 3", name="ck_incoming_payment_currency_length"),
        sa.CheckConstraint("settlement_status IN ('pending', 'settled', 'failed')", name="payment_settlement_status"),
        sa.CheckConstraint("payment_category IN ('salary', 'other', 'unknown')", name="payment_category"),
        sa.CheckConstraint("processing_status IN ('received', 'posted', 'ignored', 'needs_review', 'duplicate')", name="payment_event_status"),
        sa.ForeignKeyConstraint(["salary_account_id"], ["salary_accounts.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["journal_transaction_id"], ["journal_transactions.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("provider_name", "event_reference", name="uq_incoming_payment_provider_event"),
    )
    op.create_index(
        "ix_incoming_payment_provider_reference",
        "incoming_payment_events",
        ["provider_name", "payment_reference"],
    )
    op.create_index(
        "ix_incoming_payment_status_received",
        "incoming_payment_events",
        ["processing_status", "received_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_incoming_payment_status_received", table_name="incoming_payment_events")
    op.drop_index("ix_incoming_payment_provider_reference", table_name="incoming_payment_events")
    op.drop_table("incoming_payment_events")
