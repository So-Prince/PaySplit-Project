"""Merge HePaid fee-accounting and product-metrics migration heads.

Revision ID: e6a2b4c8d019
Revises: c5d7a9e2b614, d1a6b9c4e210
"""
from typing import Sequence, Union

revision: str = "e6a2b4c8d019"
down_revision: Union[str, Sequence[str], None] = (
    "c5d7a9e2b614",
    "d1a6b9c4e210",
)
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
