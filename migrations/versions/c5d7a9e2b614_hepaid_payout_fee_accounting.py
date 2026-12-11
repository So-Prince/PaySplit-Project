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
    with op.batch_alter_table("payout_transfers") as batch:
        batch.add_column(
            sa.Column(
                "provider_fee_minor", sa.BigInteger(),
                nullable=False, server_default="0",
            )
        )
        batch.add_column(
            sa.Column("provider_fee_journal_transaction_id", sa.Integer(), nullable=True)
        )
        batch.create_foreign_key(
            "fk_payout_transfers_provider_fee_journal_transaction_id",
            "journal_transactions",
            ["provider_fee_journal_transaction_id"],
            ["id"],
            ondelete="RESTRICT",
        )
        batch.create_check_constraint(
            "ck_payout_transfers_provider_fee_nonnegative",
            "provider_fee_minor >= 0",
        )

    with op.batch_alter_table("ledger_accounts") as batch:
        batch.drop_constraint("ledger_account_type", type_="check")
        batch.create_check_constraint(
            "ledger_account_type",
            f"account_type IN ({NEW_LEDGER_TYPES})",
        )


def downgrade() -> None:
    with op.batch_alter_table("ledger_accounts") as batch:
        batch.drop_constraint("ledger_account_type", type_="check")
        batch.create_check_constraint(
            "ledger_account_type",
            f"account_type IN ({OLD_LEDGER_TYPES})",
        )

    with op.batch_alter_table("payout_transfers") as batch:
        batch.drop_constraint(
            "ck_payout_transfers_provider_fee_nonnegative", type_="check"
        )
        batch.drop_constraint(
            "fk_payout_transfers_provider_fee_journal_transaction_id",
            type_="foreignkey",
        )
        batch.drop_column("provider_fee_journal_transaction_id")
        batch.drop_column("provider_fee_minor")
