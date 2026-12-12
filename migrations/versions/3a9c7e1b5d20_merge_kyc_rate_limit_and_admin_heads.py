"""Merge existing KYC/rate-limit and administrator migration heads.

Revision ID: 3a9c7e1b5d20
Revises: b8e2c6d4a901, f3c8a91d2e70
"""
from typing import Sequence, Union

revision: str = "3a9c7e1b5d20"
down_revision: Union[str, Sequence[str], None] = (
    "b8e2c6d4a901",
    "f3c8a91d2e70",
)
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
