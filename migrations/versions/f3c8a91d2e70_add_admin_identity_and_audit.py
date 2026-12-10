"""Create isolated administrator identities, sessions and audit records.

Revision ID: f3c8a91d2e70
Revises: e6a2b4c8d019
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "f3c8a91d2e70"
down_revision: Union[str, Sequence[str], None] = "e6a2b4c8d019"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "admin_users",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("role", sa.String(length=40), nullable=False),
        sa.Column("totp_secret_encrypted", sa.Text(), nullable=False),
        sa.Column("last_totp_counter", sa.Integer(), nullable=True),
        sa.Column("failed_login_attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("email", name="uq_admin_users_email"),
    )
    op.create_index("ix_admin_users_email_active", "admin_users", ["email", "is_active"])

    op.create_table(
        "admin_sessions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("admin_id", sa.Integer(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["admin_id"], ["admin_users.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_admin_sessions_admin_active", "admin_sessions", ["admin_id", "revoked_at"])

    op.create_table(
        "admin_refresh_tokens",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("admin_session_id", sa.Integer(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("replaced_by_token_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["admin_session_id"], ["admin_sessions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["replaced_by_token_id"], ["admin_refresh_tokens.id"]),
        sa.UniqueConstraint("token_hash", name="uq_admin_refresh_tokens_hash"),
    )
    op.create_index("ix_admin_refresh_tokens_session_active", "admin_refresh_tokens", ["admin_session_id", "revoked_at"])

    op.create_table(
        "admin_audit_logs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("admin_id", sa.Integer(), nullable=True),
        sa.Column("action", sa.String(length=100), nullable=False),
        sa.Column("target_type", sa.String(length=80), nullable=True),
        sa.Column("target_id", sa.String(length=100), nullable=True),
        sa.Column("purpose_code", sa.String(length=80), nullable=False),
        sa.Column("request_id", sa.String(length=100), nullable=True),
        sa.Column("outcome", sa.String(length=30), nullable=False),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["admin_id"], ["admin_users.id"], ondelete="SET NULL"),
    )
    op.create_index("ix_admin_audit_logs_admin_created", "admin_audit_logs", ["admin_id", "created_at"])
    op.create_index("ix_admin_audit_logs_action_created", "admin_audit_logs", ["action", "created_at"])

    # Protect the audit trail from UPDATE/DELETE using the application's
    # normal database role. The table owner remains a privileged operator.
    if op.get_bind().dialect.name == "postgresql":
        op.execute("""
            CREATE FUNCTION paysplit_reject_admin_audit_mutation()
            RETURNS trigger
            LANGUAGE plpgsql
            AS 'BEGIN
                RAISE EXCEPTION ''administrator audit records are append-only'';
            END;'
        """)
        op.execute("""
            CREATE TRIGGER trg_admin_audit_append_only
            BEFORE UPDATE OR DELETE ON admin_audit_logs
            FOR EACH ROW EXECUTE FUNCTION paysplit_reject_admin_audit_mutation()
        """)


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS trg_admin_audit_append_only ON admin_audit_logs")
        op.execute("DROP FUNCTION IF EXISTS paysplit_reject_admin_audit_mutation()")
    op.drop_index("ix_admin_audit_logs_action_created", table_name="admin_audit_logs")
    op.drop_index("ix_admin_audit_logs_admin_created", table_name="admin_audit_logs")
    op.drop_table("admin_audit_logs")
    op.drop_index("ix_admin_refresh_tokens_session_active", table_name="admin_refresh_tokens")
    op.drop_table("admin_refresh_tokens")
    op.drop_index("ix_admin_sessions_admin_active", table_name="admin_sessions")
    op.drop_table("admin_sessions")
    op.drop_index("ix_admin_users_email_active", table_name="admin_users")
    op.drop_table("admin_users")
