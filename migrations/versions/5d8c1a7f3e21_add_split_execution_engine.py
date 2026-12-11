"""Add split execution engine.

Revision ID: 5d8c1a7f3e21
Revises: 4c8f2a91d6b3
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "5d8c1a7f3e21"
down_revision: Union[str, Sequence[str], None] = "4c8f2a91d6b3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # "needs_review" has 12 characters. The original column
    # definition allowed only 11.
    op.alter_column(
        "incoming_payment_events",
        "processing_status",
        existing_type=sa.String(length=11),
        type_=sa.String(length=12),
        existing_nullable=False,
    )

    op.create_table(
        "split_executions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("salary_account_id", sa.Integer(), nullable=False),
        sa.Column(
            "salary_receipt_transaction_id",
            sa.Integer(),
            nullable=False,
        ),
        sa.Column("execution_type", sa.String(length=9), nullable=False),
        sa.Column("status", sa.String(length=19), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("currency_code", sa.String(length=3), nullable=False),
        sa.Column("original_salary_minor", sa.BigInteger(), nullable=False),
        sa.Column("available_minor", sa.BigInteger(), nullable=False),
        sa.Column("allocated_minor", sa.BigInteger(), nullable=False),
        sa.Column("remaining_minor", sa.BigInteger(), nullable=False),
        sa.Column(
            "initiated_at",
            sa.DateTime(timezone=True),
            nullable=False,
        ),
        sa.Column(
            "completed_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
        ),

        sa.CheckConstraint(
            "execution_type IN ('automatic', 'manual')",
            name="split_execution_type",
        ),
        sa.CheckConstraint(
            """
            status IN (
                'pending',
                'successful',
                'partially_completed',
                'failed'
            )
            """,
            name="split_execution_status",
        ),
        sa.CheckConstraint(
            "length(currency_code) = 3",
            name="ck_split_executions_currency_length",
        ),
        sa.CheckConstraint(
            "original_salary_minor > 0",
            name="ck_split_executions_original_salary_positive",
        ),
        sa.CheckConstraint(
            "available_minor >= 0",
            name="ck_split_executions_available_nonnegative",
        ),
        sa.CheckConstraint(
            "allocated_minor >= 0",
            name="ck_split_executions_allocated_nonnegative",
        ),
        sa.CheckConstraint(
            "remaining_minor >= 0",
            name="ck_split_executions_remaining_nonnegative",
        ),
        sa.CheckConstraint(
            "allocated_minor + remaining_minor = available_minor",
            name="ck_split_executions_amounts_reconcile",
        ),

        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_split_executions_user_id_users",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["salary_account_id", "user_id"],
            ["salary_accounts.id", "salary_accounts.user_id"],
            name="fk_split_executions_salary_account_owner",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["salary_receipt_transaction_id"],
            ["journal_transactions.id"],
            name="fk_split_executions_salary_receipt",
            ondelete="RESTRICT",
        ),

        sa.UniqueConstraint(
            "salary_receipt_transaction_id",
            "execution_type",
            name="uq_split_executions_receipt_type",
        ),
        sa.UniqueConstraint(
            "user_id",
            "idempotency_key",
            name="uq_split_executions_user_idempotency",
        ),
    )

    op.create_index(
        "ix_split_executions_user_created",
        "split_executions",
        ["user_id", "created_at"],
    )

    op.create_index(
        "ix_split_executions_salary_receipt",
        "split_executions",
        ["salary_receipt_transaction_id"],
    )

    op.create_index(
        "ix_split_executions_status_created",
        "split_executions",
        ["status", "created_at"],
    )

    op.create_table(
        "split_allocations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("split_execution_id", sa.Integer(), nullable=False),
        sa.Column("split_rule_id", sa.Integer(), nullable=True),
        sa.Column("rule_name_snapshot", sa.String(length=100), nullable=False),
        sa.Column(
            "allocation_type_snapshot",
            sa.String(length=20),
            nullable=False,
        ),
        sa.Column(
            "allocation_value_snapshot",
            sa.Numeric(18, 4),
            nullable=False,
        ),
        sa.Column("priority_snapshot", sa.Integer(), nullable=False),
        sa.Column("destination_type", sa.String(length=20), nullable=False),
        sa.Column(
            "destination_id_snapshot",
            sa.Integer(),
            nullable=False,
        ),
        sa.Column(
            "destination_name_snapshot",
            sa.String(length=150),
            nullable=False,
        ),
        sa.Column(
            "destination_category_snapshot",
            sa.String(length=100),
            nullable=True,
        ),
        sa.Column("requested_minor", sa.BigInteger(), nullable=False),
        sa.Column("available_minor", sa.BigInteger(), nullable=False),
        sa.Column("allocated_minor", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(length=9), nullable=False),
        sa.Column("skip_reason", sa.String(length=200), nullable=True),
        sa.Column(
            "journal_transaction_id",
            sa.Integer(),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
        ),

        sa.CheckConstraint(
            "allocation_type_snapshot IN ('fixed', 'percentage')",
            name="ck_split_allocations_allocation_type",
        ),
        sa.CheckConstraint(
            "status IN ('allocated', 'skipped', 'pending', 'failed')",
            name="split_allocation_status",
        ),
        sa.CheckConstraint(
            "requested_minor >= 0",
            name="ck_split_allocations_requested_nonnegative",
        ),
        sa.CheckConstraint(
            "available_minor >= 0",
            name="ck_split_allocations_available_nonnegative",
        ),
        sa.CheckConstraint(
            "allocated_minor >= 0",
            name="ck_split_allocations_allocated_nonnegative",
        ),
        sa.CheckConstraint(
            "length(destination_type) > 0",
            name="ck_split_allocations_destination_type",
        ),
        sa.CheckConstraint(
            "priority_snapshot BETWEEN 1 AND 10",
            name="ck_split_allocations_priority_range",
        ),

        sa.ForeignKeyConstraint(
            ["split_execution_id"],
            ["split_executions.id"],
            name="fk_split_allocations_execution",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["split_rule_id"],
            ["split_rules.id"],
            name="fk_split_allocations_rule",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["journal_transaction_id"],
            ["journal_transactions.id"],
            name="fk_split_allocations_journal_transaction",
            ondelete="RESTRICT",
        ),

        sa.UniqueConstraint(
            "split_execution_id",
            "split_rule_id",
            name="uq_split_allocations_execution_rule",
        ),
    )

    op.create_index(
        "ix_split_allocations_execution",
        "split_allocations",
        ["split_execution_id"],
    )

    op.create_index(
        "ix_split_allocations_rule",
        "split_allocations",
        ["split_rule_id"],
    )

    op.create_index(
        "ix_split_allocations_status",
        "split_allocations",
        ["status"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_split_allocations_status",
        table_name="split_allocations",
    )
    op.drop_index(
        "ix_split_allocations_rule",
        table_name="split_allocations",
    )
    op.drop_index(
        "ix_split_allocations_execution",
        table_name="split_allocations",
    )

    op.drop_table("split_allocations")

    op.drop_index(
        "ix_split_executions_status_created",
        table_name="split_executions",
    )
    op.drop_index(
        "ix_split_executions_salary_receipt",
        table_name="split_executions",
    )
    op.drop_index(
        "ix_split_executions_user_created",
        table_name="split_executions",
    )

    op.drop_table("split_executions")

