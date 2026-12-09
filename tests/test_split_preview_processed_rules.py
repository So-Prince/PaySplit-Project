from decimal import Decimal

from app.models.destinations import Beneficiary, BeneficiaryCategory
from app.models.split_rule import AllocationType, SplitRule, SplitRuleStatus
from app.models.split_execution import SplitAllocation, SplitAllocationStatus
from app.services.split_execution import preview_split_for_salary_receipt
from tests.conftest import TestingSessionLocal
from tests.test_incoming_payments import make_event, make_owner, process


def test_preview_excludes_rule_already_skipped_by_automatic_execution(client):
    db = TestingSessionLocal()
    try:
        user, _ = make_owner(db)

        beneficiary = Beneficiary(
            user_id=user.id,
            name="Test Recipient",
            category=BeneficiaryCategory.FAMILY,
            bank_name="Test Bank",
            account_number_encrypted="test-encrypted-account",
            account_number_last4="1234",
            account_name="Test Recipient",
        )
        db.add(beneficiary)
        db.flush()

        rule = SplitRule(
            user_id=user.id,
            name="Monthly family support",
            beneficiary_id=beneficiary.id,
            allocation_type=AllocationType.FIXED,
            allocation_value=Decimal("1000.00"),
            priority=1,
            status=SplitRuleStatus.ACTIVE,
        )
        db.add(rule)
        db.commit()

        payment, created = process(db, make_event())
        assert created is True

        allocation = db.query(SplitAllocation).filter(
            SplitAllocation.split_rule_id == rule.id
        ).one()
        assert allocation.status == SplitAllocationStatus.SKIPPED
        assert allocation.skip_reason == "payout_provider_not_configured"

        preview = preview_split_for_salary_receipt(
            db,
            receipt_id=payment.journal_transaction_id,
            user_id=user.id,
        )

        assert preview["rules"] == []
    finally:
        db.close()
