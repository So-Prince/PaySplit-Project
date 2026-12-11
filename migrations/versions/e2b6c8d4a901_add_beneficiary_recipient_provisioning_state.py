"""Track Paystack recipient provisioning attempts safely.

Revision ID: e2b6c8d4a901
Revises: d4a9f3c2b801
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "e2b6c8d4a901"
down_revision: Union[str, Sequence[str], None] = "d4a9f3c2b801"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("beneficiaries") as batch_op:
        batch_op.add_column(
            sa.Column(
                "provider_recipient_status",
                sa.String(length=30),
                nullable=False,
                server_default="not_created",
            )
        )
        batch_op.alter_column(
            "provider_recipient_status",
            server_default=None,
        )
        batch_op.add_column(
            sa.Column(
                "provider_recipient_attempted_at",
                sa.DateTime(timezone=True),
                nullable=True,
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("beneficiaries") as batch_op:
        batch_op.drop_column("provider_recipient_attempted_at")
        batch_op.drop_column("provider_recipient_status")
