"""install PostgreSQL ledger integrity triggers

Revision ID: c7a91e4b2d60
Revises: 0e2770c002c6
"""

from typing import Sequence, Union

from alembic import op


revision: str = "c7a91e4b2d60"
down_revision: Union[str, Sequence[str], None] = "0e2770c002c6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # This migration intentionally targets PostgreSQL.
    op.execute("""
    CREATE OR REPLACE FUNCTION paysplit_guard_journal_transaction()
    RETURNS TRIGGER AS $$
    DECLARE
        v_entry_count BIGINT;
        v_debits NUMERIC;
        v_credits NUMERIC;
        v_bad_count BIGINT;
    BEGIN
        IF TG_OP = 'INSERT' THEN
            IF NEW.status <> 'pending' OR NEW.posted_at IS NOT NULL THEN
                RAISE EXCEPTION
                    'Journal transactions must be created as pending';
            END IF;
            RETURN NEW;
        END IF;

        IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION
                'Journal transactions cannot be deleted';
        END IF;

        IF OLD.status IN ('posted', 'failed') THEN
            RAISE EXCEPTION
                'Finalized journal transactions are immutable';
        END IF;

        IF ROW(
            NEW.id,
            NEW.transaction_reference,
            NEW.transaction_type,
            NEW.currency_code,
            NEW.idempotency_scope,
            NEW.idempotency_key,
            NEW.source_system,
            NEW.source_reference,
            NEW.reversal_of_id,
            NEW.user_id,
            NEW.created_at
        ) IS DISTINCT FROM ROW(
            OLD.id,
            OLD.transaction_reference,
            OLD.transaction_type,
            OLD.currency_code,
            OLD.idempotency_scope,
            OLD.idempotency_key,
            OLD.source_system,
            OLD.source_reference,
            OLD.reversal_of_id,
            OLD.user_id,
            OLD.created_at
        ) THEN
            RAISE EXCEPTION
                'Journal transaction identity fields cannot be changed';
        END IF;

        IF OLD.status = 'pending' AND NEW.status = 'failed' THEN
            IF NEW.posted_at IS NOT NULL THEN
                RAISE EXCEPTION
                    'Failed journal transactions cannot have posted_at';
            END IF;
            RETURN NEW;
        END IF;

        IF OLD.status = 'pending' AND NEW.status = 'pending' THEN
            IF NEW.posted_at IS NOT NULL THEN
                RAISE EXCEPTION
                    'Pending journal transactions cannot have posted_at';
            END IF;
            RETURN NEW;
        END IF;

        IF NOT (OLD.status = 'pending' AND NEW.status = 'posted') THEN
            RAISE EXCEPTION
                'Invalid journal transaction state transition';
        END IF;

        IF NEW.posted_at IS NULL THEN
            RAISE EXCEPTION
                'Posted journal transactions require posted_at';
        END IF;

        SELECT
            COUNT(*),
            COALESCE(SUM(amount_minor) FILTER (WHERE direction = 'debit'), 0),
            COALESCE(SUM(amount_minor) FILTER (WHERE direction = 'credit'), 0)
        INTO v_entry_count, v_debits, v_credits
        FROM ledger_entries
        WHERE journal_transaction_id = NEW.id;

        IF v_entry_count < 2 THEN
            RAISE EXCEPTION
                'A journal transaction requires at least two ledger entries';
        END IF;

        IF v_debits <> v_credits THEN
            RAISE EXCEPTION
                'Journal transaction is not balanced: debits %, credits %',
                v_debits, v_credits;
        END IF;

        SELECT COUNT(*)
        INTO v_bad_count
        FROM ledger_entries e
        JOIN ledger_accounts a ON a.id = e.ledger_account_id
        WHERE e.journal_transaction_id = NEW.id
          AND (
              e.currency_code <> NEW.currency_code
              OR a.currency_code <> NEW.currency_code
              OR (
                  a.scope = 'user'
                  AND a.user_id IS DISTINCT FROM NEW.user_id
              )
              OR (
                  a.scope = 'platform'
                  AND a.user_id IS NOT NULL
              )
              OR (
                  a.status <> 'active'
                  AND NEW.transaction_type <> 'reversal'
              )
          );

        IF v_bad_count > 0 THEN
            RAISE EXCEPTION
                'Journal contains an entry with an invalid account, owner, status, or currency';
        END IF;

        RETURN NEW;
    END;
    $$ LANGUAGE plpgsql;
    """)

    op.execute("""
    CREATE TRIGGER trg_paysplit_guard_journal_transaction
    BEFORE INSERT OR UPDATE OR DELETE
    ON journal_transactions
    FOR EACH ROW
    EXECUTE FUNCTION paysplit_guard_journal_transaction();
    """)

    op.execute("""
    CREATE OR REPLACE FUNCTION paysplit_guard_ledger_entry()
    RETURNS TRIGGER AS $$
    DECLARE
        v_parent_status VARCHAR(20);
        v_parent_currency VARCHAR(3);
        v_parent_type VARCHAR(40);
        v_account_currency VARCHAR(3);
        v_account_status VARCHAR(20);
        v_account_scope VARCHAR(20);
        v_account_user_id ledger_accounts.user_id%TYPE;
    BEGIN
        IF TG_OP = 'UPDATE'
           AND NEW.journal_transaction_id <> OLD.journal_transaction_id THEN
            RAISE EXCEPTION
                'Ledger entries cannot be moved between journal transactions';
        END IF;

        IF TG_OP = 'DELETE' THEN
            SELECT status
            INTO v_parent_status
            FROM journal_transactions
            WHERE id = OLD.journal_transaction_id
            FOR UPDATE;

            IF NOT FOUND THEN
                RAISE EXCEPTION
                    'Parent journal transaction does not exist';
            END IF;

            IF v_parent_status <> 'pending' THEN
                RAISE EXCEPTION
                    'Ledger entries can only be deleted while the journal is pending';
            END IF;

            RETURN OLD;
        END IF;

        SELECT status, currency_code, transaction_type
        INTO v_parent_status, v_parent_currency, v_parent_type
        FROM journal_transactions
        WHERE id = NEW.journal_transaction_id
        FOR UPDATE;

        IF NOT FOUND THEN
            RAISE EXCEPTION
                'Parent journal transaction does not exist';
        END IF;

        IF v_parent_status <> 'pending' THEN
            RAISE EXCEPTION
                'Ledger entries can only be inserted or updated while the journal is pending';
        END IF;

        IF NEW.currency_code <> v_parent_currency THEN
            RAISE EXCEPTION
                'Ledger entry currency must match its journal transaction';
        END IF;

        SELECT currency_code, status, scope, user_id
        INTO v_account_currency, v_account_status, v_account_scope, v_account_user_id
        FROM ledger_accounts
        WHERE id = NEW.ledger_account_id
        FOR SHARE;

        IF v_account_scope = 'user'
            AND v_account_user_id IS DISTINCT FROM (
                SELECT user_id
                FROM journal_transactions
                WHERE id = NEW.journal_transaction_id
            ) THEN
            RAISE EXCEPTION
                'User ledger account must belong to the journal transaction owner';
        END IF;

        IF v_account_scope = 'platform' AND v_account_user_id IS NOT NULL THEN
            RAISE EXCEPTION
                'Platform ledger accounts cannot belong to a user';
        END IF;

        IF NOT FOUND THEN
            RAISE EXCEPTION
                'Ledger account does not exist';
        END IF;

        IF v_account_currency <> NEW.currency_code THEN
            RAISE EXCEPTION
                'Ledger entry currency must match its ledger account';
        END IF;

        IF v_account_status <> 'active' AND v_parent_type <> 'reversal' THEN
            RAISE EXCEPTION
                'Ledger account is not active';
        END IF;

        RETURN NEW;
    END;
    $$ LANGUAGE plpgsql;
    """)

    op.execute("""
    CREATE TRIGGER trg_paysplit_guard_ledger_entry
    BEFORE INSERT OR UPDATE OR DELETE
    ON ledger_entries
    FOR EACH ROW
    EXECUTE FUNCTION paysplit_guard_ledger_entry();
    """)

    op.execute("""
    CREATE OR REPLACE FUNCTION paysplit_guard_ledger_account_identity()
    RETURNS TRIGGER AS $$
    BEGIN
        IF ROW(
            NEW.user_id,
            NEW.wallet_id,
            NEW.salary_account_id,
            NEW.account_type,
            NEW.scope,
            NEW.currency_code,
            NEW.normal_balance
        ) IS DISTINCT FROM ROW(
            OLD.user_id,
            OLD.wallet_id,
            OLD.salary_account_id,
            OLD.account_type,
            OLD.scope,
            OLD.currency_code,
            OLD.normal_balance
        ) THEN
            IF EXISTS (
                SELECT 1
                FROM ledger_entries
                WHERE ledger_account_id = OLD.id
            ) THEN
                RAISE EXCEPTION
                    'Ledger account identity cannot change after entries exist';
            END IF;
        END IF;

        RETURN NEW;
    END;
    $$ LANGUAGE plpgsql;
    """)

    op.execute("""
    CREATE TRIGGER trg_paysplit_guard_ledger_account_identity
    BEFORE UPDATE OF
        user_id,
        wallet_id,
        salary_account_id,
        account_type,
        scope,
        currency_code,
        normal_balance
    ON ledger_accounts
    FOR EACH ROW
    EXECUTE FUNCTION paysplit_guard_ledger_account_identity();
    """)


def downgrade() -> None:
    op.execute("""
    DROP TRIGGER IF EXISTS trg_paysplit_guard_ledger_account_identity
    ON ledger_accounts;
    """)
    op.execute("""
    DROP FUNCTION IF EXISTS paysplit_guard_ledger_account_identity();
    """)

    op.execute("""
    DROP TRIGGER IF EXISTS trg_paysplit_guard_ledger_entry
    ON ledger_entries;
    """)
    op.execute("""
    DROP FUNCTION IF EXISTS paysplit_guard_ledger_entry();
    """)

    op.execute("""
    DROP TRIGGER IF EXISTS trg_paysplit_guard_journal_transaction
    ON journal_transactions;
    """)
    op.execute("""
    DROP FUNCTION IF EXISTS paysplit_guard_journal_transaction();
    """)