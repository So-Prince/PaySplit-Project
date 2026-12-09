"""Record externally confirmed provider funding movements.

Revision ID: a6d4e9c1b702
Revises: f31a8b2c9d10
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a6d4e9c1b702"
down_revision: Union[str, Sequence[str], None] = "f31a8b2c9d10"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "provider_funding_transfers",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("source_provider", sa.String(length=100), nullable=False),
        sa.Column("destination_provider", sa.String(length=100), nullable=False),
        sa.Column("source_provider_reference", sa.String(length=150), nullable=False),
        sa.Column("destination_provider_reference", sa.String(length=150), nullable=True),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency_code", sa.String(length=3), nullable=False),
        sa.Column("journal_transaction_id", sa.Integer(), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("amount_minor > 0", name="ck_provider_funding_amount_positive"),
        sa.CheckConstraint("length(currency_code) = 3", name="ck_provider_funding_currency_length"),
        sa.CheckConstraint("source_provider <> destination_provider", name="ck_provider_funding_distinct_providers"),
        sa.ForeignKeyConstraint(
            ["journal_transaction_id"],
            ["journal_transactions.id"],
            name="fk_provider_funding_journal",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("idempotency_key", name="uq_provider_funding_transfers_idempotency"),
        sa.UniqueConstraint(
            "source_provider",
            "source_provider_reference",
            name="uq_provider_funding_transfers_source_reference",
        ),
        sa.UniqueConstraint(
            "destination_provider",
            "destination_provider_reference",
            name="uq_provider_funding_transfers_destination_reference",
        ),
        sa.UniqueConstraint("journal_transaction_id", name="uq_provider_funding_transfers_journal"),
    )


def downgrade() -> None:
    op.drop_table("provider_funding_transfers")
