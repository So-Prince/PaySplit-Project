"""Add Ninja hosted KYC correlation and webhook idempotency fields.

Revision ID: a7d9e2c4f610
Revises: f3c8a91d2e70
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "a7d9e2c4f610"
down_revision: Union[str, Sequence[str], None] = "f3c8a91d2e70"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "verification_records",
        sa.Column("provider_customer_reference", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "verification_records",
        sa.Column("provider_event_id", sa.String(length=128), nullable=True),
    )
    op.create_index(
        "uq_verification_records_provider_event",
        "verification_records",
        ["provider_event_id"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index(
        "uq_verification_records_provider_event",
        table_name="verification_records",
    )
    op.drop_column("verification_records", "provider_event_id")
    op.drop_column("verification_records", "provider_customer_reference")
