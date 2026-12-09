"""Track the salary reservation journal separately from payout settlement.

Revision ID: d4a9f3c2b801
Revises: c9d7e2f4a610
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d4a9f3c2b801"
down_revision: Union[str, Sequence[str], None] = "c9d7e2f4a610"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "payout_transfers",
        sa.Column("reservation_journal_transaction_id", sa.Integer(), nullable=True),
    )
    op.create_foreign_key(
        "fk_payout_transfers_reservation_journal",
        "payout_transfers",
        "journal_transactions",
        ["reservation_journal_transaction_id"],
        ["id"],
        ondelete="RESTRICT",
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_payout_transfers_reservation_journal",
        "payout_transfers",
        type_="foreignkey",
    )
    op.drop_column("payout_transfers", "reservation_journal_transaction_id")
