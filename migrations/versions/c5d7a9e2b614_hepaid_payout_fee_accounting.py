"""Add HePaid payout fee accounting fields and fee-expense ledger type.

Revision ID: c5d7a9e2b614
Revises: f31a8b2c9d10
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "c5d7a9e2b614"
down_revision: Union[str, Sequence[str], None] = "f31a8b2c9d10"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OLD_LEDGER_TYPES = (
    "'customer_salary', 'customer_wallet', 'settlement_cash', "
    "'provider_clearing', 'beneficiary_payable', 'platform_fee_revenue', 'suspense'"
)
NEW_LEDGER_TYPES = (
    "'customer_salary', 'customer_wallet', 'settlement_cash', "
    "'provider_clearing', 'beneficiary_payable', 'platform_fee_revenue', "
    "'provider_fee_expense', 'suspense'"
)


def upgrade() -> None:
    op.add_column(
        "payout_transfers",
        sa.Column("provider_fee_minor", sa.BigInteger(), nullable=False, server_default="0"),
    )
    op.add_column(
        "payout_transfers",
        sa.Column("provider_fee_journal_transaction_id", sa.Integer(), nullable=True),
    )
    op.create_foreign_key(
        "fk_payout_transfers_provider_fee_journal_transaction_id",
        "payout_transfers",
        "journal_transactions",
        ["provider_fee_journal_transaction_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_check_constraint(
        "ck_payout_transfers_provider_fee_nonnegative",
        "payout_transfers",
        "provider_fee_minor >= 0",
    )
    op.drop_constraint("ledger_account_type", "ledger_accounts", type_="check")
    op.create_check_constraint(
        "ledger_account_type",
        "ledger_accounts",
        f"account_type IN ({NEW_LEDGER_TYPES})",
    )


def downgrade() -> None:
    op.drop_constraint("ledger_account_type", "ledger_accounts", type_="check")
    op.create_check_constraint(
        "ledger_account_type",
        "ledger_accounts",
        f"account_type IN ({OLD_LEDGER_TYPES})",
    )
    op.drop_constraint(
        "ck_payout_transfers_provider_fee_nonnegative",
        "payout_transfers",
        type_="check",
    )
    op.drop_constraint(
        "fk_payout_transfers_provider_fee_journal_transaction_id",
        "payout_transfers",
        type_="foreignkey",
    )
    op.drop_column("payout_transfers", "provider_fee_journal_transaction_id")
    op.drop_column("payout_transfers", "provider_fee_minor")
