"""Add payout lifecycle, provider event and outbox persistence.

Revision ID: c9d7e2f4a610
Revises: b7c4e9a21f63
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c9d7e2f4a610"
down_revision: Union[str, Sequence[str], None] = "b7c4e9a21f63"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("beneficiaries", sa.Column("bank_code", sa.String(length=30), nullable=True))
    op.add_column("beneficiaries", sa.Column("payout_provider", sa.String(length=30), nullable=True))
    op.add_column("beneficiaries", sa.Column("provider_recipient_code", sa.String(length=100), nullable=True))
    op.add_column("beneficiaries", sa.Column("account_verified_at", sa.DateTime(timezone=True), nullable=True))

    op.create_table(
        "payout_transfers",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("split_execution_id", sa.Integer(), nullable=False),
        sa.Column("split_allocation_id", sa.Integer(), nullable=False),
        sa.Column("beneficiary_id", sa.Integer(), nullable=True),
        sa.Column("salary_receipt_transaction_id", sa.Integer(), nullable=False),
        sa.Column("journal_transaction_id", sa.Integer(), nullable=True),
        sa.Column("provider", sa.String(length=30), nullable=False),
        sa.Column("transfer_reference", sa.String(length=100), nullable=False),
        sa.Column("provider_transfer_code", sa.String(length=100), nullable=True),
        sa.Column("provider_recipient_code", sa.String(length=100), nullable=True),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency_code", sa.String(length=3), nullable=False),
        sa.Column("beneficiary_name_snapshot", sa.String(length=150), nullable=False),
        sa.Column("account_name_snapshot", sa.String(length=150), nullable=True),
        sa.Column("bank_name_snapshot", sa.String(length=150), nullable=False),
        sa.Column("bank_code_snapshot", sa.String(length=30), nullable=True),
        sa.Column("account_number_last4_snapshot", sa.String(length=4), nullable=False),
        sa.Column("narration_snapshot", sa.String(length=140), nullable=True),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("failure_code", sa.String(length=100), nullable=True),
        sa.Column("failure_message", sa.String(length=500), nullable=True),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("amount_minor > 0", name="ck_payout_transfers_amount_positive"),
        sa.CheckConstraint("length(currency_code) = 3", name="ck_payout_transfers_currency_length"),
        sa.CheckConstraint(
            "status IN ('created', 'queued', 'processing', 'pending', 'unknown', 'successful', 'failed', 'reversed')",
            name="payout_transfer_status",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name="fk_payout_transfers_user", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["split_execution_id"], ["split_executions.id"], name="fk_payout_transfers_execution", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["split_allocation_id"], ["split_allocations.id"], name="fk_payout_transfers_allocation", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["beneficiary_id"], ["beneficiaries.id"], name="fk_payout_transfers_beneficiary", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["salary_receipt_transaction_id"], ["journal_transactions.id"], name="fk_payout_transfers_salary_receipt", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["journal_transaction_id"], ["journal_transactions.id"], name="fk_payout_transfers_journal", ondelete="RESTRICT"),
        sa.UniqueConstraint("split_allocation_id", name="uq_payout_transfers_allocation"),
        sa.UniqueConstraint("provider", "transfer_reference", name="uq_payout_transfers_provider_reference"),
        sa.UniqueConstraint("provider", "provider_transfer_code", name="uq_payout_transfers_provider_code"),
        sa.UniqueConstraint("provider", "idempotency_key", name="uq_payout_transfers_provider_idempotency"),
    )
    op.create_index("ix_payout_transfers_user_created", "payout_transfers", ["user_id", "created_at"])
    op.create_index("ix_payout_transfers_status_created", "payout_transfers", ["status", "created_at"])
    op.create_index("ix_payout_transfers_provider_status", "payout_transfers", ["provider", "status"])

    op.create_table(
        "payout_attempts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("payout_transfer_id", sa.Integer(), nullable=False),
        sa.Column("provider", sa.String(length=30), nullable=False),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=8), nullable=False),
        sa.Column("provider_transfer_code", sa.String(length=100), nullable=True),
        sa.Column("request_metadata", sa.JSON(), nullable=True),
        sa.Column("response_metadata", sa.JSON(), nullable=True),
        sa.Column("error_code", sa.String(length=100), nullable=True),
        sa.Column("error_message", sa.String(length=500), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("attempt_number > 0", name="ck_payout_attempts_number_positive"),
        sa.CheckConstraint("status IN ('started', 'accepted', 'rejected', 'unknown')", name="payout_attempt_status"),
        sa.ForeignKeyConstraint(["payout_transfer_id"], ["payout_transfers.id"], name="fk_payout_attempts_transfer", ondelete="RESTRICT"),
        sa.UniqueConstraint("payout_transfer_id", "attempt_number", name="uq_payout_attempts_number"),
        sa.UniqueConstraint("provider", "idempotency_key", name="uq_payout_attempts_provider_idempotency"),
    )
    op.create_index("ix_payout_attempts_transfer_created", "payout_attempts", ["payout_transfer_id", "created_at"])

    op.create_table(
        "payout_provider_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("provider", sa.String(length=30), nullable=False),
        sa.Column("provider_event_id", sa.String(length=150), nullable=False),
        sa.Column("event_type", sa.String(length=100), nullable=False),
        sa.Column("transfer_reference", sa.String(length=100), nullable=True),
        sa.Column("payload_sha256", sa.String(length=64), nullable=False),
        sa.Column("processing_status", sa.String(length=20), nullable=False),
        sa.Column("processing_error", sa.String(length=500), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("provider", "provider_event_id", name="uq_payout_provider_events_event"),
    )
    op.create_index("ix_payout_provider_events_reference", "payout_provider_events", ["provider", "transfer_reference"])
    op.create_index("ix_payout_provider_events_processing", "payout_provider_events", ["processing_status", "received_at"])

    op.create_table(
        "outbox_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("event_type", sa.String(length=100), nullable=False),
        sa.Column("aggregate_type", sa.String(length=50), nullable=False),
        sa.Column("aggregate_id", sa.String(length=100), nullable=False),
        sa.Column("deduplication_key", sa.String(length=180), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('pending', 'processing', 'completed', 'failed')", name="outbox_event_status"),
        sa.CheckConstraint("attempts >= 0", name="ck_outbox_events_attempts_nonnegative"),
        sa.UniqueConstraint("deduplication_key", name="uq_outbox_events_deduplication"),
    )
    op.create_index("ix_outbox_events_ready", "outbox_events", ["status", "available_at"])
    op.create_index("ix_outbox_events_aggregate", "outbox_events", ["aggregate_type", "aggregate_id"])


def downgrade() -> None:
    op.drop_index("ix_outbox_events_aggregate", table_name="outbox_events")
    op.drop_index("ix_outbox_events_ready", table_name="outbox_events")
    op.drop_table("outbox_events")

    op.drop_index("ix_payout_provider_events_processing", table_name="payout_provider_events")
    op.drop_index("ix_payout_provider_events_reference", table_name="payout_provider_events")
    op.drop_table("payout_provider_events")

    op.drop_index("ix_payout_attempts_transfer_created", table_name="payout_attempts")
    op.drop_table("payout_attempts")

    op.drop_index("ix_payout_transfers_provider_status", table_name="payout_transfers")
    op.drop_index("ix_payout_transfers_status_created", table_name="payout_transfers")
    op.drop_index("ix_payout_transfers_user_created", table_name="payout_transfers")
    op.drop_table("payout_transfers")

    op.drop_column("beneficiaries", "account_verified_at")
    op.drop_column("beneficiaries", "provider_recipient_code")
    op.drop_column("beneficiaries", "payout_provider")
    op.drop_column("beneficiaries", "bank_code")
