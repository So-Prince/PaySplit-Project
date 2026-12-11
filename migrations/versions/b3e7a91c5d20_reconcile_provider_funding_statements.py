"""Persist provider funding statement reconciliation results.

Revision ID: b3e7a91c5d20
Revises: a6d4e9c1b702
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b3e7a91c5d20"
down_revision: Union[str, Sequence[str], None] = "a6d4e9c1b702"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "provider_funding_statements",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("provider", sa.String(length=100), nullable=False),
        sa.Column("statement_reference", sa.String(length=150), nullable=False),
        sa.Column("currency_code", sa.String(length=3), nullable=False),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column("line_count", sa.Integer(), nullable=False),
        sa.Column("matched_count", sa.Integer(), nullable=False),
        sa.Column("pending_count", sa.Integer(), nullable=False),
        sa.Column("unmatched_count", sa.Integer(), nullable=False),
        sa.Column("mismatch_count", sa.Integer(), nullable=False),
        sa.Column("duplicate_count", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "completed",
                "needs_review",
                name="provider_funding_reconciliation_status",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "length(currency_code) = 3",
            name="ck_provider_funding_statements_currency_length",
        ),
        sa.CheckConstraint(
            "line_count >= 0",
            name="ck_provider_funding_statements_line_count",
        ),
        sa.CheckConstraint("matched_count >= 0", name="ck_provider_funding_statements_matched_count"),
        sa.CheckConstraint("pending_count >= 0", name="ck_provider_funding_statements_pending_count"),
        sa.CheckConstraint("unmatched_count >= 0", name="ck_provider_funding_statements_unmatched_count"),
        sa.CheckConstraint("mismatch_count >= 0", name="ck_provider_funding_statements_mismatch_count"),
        sa.CheckConstraint("duplicate_count >= 0", name="ck_provider_funding_statements_duplicate_count"),
        sa.UniqueConstraint(
            "provider",
            "statement_reference",
            name="uq_provider_funding_statements_provider_reference",
        ),
    )
    op.create_index(
        "ix_provider_funding_statements_provider_created",
        "provider_funding_statements",
        ["provider", "created_at"],
    )

    op.create_table(
        "provider_funding_statement_lines",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("statement_id", sa.Integer(), nullable=False),
        sa.Column("provider", sa.String(length=100), nullable=False),
        sa.Column("provider_entry_reference", sa.String(length=150), nullable=False),
        sa.Column("direction", sa.String(length=10), nullable=False),
        sa.Column("settlement_status", sa.String(length=20), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency_code", sa.String(length=3), nullable=False),
        sa.Column("funding_transfer_id", sa.Integer(), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "matched",
                "pending",
                "unmatched",
                "mismatch",
                "duplicate",
                name="provider_funding_statement_line_status",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("discrepancy_code", sa.String(length=50), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "amount_minor > 0",
            name="ck_provider_funding_statement_line_amount",
        ),
        sa.CheckConstraint(
            "direction IN ('debit', 'credit')",
            name="ck_provider_funding_statement_line_direction",
        ),
        sa.CheckConstraint(
            "settlement_status IN ('pending', 'settled')",
            name="ck_provider_funding_statement_line_settlement_status",
        ),
        sa.CheckConstraint(
            "length(currency_code) = 3",
            name="ck_provider_funding_statement_line_currency",
        ),
        sa.ForeignKeyConstraint(
            ["statement_id"],
            ["provider_funding_statements.id"],
            name="fk_provider_funding_statement_lines_statement",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["funding_transfer_id"],
            ["provider_funding_transfers.id"],
            name="fk_provider_funding_statement_lines_transfer",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "statement_id",
            "provider_entry_reference",
            name="uq_provider_funding_statement_lines_entry",
        ),
    )
    op.create_index(
        "ix_provider_funding_statement_lines_provider_reference",
        "provider_funding_statement_lines",
        ["provider", "provider_entry_reference"],
    )
    op.create_index(
        "ix_provider_funding_statement_lines_status",
        "provider_funding_statement_lines",
        ["status", "created_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_provider_funding_statement_lines_status",
        table_name="provider_funding_statement_lines",
    )
    op.drop_index(
        "ix_provider_funding_statement_lines_provider_reference",
        table_name="provider_funding_statement_lines",
    )
    op.drop_table("provider_funding_statement_lines")
    op.drop_index(
        "ix_provider_funding_statements_provider_created",
        table_name="provider_funding_statements",
    )
    op.drop_table("provider_funding_statements")
