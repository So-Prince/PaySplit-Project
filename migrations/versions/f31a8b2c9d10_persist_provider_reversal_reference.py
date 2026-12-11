"""Persist authoritative provider reversal references.

Revision ID: f31a8b2c9d10
Revises: e2b6c8d4a901
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f31a8b2c9d10"
down_revision: Union[str, Sequence[str], None] = "e2b6c8d4a901"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("payout_transfers") as batch_op:
        batch_op.add_column(
            sa.Column("provider_reversal_reference", sa.String(length=150), nullable=True)
        )
        batch_op.create_unique_constraint(
            "uq_payout_transfers_provider_reversal_reference",
            ["provider", "provider_reversal_reference"],
        )


def downgrade() -> None:
    with op.batch_alter_table("payout_transfers") as batch_op:
        batch_op.drop_constraint(
            "uq_payout_transfers_provider_reversal_reference",
            type_="unique",
        )
        batch_op.drop_column("provider_reversal_reference")
