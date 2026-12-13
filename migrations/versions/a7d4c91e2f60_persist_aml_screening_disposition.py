"""Persist AML screening disposition independently from KYC status.

Revision ID: a7d4c91e2f60
Revises: 3a9c7e1b5d20
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "a7d4c91e2f60"
down_revision: Union[str, Sequence[str], None] = (
    "3a9c7e1b5d20",
    "4c8e2a6b1d90",
)
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "verification_records",
        sa.Column(
            "aml_status",
            sa.String(length=30),
            nullable=False,
            server_default="not_tested",
        ),
    )


def downgrade() -> None:
    op.drop_column("verification_records", "aml_status")
