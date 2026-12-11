"""Merge Ninja hosted KYC and shared rate-limit migration heads.

Revision ID: b8e2c6d4a901
Revises: a7d9e2c4f610, a91d7c4e2b60
"""
from typing import Sequence, Union

revision: str = "b8e2c6d4a901"
down_revision: Union[str, Sequence[str], None] = (
    "a7d9e2c4f610",
    "a91d7c4e2b60",
)
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
