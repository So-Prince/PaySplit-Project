import pytest

from app.models.provider_funding_reconciliation import (
    ProviderFundingReconciliationStatus,
    ProviderFundingStatement,
    ProviderFundingStatementLine,
    ProviderFundingStatementLineStatus,
)
from app.models.provider_funding import ProviderFundingTransfer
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
from app.services.ledger_posting import post_journal_transaction
from app.services.provider_funding import (
    _provider_clearing_account,
    record_verified_provider_funding,
)
from app.services.provider_funding_reconciliation import (
    ProviderFundingReconciliationError,
    reconcile_provider_funding_statement,
)
from tests.conftest import TestingSessionLocal


def _create_funding_transfer(db):
    source = _provider_clearing_account(
        db, provider="simulation", currency_code="NGN"
    )
    suspense = LedgerAccount(
        account_code="test-recon-suspense:ngn",
        name="Test reconciliation suspense",
        scope=LedgerAccountScope.PLATFORM,
        account_type=LedgerAccountType.SUSPENSE,
        normal_balance=LedgerNormalBalance.CREDIT,
        currency_code="NGN",
        status=LedgerAccountStatus.ACTIVE,
    )
    db.add(suspense)
    db.flush()

    opening = JournalTransaction(
        transaction_reference="test_recon_opening_liquidity",
        transaction_type=JournalTransactionType.ADJUSTMENT,
        status=JournalTransactionStatus.PENDING,
        currency_code="NGN",
        description="Test-only source provider opening liquidity",
        idempotency_scope="test_provider_funding_reconciliation",
        idempotency_key="opening:simulation:reconciliation",
        user_id=None,
    )
    db.add(opening)
    db.flush()
    db.add_all([
        LedgerEntry(
            journal_transaction_id=opening.id,
            ledger_account_id=source.id,
            line_number=1,
            direction=LedgerEntryDirection.DEBIT,
            amount_minor=125_000,
            currency_code="NGN",
        ),
        LedgerEntry(
            journal_transaction_id=opening.id,
            ledger_account_id=suspense.id,
            line_number=2,
            direction=LedgerEntryDirection.CREDIT,
            amount_minor=125_000,
            currency_code="NGN",
        ),
    ])
    db.flush()
    post_journal_transaction(db, opening.id)

    return record_verified_provider_funding(
        db,
        source_provider="simulation",
        destination_provider="paystack",
        source_provider_reference="source-settlement-001",
        destination_provider_reference="destination-funding-001",
        amount_minor=125_000,
        currency_code="NGN",
        idempotency_key="funding:reconciliation:001",
    )


def _line(reference, **overrides):
    values = {
        "entry_reference": reference,
        "direction": "debit",
        "settlement_status": "settled",
        "amount_minor": 125_000,
        "currency_code": "NGN",
    }
    values.update(overrides)
    return values


def test_statement_reconciles_confirmed_source_and_destination_movements(client):
    db = TestingSessionLocal()
    try:
        transfer = _create_funding_transfer(db)
        source_statement = reconcile_provider_funding_statement(
            db,
            provider="simulation",
            statement_reference="simulation-statement-001",
            currency_code="NGN",
            lines=[_line("source-settlement-001")],
        )
        destination_statement = reconcile_provider_funding_statement(
            db,
            provider="paystack",
            statement_reference="paystack-statement-001",
            currency_code="NGN",
            lines=[_line("destination-funding-001", direction="credit")],
        )
        db.commit()

        assert source_statement.status == ProviderFundingReconciliationStatus.COMPLETED
        assert source_statement.matched_count == 1
        assert destination_statement.status == ProviderFundingReconciliationStatus.COMPLETED
        assert destination_statement.matched_count == 1
        lines = db.query(ProviderFundingStatementLine).all()
        assert len(lines) == 2
        assert all(line.status == ProviderFundingStatementLineStatus.MATCHED for line in lines)
        assert all(line.funding_transfer_id == transfer.id for line in lines)
        # Reconciliation is evidence matching only; it must not post another journal.
        assert db.query(ProviderFundingTransfer).count() == 1
    finally:
        db.close()


def test_statement_reference_is_idempotent_but_content_cannot_change(client):
    db = TestingSessionLocal()
    try:
        _create_funding_transfer(db)
        values = {
            "provider": "simulation",
            "statement_reference": "simulation-statement-replay",
            "currency_code": "NGN",
            "lines": [_line("source-settlement-001")],
        }
        first = reconcile_provider_funding_statement(db, **values)
        db.commit()
        replay = reconcile_provider_funding_statement(db, **values)
        assert replay.id == first.id

        with pytest.raises(ProviderFundingReconciliationError, match="different statement content"):
            reconcile_provider_funding_statement(
                db,
                **{**values, "lines": [_line("source-settlement-001", amount_minor=99_000)]},
            )
        db.rollback()
    finally:
        db.close()


def test_amount_or_direction_mismatch_requires_review(client):
    db = TestingSessionLocal()
    try:
        _create_funding_transfer(db)
        statement = reconcile_provider_funding_statement(
            db,
            provider="simulation",
            statement_reference="simulation-statement-mismatch",
            currency_code="NGN",
            lines=[_line("source-settlement-001", amount_minor=124_999, direction="credit")],
        )
        db.commit()

        line = db.query(ProviderFundingStatementLine).one()
        assert statement.status == ProviderFundingReconciliationStatus.NEEDS_REVIEW
        assert statement.mismatch_count == 1
        assert line.status == ProviderFundingStatementLineStatus.MISMATCH
        assert line.discrepancy_code == "funding_transfer_details_mismatch"
    finally:
        db.close()


def test_unmatched_settled_line_requires_review_and_pending_is_not_matched(client):
    db = TestingSessionLocal()
    try:
        _create_funding_transfer(db)
        statement = reconcile_provider_funding_statement(
            db,
            provider="simulation",
            statement_reference="simulation-statement-exceptions",
            currency_code="NGN",
            lines=[
                _line("unrecognised-settlement"),
                _line("pending-settlement", settlement_status="pending"),
            ],
        )
        db.commit()

        assert statement.status == ProviderFundingReconciliationStatus.NEEDS_REVIEW
        assert statement.unmatched_count == 1
        assert statement.pending_count == 1
        statuses = {
            line.provider_entry_reference: line.status
            for line in db.query(ProviderFundingStatementLine).all()
        }
        assert statuses["unrecognised-settlement"] == ProviderFundingStatementLineStatus.UNMATCHED
        assert statuses["pending-settlement"] == ProviderFundingStatementLineStatus.PENDING
    finally:
        db.close()


def test_same_settled_provider_entry_cannot_be_reconciled_twice(client):
    db = TestingSessionLocal()
    try:
        _create_funding_transfer(db)
        first = reconcile_provider_funding_statement(
            db,
            provider="simulation",
            statement_reference="simulation-statement-first",
            currency_code="NGN",
            lines=[_line("source-settlement-001")],
        )
        second = reconcile_provider_funding_statement(
            db,
            provider="simulation",
            statement_reference="simulation-statement-second",
            currency_code="NGN",
            lines=[_line("source-settlement-001")],
        )
        db.commit()

        assert first.matched_count == 1
        assert second.status == ProviderFundingReconciliationStatus.NEEDS_REVIEW
        assert second.duplicate_count == 1
        duplicate = db.query(ProviderFundingStatementLine).filter(
            ProviderFundingStatementLine.statement_id == second.id
        ).one()
        assert duplicate.status == ProviderFundingStatementLineStatus.DUPLICATE
    finally:
        db.close()


def test_statement_content_hash_is_independent_of_line_order(client):
    db = TestingSessionLocal()
    try:
        _create_funding_transfer(db)
        line_a = _line("source-settlement-001")
        line_b = _line("unrelated-settlement")
        first = reconcile_provider_funding_statement(
            db,
            provider="simulation",
            statement_reference="simulation-statement-order",
            currency_code="NGN",
            lines=[line_a, line_b],
        )
        db.commit()
        replay = reconcile_provider_funding_statement(
            db,
            provider="simulation",
            statement_reference="simulation-statement-order",
            currency_code="NGN",
            lines=[line_b, line_a],
        )
        assert replay.id == first.id
    finally:
        db.close()


def test_previously_matched_settlement_reported_pending_requires_review(client):
    db = TestingSessionLocal()
    try:
        _create_funding_transfer(db)
        reconcile_provider_funding_statement(
            db,
            provider="simulation",
            statement_reference="simulation-statement-settled",
            currency_code="NGN",
            lines=[_line("source-settlement-001")],
        )
        pending_statement = reconcile_provider_funding_statement(
            db,
            provider="simulation",
            statement_reference="simulation-statement-regressed",
            currency_code="NGN",
            lines=[_line("source-settlement-001", settlement_status="pending")],
        )
        db.commit()

        line = db.query(ProviderFundingStatementLine).filter(
            ProviderFundingStatementLine.statement_id == pending_statement.id
        ).one()
        assert pending_statement.status == ProviderFundingReconciliationStatus.NEEDS_REVIEW
        assert pending_statement.mismatch_count == 1
        assert line.status == ProviderFundingStatementLineStatus.MISMATCH
        assert line.discrepancy_code == "previously_settled_entry_reported_pending"
    finally:
        db.close()


def test_currency_mismatch_is_detected_against_reference(client):
    db = TestingSessionLocal()
    try:
        _create_funding_transfer(db)
        statement = reconcile_provider_funding_statement(
            db,
            provider="simulation",
            statement_reference="simulation-statement-currency-mismatch",
            currency_code="USD",
            lines=[
                _line(
                    "source-settlement-001",
                    amount_minor=125_000,
                    currency_code="USD",
                )
            ],
        )
        db.commit()

        line = db.query(ProviderFundingStatementLine).one()
        assert statement.status == ProviderFundingReconciliationStatus.NEEDS_REVIEW
        assert statement.mismatch_count == 1
        assert line.status == ProviderFundingStatementLineStatus.MISMATCH
        assert line.discrepancy_code == "funding_transfer_details_mismatch"
    finally:
        db.close()


def test_statement_rejects_duplicate_entry_references_within_one_file(client):
    db = TestingSessionLocal()
    try:
        with pytest.raises(
            ProviderFundingReconciliationError,
            match="duplicate entry reference",
        ):
            reconcile_provider_funding_statement(
                db,
                provider="simulation",
                statement_reference="simulation-statement-internal-duplicate",
                currency_code="NGN",
                lines=[
                    _line("same-entry-reference"),
                    _line("same-entry-reference"),
                ],
            )
        assert db.query(ProviderFundingStatement).count() == 0
    finally:
        db.close()


@pytest.mark.parametrize("invalid_amount", [0, -1, True, 1.5, "100"])
def test_statement_rejects_non_positive_or_non_integer_minor_units(
    client,
    invalid_amount,
):
    db = TestingSessionLocal()
    try:
        with pytest.raises(
            ProviderFundingReconciliationError,
            match="positive integer in minor units",
        ):
            reconcile_provider_funding_statement(
                db,
                provider="simulation",
                statement_reference=f"simulation-invalid-amount-{str(invalid_amount)}",
                currency_code="NGN",
                lines=[_line("invalid-amount-entry", amount_minor=invalid_amount)],
            )
        assert db.query(ProviderFundingStatement).count() == 0
    finally:
        db.close()


def test_empty_provider_statement_is_rejected_without_persistence(client):
    db = TestingSessionLocal()
    try:
        with pytest.raises(
            ProviderFundingReconciliationError,
            match="at least one line",
        ):
            reconcile_provider_funding_statement(
                db,
                provider="hepaid",
                statement_reference="hepaid-empty-statement",
                currency_code="NGN",
                lines=[],
            )
        assert db.query(ProviderFundingStatement).count() == 0
        assert db.query(ProviderFundingStatementLine).count() == 0
    finally:
        db.close()


def test_non_iterable_provider_statement_lines_are_rejected(client):
    db = TestingSessionLocal()
    try:
        with pytest.raises(
            ProviderFundingReconciliationError,
            match="iterable of statement-line objects",
        ):
            reconcile_provider_funding_statement(
                db,
                provider="hepaid",
                statement_reference="hepaid-invalid-lines",
                currency_code="NGN",
                lines=None,
            )
        assert db.query(ProviderFundingStatement).count() == 0
    finally:
        db.close()



def test_reconciliation_never_creates_or_mutates_financial_journals(client):
    db = TestingSessionLocal()
    try:
        _create_funding_transfer(db)
        journal_ids_before = {
            row[0] for row in db.query(JournalTransaction.id).all()
        }
        entry_snapshot_before = sorted(
            (row.journal_transaction_id, row.ledger_account_id, row.direction.value,
             row.amount_minor, row.currency_code)
            for row in db.query(LedgerEntry).all()
        )

        reconcile_provider_funding_statement(
            db,
            provider="simulation",
            statement_reference="simulation-read-only-proof",
            currency_code="NGN",
            lines=[
                _line("source-settlement-001"),
                _line("unmatched-settlement"),
            ],
        )
        db.commit()

        journal_ids_after = {
            row[0] for row in db.query(JournalTransaction.id).all()
        }
        entry_snapshot_after = sorted(
            (row.journal_transaction_id, row.ledger_account_id, row.direction.value,
             row.amount_minor, row.currency_code)
            for row in db.query(LedgerEntry).all()
        )
        assert journal_ids_after == journal_ids_before
        assert entry_snapshot_after == entry_snapshot_before
    finally:
        db.close()


def test_idempotent_statement_replay_does_not_duplicate_statement_lines(client):
    db = TestingSessionLocal()
    try:
        _create_funding_transfer(db)
        values = {
            "provider": "simulation",
            "statement_reference": "simulation-line-replay",
            "currency_code": "NGN",
            "lines": [_line("source-settlement-001"), _line("unmatched-replay-line")],
        }
        first = reconcile_provider_funding_statement(db, **values)
        db.commit()
        first_line_count = db.query(ProviderFundingStatementLine).filter(
            ProviderFundingStatementLine.statement_id == first.id
        ).count()

        replay = reconcile_provider_funding_statement(db, **values)
        db.commit()
        replay_line_count = db.query(ProviderFundingStatementLine).filter(
            ProviderFundingStatementLine.statement_id == replay.id
        ).count()

        assert replay.id == first.id
        assert first_line_count == 2
        assert replay_line_count == first_line_count
        assert db.query(ProviderFundingStatement).count() == 1
    finally:
        db.close()
