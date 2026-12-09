"""add provisioning reconciliation flag

Revision ID: a7d91c4e2b60
Revises: 83c8c69ba330
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a7d91c4e2b60"
down_revision: Union[str, Sequence[str], None] = "83c8c69ba330"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "salary_provisioning_requests",
        sa.Column(
            "requires_reconciliation",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column(
        "salary_provisioning_requests",
        "requires_reconciliation",
    )