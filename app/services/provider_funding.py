import hashlib
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.journal import (
    JournalTransaction,
    JournalTransactionStatus,
    JournalTransactionType,
    LedgerEntry,
    LedgerEntryDirection,
)
from app.models.ledger import (
    LedgerAccount,
    LedgerAccountScope,
    LedgerAccountStatus,
    LedgerAccountType,
    LedgerNormalBalance,
)
from app.models.provider_funding import ProviderFundingTransfer
from app.services.ledger_balances import get_ledger_account_balance
from app.services.ledger_posting import post_journal_transaction


class ProviderFundingError(Exception):
    """Raised when a confirmed provider funding movement is invalid."""


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _provider_clearing_account(
    db: Session,
    *,
    provider: str,
    currency_code: str,
) -> LedgerAccount:
    normalized = provider.strip().lower()
    if normalized == "paystack":
        account_code = f"paystack-clearing:{currency_code.lower()}"
        name = f"Paystack payout clearing ({currency_code})"
    else:
        digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]
        account_code = f"provider-clearing:{digest}:{currency_code}"
        name = f"{provider} settlement clearing ({currency_code})"

    account = db.scalar(
        select(LedgerAccount)
        .where(LedgerAccount.account_code == account_code)
        .with_for_update()
    )
    if account is not None:
        if (
            account.scope != LedgerAccountScope.PLATFORM
            or account.user_id is not None
            or account.account_type != LedgerAccountType.PROVIDER_CLEARING
            or account.normal_balance != LedgerNormalBalance.DEBIT
            or account.currency_code != currency_code
            or account.status != LedgerAccountStatus.ACTIVE
        ):
            raise ProviderFundingError(
                f"Provider clearing account for {provider} is inconsistent."
            )
        return account

    account = LedgerAccount(
        account_code=account_code,
        name=name,
        scope=LedgerAccountScope.PLATFORM,
        account_type=LedgerAccountType.PROVIDER_CLEARING,
        normal_balance=LedgerNormalBalance.DEBIT,
        currency_code=currency_code,
        user_id=None,
        status=LedgerAccountStatus.ACTIVE,
    )
    db.add(account)
    db.flush()
    return account


def record_verified_provider_funding(
    db: Session,
    *,
    source_provider: str,
    destination_provider: str,
    source_provider_reference: str,
    amount_minor: int,
    currency_code: str,
    idempotency_key: str,
    destination_provider_reference: str | None = None,
    confirmed_at: datetime | None = None,
) -> ProviderFundingTransfer:
    """
    Record a funding movement only after the caller has independently
    verified authoritative settlement evidence with the relevant provider.

    The caller owns the DB transaction. This function never calls a provider.
    """
    source = source_provider.strip().lower()
    destination = destination_provider.strip().lower()
    source_ref = source_provider_reference.strip()
    destination_ref = (
        destination_provider_reference.strip()
        if destination_provider_reference is not None
        else None
    )
    key = idempotency_key.strip()
    currency = currency_code.strip().upper()

    if not source or not destination or source == destination:
        raise ProviderFundingError("Source and destination providers must be distinct.")
    if not source_ref or len(source_ref) > 150:
        raise ProviderFundingError("A valid source provider reference is required.")
    if destination_ref is not None and (
        not destination_ref or len(destination_ref) > 150
    ):
        raise ProviderFundingError("Destination provider reference is invalid.")
    if not key or len(key) > 128:
        raise ProviderFundingError("A valid idempotency key is required.")
    if not isinstance(amount_minor, int) or isinstance(amount_minor, bool) or amount_minor <= 0:
        raise ProviderFundingError("Funding amount must be a positive integer in minor units.")
    if len(currency) != 3 or not currency.isalpha():
        raise ProviderFundingError("A valid three-letter currency code is required.")

    existing = db.scalar(
        select(ProviderFundingTransfer)
        .where(ProviderFundingTransfer.idempotency_key == key)
        .with_for_update()
    )
    if existing is not None:
        expected = (
            existing.source_provider == source
            and existing.destination_provider == destination
            and existing.source_provider_reference == source_ref
            and existing.destination_provider_reference == destination_ref
            and existing.amount_minor == amount_minor
            and existing.currency_code == currency
        )
        journal = db.get(JournalTransaction, existing.journal_transaction_id)
        if not expected or journal is None or journal.status != JournalTransactionStatus.POSTED:
            raise ProviderFundingError(
                "Funding idempotency key was reused with conflicting or incomplete data."
            )
        return existing

    reference_owner = db.scalar(
        select(ProviderFundingTransfer).where(
            ProviderFundingTransfer.source_provider == source,
            ProviderFundingTransfer.source_provider_reference == source_ref,
        ).with_for_update()
    )
    if reference_owner is not None:
        raise ProviderFundingError("Source provider reference has already been recorded.")

    if destination_ref is not None:
        destination_owner = db.scalar(
            select(ProviderFundingTransfer).where(
                ProviderFundingTransfer.destination_provider == destination,
                ProviderFundingTransfer.destination_provider_reference == destination_ref,
            ).with_for_update()
        )
        if destination_owner is not None:
            raise ProviderFundingError(
                "Destination provider reference has already been recorded."
            )

    source_clearing = _provider_clearing_account(
        db, provider=source, currency_code=currency
    )
    destination_clearing = _provider_clearing_account(
        db, provider=destination, currency_code=currency
    )

    source_balance = get_ledger_account_balance(db, source_clearing.id)
    if source_balance.balance_minor < amount_minor:
        raise ProviderFundingError(
            "Confirmed funding amount exceeds the source provider clearing balance."
        )

    digest = hashlib.sha256(
        f"{source}:{destination}:{source_ref}".encode("utf-8")
    ).hexdigest()
    transaction = JournalTransaction(
        transaction_reference=f"pft_{digest[:40]}",
        transaction_type=JournalTransactionType.ADJUSTMENT,
        status=JournalTransactionStatus.PENDING,
        currency_code=currency,
        description=(
            f"Confirmed pooled funding movement from {source} to {destination}."
        ),
        idempotency_scope="provider_funding_transfer",
        idempotency_key=key,
        source_system=f"provider_funding:{source}:{destination}",
        source_reference=source_ref,
        user_id=None,
    )
    db.add(transaction)
    db.flush()
    db.add_all([
        LedgerEntry(
            journal_transaction_id=transaction.id,
            ledger_account_id=destination_clearing.id,
            line_number=1,
            direction=LedgerEntryDirection.DEBIT,
            amount_minor=amount_minor,
            currency_code=currency,
        ),
        LedgerEntry(
            journal_transaction_id=transaction.id,
            ledger_account_id=source_clearing.id,
            line_number=2,
            direction=LedgerEntryDirection.CREDIT,
            amount_minor=amount_minor,
            currency_code=currency,
        ),
    ])
    db.flush()
    post_journal_transaction(db, transaction.id)

    record = ProviderFundingTransfer(
        source_provider=source,
        destination_provider=destination,
        source_provider_reference=source_ref,
        destination_provider_reference=destination_ref,
        idempotency_key=key,
        amount_minor=amount_minor,
        currency_code=currency,
        journal_transaction_id=transaction.id,
        confirmed_at=confirmed_at or utc_now(),
    )
    db.add(record)
    db.flush()
    return record
