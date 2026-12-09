"""Add PII-minimised product events for PRD success metrics.

Revision ID: d1a6b9c4e210
Revises: b3e7a91c5d20
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d1a6b9c4e210"
down_revision: Union[str, Sequence[str], None] = "b3e7a91c5d20"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "product_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("event_key", sa.String(length=64), nullable=False),
        sa.Column("event_name", sa.String(length=80), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("entity_type", sa.String(length=50), nullable=True),
        sa.Column("entity_id", sa.String(length=100), nullable=True),
        sa.Column("properties", sa.JSON(), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"],
            name="fk_product_events_user_id_users",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("event_key", name="uq_product_events_event_key"),
    )
    op.create_index(
        "ix_product_events_name_occurred",
        "product_events",
        ["event_name", "occurred_at"],
    )
    op.create_index(
        "ix_product_events_user_occurred",
        "product_events",
        ["user_id", "occurred_at"],
    )
    op.create_index(
        "ix_product_events_entity",
        "product_events",
        ["entity_type", "entity_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_product_events_entity", table_name="product_events")
    op.drop_index("ix_product_events_user_occurred", table_name="product_events")
    op.drop_index("ix_product_events_name_occurred", table_name="product_events")
    op.drop_table("product_events")
