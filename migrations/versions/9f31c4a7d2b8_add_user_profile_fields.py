"""Add user profile fields.

Revision ID: 9f31c4a7d2b8
Revises: 62bc8250102d
Create Date: 2026-12-09
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "9f31c4a7d2b8"
down_revision: Union[str, Sequence[str], None] = "62bc8250102d"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Nullable columns preserve compatibility with accounts created before
    # first/last name and profile setup were introduced.
    op.add_column("users", sa.Column("first_name", sa.String(length=100), nullable=True))
    op.add_column("users", sa.Column("last_name", sa.String(length=100), nullable=True))
    op.add_column("users", sa.Column("country_code", sa.String(length=2), nullable=True))
    op.add_column("users", sa.Column("phone_number", sa.String(length=20), nullable=True))
    op.add_column("users", sa.Column("profile_completed_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "profile_completed_at")
    op.drop_column("users", "phone_number")
    op.drop_column("users", "country_code")
    op.drop_column("users", "last_name")
    op.drop_column("users", "first_name")
