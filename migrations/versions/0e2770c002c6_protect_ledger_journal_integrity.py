"""protect ledger journal integrity

Revision ID: 0e2770c002c6
Revises: 73ec15ef8954
Create Date: 2026-12-09 14:59:55.366488

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0e2770c002c6'
down_revision: Union[str, Sequence[str], None] = '73ec15ef8954'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    pass


def downgrade() -> None:
    """Downgrade schema."""
    pass
