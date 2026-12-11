import pytest

from fastapi import HTTPException

from app.core.dependencies import require_eligibility
from app.models.user import User
from app.models.verification import (
    LivenessStatus,
    IdentityType,
    VerificationRecord,
    VerificationStatus,
)
from app.services.eligibility import (
    FinancialOperation,
    enforce_eligibility,
)

from tests.conftest import TestingSessionLocal


def create_test_user(
    db,
    *,
    email_verified=True,
    active=True,
):
    user = User(
        first_name="Test",
        last_name="User",
        email="eligibility@example.com",
        password_hash="test-password-hash",
        is_email_verified=email_verified,
        is_active=active,
    )

    db.add(user)
    db.commit()
    db.refresh(user)

    return user


def create_verification(
    db,
    user,
    *,
    verification_status=VerificationStatus.PENDING_REVIEW,
    liveness_required=False,
    liveness_status=LivenessStatus.NOT_REQUIRED,
    provider_name="dojah",
):
    verification = VerificationRecord(
        user_id=user.id,
        country_code="NG",
        identity_type=IdentityType.BVN,
        provider_name=provider_name,
        status=verification_status,
        liveness_required=liveness_required,
        liveness_status=liveness_status,
    )

    db.add(verification)
    db.commit()
    db.refresh(verification)

    return verification


# =========================================================
# PRE-KYC OPERATIONS
# =========================================================


@pytest.mark.parametrize(
    "operation",
    [
        FinancialOperation.VIEW_DASHBOARD,
        FinancialOperation.VIEW_PROFILE,
        FinancialOperation.VIEW_VERIFICATION,
        FinancialOperation.MANAGE_WALLETS,
        FinancialOperation.MANAGE_BENEFICIARIES,
        FinancialOperation.MANAGE_DRAFT_SPLIT_RULES,
    ],
)
def test_pre_kyc_operations_are_allowed(
    client,
    operation,
):
    db = TestingSessionLocal()

    try:
        user = create_test_user(db)

        # No KYC record is required for these operations.
        enforce_eligibility(
            db=db,
            user=user,
            operation=operation,
        )

    finally:
        db.close()


# =========================================================
# RESTRICTED FINANCIAL OPERATIONS
# =========================================================


@pytest.mark.parametrize(
    "operation",
    [
        FinancialOperation.ACTIVATE_SPLIT_RULES,
        FinancialOperation.RECEIVE_SALARY,
        FinancialOperation.EXECUTE_BENEFICIARY_TRANSFER,
        FinancialOperation.MOVE_WALLET_FUNDS_TO_SALARY,
    ],
)
def test_restricted_operations_require_kyc(
    client,
    operation,
):
    db = TestingSessionLocal()

    try:
        user = create_test_user(db)

        with pytest.raises(HTTPException) as error:
            enforce_eligibility(
                db=db,
                user=user,
                operation=operation,
            )

        assert error.value.status_code == 403

        assert error.value.detail["code"] == "kyc_required"

    finally:
        db.close()


@pytest.mark.parametrize(
    "verification_status",
    [
        VerificationStatus.NOT_STARTED,
        VerificationStatus.IN_PROGRESS,
        VerificationStatus.PENDING_REVIEW,
        VerificationStatus.ACTION_REQUIRED,
        VerificationStatus.REJECTED,
        VerificationStatus.REVERIFICATION_REQUIRED,
    ],
)
def test_unapproved_kyc_cannot_execute_financial_operations(
    client,
    verification_status,
):
    db = TestingSessionLocal()

    try:
        user = create_test_user(db)

        create_verification(
            db,
            user,
            verification_status=verification_status,
        )

        with pytest.raises(HTTPException) as error:
            enforce_eligibility(
                db=db,
                user=user,
                operation=FinancialOperation.EXECUTE_BENEFICIARY_TRANSFER,
            )

        assert error.value.status_code == 403

        assert error.value.detail["code"] == "kyc_approval_required"

    finally:
        db.close()


def test_approved_kyc_allows_restricted_operation(client):
    db = TestingSessionLocal()

    try:
        user = create_test_user(db)

        create_verification(
            db,
            user,
            verification_status=VerificationStatus.APPROVED,
        )

        # KYC eligibility gate passes.
        enforce_eligibility(
            db=db,
            user=user,
            operation=FinancialOperation.EXECUTE_BENEFICIARY_TRANSFER,
        )

    finally:
        db.close()



def test_legacy_ninja_approval_does_not_grant_current_kyc_eligibility(client):
    db = TestingSessionLocal()

    try:
        user = create_test_user(db)
        create_verification(
            db,
            user,
            verification_status=VerificationStatus.APPROVED,
            liveness_required=True,
            liveness_status=LivenessStatus.APPROVED,
            provider_name="ninja",
        )

        with pytest.raises(HTTPException) as error:
            enforce_eligibility(
                db=db,
                user=user,
                operation=FinancialOperation.EXECUTE_BENEFICIARY_TRANSFER,
            )

        assert error.value.status_code == 403
        assert error.value.detail["code"] == "kyc_required"

    finally:
        db.close()


# =========================================================
# LIVENESS VERIFICATION
# =========================================================


@pytest.mark.parametrize(
    "liveness_status",
    [
        LivenessStatus.NOT_STARTED,
        LivenessStatus.IN_PROGRESS,
        LivenessStatus.PENDING_REVIEW,
        LivenessStatus.ACTION_REQUIRED,
        LivenessStatus.REJECTED,
        LivenessStatus.NOT_REQUIRED,
    ],
)
def test_mandatory_liveness_must_be_approved(
    client,
    liveness_status,
):
    db = TestingSessionLocal()

    try:
        user = create_test_user(db)

        create_verification(
            db,
            user,
            verification_status=VerificationStatus.APPROVED,
            liveness_required=True,
            liveness_status=liveness_status,
        )

        with pytest.raises(HTTPException) as error:
            enforce_eligibility(
                db=db,
                user=user,
                operation=FinancialOperation.RECEIVE_SALARY,
            )

        assert error.value.status_code == 403

        assert error.value.detail["code"] == (
            "liveness_approval_required"
        )

    finally:
        db.close()


def test_approved_mandatory_liveness_allows_operation(client):
    db = TestingSessionLocal()

    try:
        user = create_test_user(db)

        create_verification(
            db,
            user,
            verification_status=VerificationStatus.APPROVED,
            liveness_required=True,
            liveness_status=LivenessStatus.APPROVED,
        )

        enforce_eligibility(
            db=db,
            user=user,
            operation=FinancialOperation.RECEIVE_SALARY,
        )

    finally:
        db.close()


# =========================================================
# EMAIL VERIFICATION
# =========================================================


def test_unverified_email_cannot_manage_wallets(client):
    db = TestingSessionLocal()

    try:
        user = create_test_user(
            db,
            email_verified=False,
        )

        with pytest.raises(HTTPException) as error:
            enforce_eligibility(
                db=db,
                user=user,
                operation=FinancialOperation.MANAGE_WALLETS,
            )

        assert error.value.status_code == 403

        assert error.value.detail["code"] == (
            "email_verification_required"
        )

    finally:
        db.close()


def test_unverified_email_cannot_execute_transfer(client):
    db = TestingSessionLocal()

    try:
        user = create_test_user(
            db,
            email_verified=False,
        )

        with pytest.raises(HTTPException) as error:
            enforce_eligibility(
                db=db,
                user=user,
                operation=FinancialOperation.EXECUTE_BENEFICIARY_TRANSFER,
            )

        assert error.value.status_code == 403

        assert error.value.detail["code"] == (
            "email_verification_required"
        )

    finally:
        db.close()


# =========================================================
# ACCOUNT STATUS
# =========================================================


def test_inactive_user_cannot_perform_operations(client):
    db = TestingSessionLocal()

    try:
        user = create_test_user(
            db,
            active=False,
        )

        with pytest.raises(HTTPException) as error:
            enforce_eligibility(
                db=db,
                user=user,
                operation=FinancialOperation.VIEW_DASHBOARD,
            )

        assert error.value.status_code == 401

    finally:
        db.close()


# =========================================================
# FASTAPI DEPENDENCY
# =========================================================


def test_eligibility_dependency_returns_user_when_allowed(client):
    db = TestingSessionLocal()

    try:
        user = create_test_user(db)

        dependency = require_eligibility(
            FinancialOperation.MANAGE_WALLETS
        )

        result = dependency(
            current_user=user,
            db=db,
        )

        assert result.id == user.id

    finally:
        db.close()


def test_eligibility_dependency_blocks_restricted_operation(client):
    db = TestingSessionLocal()

    try:
        user = create_test_user(db)

        dependency = require_eligibility(
            FinancialOperation.EXECUTE_BENEFICIARY_TRANSFER
        )

        with pytest.raises(HTTPException) as error:
            dependency(
                current_user=user,
                db=db,
            )

        assert error.value.status_code == 403

        assert error.value.detail["code"] == "kyc_required"

    finally:
        db.close()
