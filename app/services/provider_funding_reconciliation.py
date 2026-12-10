import hashlib
import json
from collections import Counter
from datetime import datetime, timezone
from typing import Iterable, Mapping

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.provider_funding import ProviderFundingTransfer
from app.models.provider_funding_reconciliation import (
    ProviderFundingReconciliationStatus,
    ProviderFundingStatement,
    ProviderFundingStatementLine,
    ProviderFundingStatementLineStatus,
)


class ProviderFundingReconciliationError(Exception):
    """Raised when a provider funding statement cannot be safely reconciled."""


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _normalise_line(line: Mapping) -> dict:
    try:
        reference = str(line["entry_reference"]).strip()
        direction = str(line["direction"]).strip().lower()
        settlement_status = str(line["settlement_status"]).strip().lower()
        amount = line["amount_minor"]
        currency = str(line["currency_code"]).strip().upper()
    except (KeyError, TypeError) as exc:
        raise ProviderFundingReconciliationError(
            "Each statement line requires entry_reference, direction, settlement_status, amount_minor and currency_code."
        ) from exc

    if not reference or len(reference) > 150:
        raise ProviderFundingReconciliationError("Statement entry reference is invalid.")
    if direction not in {"debit", "credit"}:
        raise ProviderFundingReconciliationError("Statement direction must be debit or credit.")
    if settlement_status not in {"pending", "settled"}:
        raise ProviderFundingReconciliationError("Settlement status must be pending or settled.")
    if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
        raise ProviderFundingReconciliationError("Statement amount must be a positive integer in minor units.")
    if len(currency) != 3 or not currency.isalpha():
        raise ProviderFundingReconciliationError("Statement currency must be a three-letter code.")

    return {
        "entry_reference": reference,
        "direction": direction,
        "settlement_status": settlement_status,
        "amount_minor": amount,
        "currency_code": currency,
    }


def reconcile_provider_funding_statement(
    db: Session,
    *,
    provider: str,
    statement_reference: str,
    currency_code: str,
    lines: Iterable[Mapping],
) -> ProviderFundingStatement:
    """
    Reconcile explicitly supplied provider statement lines against confirmed
    PaySplit pooled-funding transfers.

    The caller must obtain and authenticate the statement independently.
    This function stores only a PII-minimised subset of each line. It is
    deliberately read-only with respect to financial journals: it never
    creates, adjusts, settles or reverses a funding movement.

    The caller owns the database transaction.
    """
    normalized_provider = provider.strip().lower()
    normalized_statement_ref = statement_reference.strip()
    currency = currency_code.strip().upper()

    if not normalized_provider or len(normalized_provider) > 100:
        raise ProviderFundingReconciliationError("Provider name is invalid.")
    if not normalized_statement_ref or len(normalized_statement_ref) > 150:
        raise ProviderFundingReconciliationError("Statement reference is invalid.")
    if len(currency) != 3 or not currency.isalpha():
        raise ProviderFundingReconciliationError("Statement currency must be a three-letter code.")

    try:
        normalized_lines = [_normalise_line(line) for line in lines]
    except TypeError as exc:
        raise ProviderFundingReconciliationError(
            "Statement lines must be an iterable of statement-line objects."
        ) from exc
    if not normalized_lines:
        raise ProviderFundingReconciliationError(
            "A provider funding statement must contain at least one line."
        )
    normalized_lines.sort(key=lambda item: item["entry_reference"])
    seen_references = set()
    for line in normalized_lines:
        if line["currency_code"] != currency:
            raise ProviderFundingReconciliationError(
                "All statement lines must use the statement currency."
            )
        if line["entry_reference"] in seen_references:
            raise ProviderFundingReconciliationError(
                "Statement contains a duplicate entry reference."
            )
        seen_references.add(line["entry_reference"])

    canonical = json.dumps(
        normalized_lines, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    content_hash = hashlib.sha256(canonical).hexdigest()

    existing_statement = db.scalar(
        select(ProviderFundingStatement)
        .where(
            ProviderFundingStatement.provider == normalized_provider,
            ProviderFundingStatement.statement_reference == normalized_statement_ref,
        )
        .with_for_update()
    )
    if existing_statement is not None:
        if (
            existing_statement.content_sha256 != content_hash
            or existing_statement.currency_code != currency
        ):
            raise ProviderFundingReconciliationError(
                "Statement reference was reused with different statement content."
            )
        return existing_statement

    statement = ProviderFundingStatement(
        provider=normalized_provider,
        statement_reference=normalized_statement_ref,
        currency_code=currency,
        content_sha256=content_hash,
        line_count=len(normalized_lines),
        status=ProviderFundingReconciliationStatus.COMPLETED,
        completed_at=utc_now(),
    )
    db.add(statement)
    db.flush()

    counts = Counter()
    for line in normalized_lines:
        status = ProviderFundingStatementLineStatus.UNMATCHED
        discrepancy_code = "no_confirmed_funding_transfer"
        transfer = None

        if line["settlement_status"] == "pending":
            previously_matched = db.scalar(
                select(ProviderFundingStatementLine.id).where(
                    ProviderFundingStatementLine.provider == normalized_provider,
                    ProviderFundingStatementLine.provider_entry_reference
                    == line["entry_reference"],
                    ProviderFundingStatementLine.status
                    == ProviderFundingStatementLineStatus.MATCHED,
                ).limit(1)
            )
            if previously_matched is not None:
                status = ProviderFundingStatementLineStatus.MISMATCH
                discrepancy_code = "previously_settled_entry_reported_pending"
            else:
                status = ProviderFundingStatementLineStatus.PENDING
                discrepancy_code = None
        else:
            transfer_query = select(ProviderFundingTransfer).where(
                (
                    (
                        ProviderFundingTransfer.source_provider == normalized_provider
                    )
                    & (
                        ProviderFundingTransfer.source_provider_reference
                        == line["entry_reference"]
                    )
                )
                | (
                    (
                        ProviderFundingTransfer.destination_provider
                        == normalized_provider
                    )
                    & (
                        ProviderFundingTransfer.destination_provider_reference
                        == line["entry_reference"]
                    )
                ),
            )
            matching_transfers = db.scalars(transfer_query.limit(2)).all()
            if len(matching_transfers) > 1:
                status = ProviderFundingStatementLineStatus.MISMATCH
                discrepancy_code = "ambiguous_provider_reference"
            else:
                transfer = matching_transfers[0] if matching_transfers else None

            if transfer is not None:
                expected_direction = (
                    "debit"
                    if transfer.source_provider == normalized_provider
                    else "credit"
                )
                if (
                    transfer.amount_minor != line["amount_minor"]
                    or transfer.currency_code != line["currency_code"]
                    or expected_direction != line["direction"]
                ):
                    status = ProviderFundingStatementLineStatus.MISMATCH
                    discrepancy_code = "funding_transfer_details_mismatch"
                else:
                    previously_matched = db.scalar(
                        select(ProviderFundingStatementLine.id).where(
                            ProviderFundingStatementLine.provider == normalized_provider,
                            ProviderFundingStatementLine.provider_entry_reference
                            == line["entry_reference"],
                            ProviderFundingStatementLine.status
                            == ProviderFundingStatementLineStatus.MATCHED,
                        ).limit(1)
                    )
                    if previously_matched is not None:
                        status = ProviderFundingStatementLineStatus.DUPLICATE
                        discrepancy_code = "statement_entry_already_reconciled"
                    else:
                        status = ProviderFundingStatementLineStatus.MATCHED
                        discrepancy_code = None

        counts[status.value] += 1
        db.add(
            ProviderFundingStatementLine(
                statement_id=statement.id,
                provider=normalized_provider,
                provider_entry_reference=line["entry_reference"],
                direction=line["direction"],
                settlement_status=line["settlement_status"],
                amount_minor=line["amount_minor"],
                currency_code=line["currency_code"],
                funding_transfer_id=transfer.id if transfer is not None else None,
                status=status,
                discrepancy_code=discrepancy_code,
            )
        )

    statement.matched_count = counts["matched"]
    statement.pending_count = counts["pending"]
    statement.unmatched_count = counts["unmatched"]
    statement.mismatch_count = counts["mismatch"]
    statement.duplicate_count = counts["duplicate"]
    if statement.unmatched_count or statement.mismatch_count or statement.duplicate_count:
        statement.status = ProviderFundingReconciliationStatus.NEEDS_REVIEW

    db.flush()
    return statement
