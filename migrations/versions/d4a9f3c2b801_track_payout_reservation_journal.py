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
    with op.batch_alter_table("payout_transfers") as batch_op:
        batch_op.add_column(
            sa.Column("reservation_journal_transaction_id", sa.Integer(), nullable=True)
        )
        batch_op.create_foreign_key(
            "fk_payout_transfers_reservation_journal",
            "journal_transactions",
            ["reservation_journal_transaction_id"],
            ["id"],
            ondelete="RESTRICT",
        )


def downgrade() -> None:
    with op.batch_alter_table("payout_transfers") as batch_op:
        batch_op.drop_constraint(
            "fk_payout_transfers_reservation_journal",
            type_="foreignkey",
        )
        batch_op.drop_column("reservation_journal_transaction_id")
