from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import func, select

from app.models.destinations import Wallet
from app.models.ledger import LedgerAccount, LedgerAccountType
from app.models.journal import (
    JournalTransaction,
    JournalTransactionStatus,
    JournalTransactionType,
    LedgerEntry,
    LedgerEntryDirection,
)
from app.models.salary_account import SalaryAccount
from app.services.salary_accounts import get_current_salary_account
from app.models.split_rule import SplitRule, SplitRuleStatus
from app.services.ledger_balances import get_ledger_account_balance


MINOR_UNIT = Decimal("100")
ZERO_MONEY = Decimal("0.00")


def minor_to_major(amount_minor: int) -> Decimal:
    return (Decimal(amount_minor) / MINOR_UNIT).quantize(
        Decimal("0.01"),
        rounding=ROUND_HALF_UP,
    )


def get_wallet_financial_summary(db, wallet: Wallet) -> dict:
    """
    Return a Wallet's authoritative ledger balance and target progress.

    Only posted journal entries are included by the ledger balance service.
    A missing ledger account is represented as zero with an explicit status;
    no balance is fabricated or read from a cached Wallet field.
    """
    account = db.scalar(
        select(LedgerAccount).where(
            LedgerAccount.wallet_id == wallet.id,
            LedgerAccount.user_id == wallet.user_id,
            LedgerAccount.account_type == LedgerAccountType.CUSTOMER_WALLET,
        )
    )

    if account is None:
        balance = ZERO_MONEY
        balance_status = "not_initialized"
    else:
        ledger_balance = get_ledger_account_balance(
            db,
            account.id,
            user_id=wallet.user_id,
        )
        balance = minor_to_major(ledger_balance.balance_minor)
        balance_status = "available"

    if wallet.target_amount and wallet.target_amount > 0:
        target_progress = max(
            Decimal("0.00"),
            min(
                (balance / wallet.target_amount) * Decimal("100"),
                Decimal("100"),
            ),
        ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    else:
        target_progress = None

    rule = db.scalar(
        select(SplitRule).where(
            SplitRule.wallet_id == wallet.id,
            SplitRule.user_id == wallet.user_id,
            SplitRule.archived_at.is_(None),
        )
    )

    return {
        "balance": balance,
        "balance_status": balance_status,
        "target_progress": target_progress,
        "split_rule_status": (
            rule.status.value if rule is not None else "not_configured"
        ),
    }


def ensure_wallet_can_be_archived(db, wallet: Wallet) -> None:
    """
    A Wallet cannot be archived while it contains funds.

    Pending journal activity is also a blocker: an unresolved operation
    must be reconciled before the destination can be archived.
    """
    account = db.scalar(
        select(LedgerAccount).where(
            LedgerAccount.wallet_id == wallet.id,
            LedgerAccount.user_id == wallet.user_id,
            LedgerAccount.account_type == LedgerAccountType.CUSTOMER_WALLET,
        )
    )

    if account is None:
        return

    from app.models.journal import (
        JournalTransaction,
        JournalTransactionStatus,
        LedgerEntry,
    )

    pending = db.scalar(
        select(JournalTransaction.id)
        .join(
            LedgerEntry,
            LedgerEntry.journal_transaction_id == JournalTransaction.id,
        )
        .where(
            LedgerEntry.ledger_account_id == account.id,
            JournalTransaction.status == JournalTransactionStatus.PENDING,
        )
        .limit(1)
    )
    if pending is not None:
        from fastapi import HTTPException, status
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Wallet has a pending financial transaction. Reconcile it before archiving.",
        )

    balance = get_ledger_account_balance(
        db,
        account.id,
        user_id=wallet.user_id,
    )
    if balance.balance_minor != 0:
        from fastapi import HTTPException, status
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Wallet balance must be zero before it can be archived.",
        )



def get_salary_account_financial_summary(db, *, user_id: int) -> dict:
    """
    Return the authenticated user's salary-account balance and receipt totals.

    The available balance is derived exclusively from posted ledger entries.
    Pending and failed journal transactions are excluded by the ledger balance
    service. Total received is calculated separately from posted salary receipts,
    so Wallet allocations do not reduce the lifetime salary-received figure.
    """
    salary_account = get_current_salary_account(db, user_id)

    if salary_account is None:
        return {
            "account_status": "not_integrated",
            "currency_code": None,
            "balance_minor": 0,
            "balance_status": "not_initialized",
            "total_received_minor": 0,
            "receipt_count": 0,
        }

    ledger_account = db.scalar(
        select(LedgerAccount).where(
            LedgerAccount.salary_account_id == salary_account.id,
            LedgerAccount.user_id == user_id,
            LedgerAccount.account_type == LedgerAccountType.CUSTOMER_SALARY,
        )
    )

    if ledger_account is None:
        balance_minor = 0
        balance_status = "not_initialized"
    else:
        balance = get_ledger_account_balance(
            db,
            ledger_account.id,
            user_id=user_id,
        )
        balance_minor = balance.balance_minor
        balance_status = "available"

    if ledger_account is None:
        total_received_minor = 0
        receipt_count = 0
    else:
        totals = db.execute(
            select(
                func.coalesce(func.sum(LedgerEntry.amount_minor), 0),
                func.count(func.distinct(JournalTransaction.id)),
            )
            .select_from(LedgerEntry)
            .join(
                JournalTransaction,
                JournalTransaction.id == LedgerEntry.journal_transaction_id,
            )
            .where(
                LedgerEntry.ledger_account_id == ledger_account.id,
                LedgerEntry.direction == LedgerEntryDirection.CREDIT,
                JournalTransaction.user_id == user_id,
                JournalTransaction.transaction_type
                == JournalTransactionType.SALARY_RECEIPT,
                JournalTransaction.status == JournalTransactionStatus.POSTED,
            )
        ).one()
        total_received_minor = int(totals[0] or 0)
        receipt_count = int(totals[1] or 0)

    return {
        "account_status": salary_account.status.value,
        "currency_code": salary_account.currency_code,
        "balance_minor": balance_minor,
        "balance_status": balance_status,
        "total_received_minor": total_received_minor,
        "receipt_count": receipt_count,
    }
