from enum import Enum

from fastapi import HTTPException, status
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.models.user import User
from app.models.verification import (
    LivenessStatus,
    VerificationRecord,
    VerificationStatus,
)


class FinancialOperation(str, Enum):
    """
    Operations that require an eligibility decision.

    Configuration operations are allowed after email verification.
    Restricted financial operations additionally require approved KYC.
    """

    # Dashboard and account access
    VIEW_DASHBOARD = "view_dashboard"
    VIEW_PROFILE = "view_profile"
    VIEW_VERIFICATION = "view_verification"

    # Configuration operations
    MANAGE_WALLETS = "manage_wallets"
    MANAGE_BENEFICIARIES = "manage_beneficiaries"
    MANAGE_DRAFT_SPLIT_RULES = "manage_draft_split_rules"

    # Restricted financial operations
    ACTIVATE_SPLIT_RULES = "activate_split_rules"
    RECEIVE_SALARY = "receive_salary"
    EXECUTE_SPLIT = "execute_split"
    EXECUTE_BENEFICIARY_TRANSFER = "execute_beneficiary_transfer"
    MOVE_WALLET_FUNDS_TO_SALARY = "move_wallet_funds_to_salary"


PRE_KYC_ALLOWED_OPERATIONS = frozenset(
    {
        FinancialOperation.VIEW_DASHBOARD,
        FinancialOperation.VIEW_PROFILE,
        FinancialOperation.VIEW_VERIFICATION,
        FinancialOperation.MANAGE_WALLETS,
        FinancialOperation.MANAGE_BENEFICIARIES,
        FinancialOperation.MANAGE_DRAFT_SPLIT_RULES,
    }
)

RESTRICTED_OPERATIONS = frozenset(
    {
        FinancialOperation.ACTIVATE_SPLIT_RULES,
        FinancialOperation.RECEIVE_SALARY,
        FinancialOperation.EXECUTE_SPLIT,
        FinancialOperation.EXECUTE_BENEFICIARY_TRANSFER,
        FinancialOperation.MOVE_WALLET_FUNDS_TO_SALARY,
    }
)


def _raise_eligibility_error(
    *,
    code: str,
    message: str,
    operation: FinancialOperation,
    verification_status: str | None = None,
) -> None:
    """
    Raise a consistent authorization error.

    The response contains a machine-readable code so that future
    frontend applications can handle eligibility failures reliably.
    """

    detail = {
        "code": code,
        "message": message,
        "operation": operation.value,
    }

    if verification_status is not None:
        detail["verification_status"] = verification_status

    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=detail,
    )


def get_latest_verification(
    db: Session,
    user_id: int,
) -> VerificationRecord | None:
    """
    Retrieve the most recent Dojah KYC record for a user.

    Historical records from retired providers remain stored for audit purposes,
    but cannot satisfy current Dojah eligibility.
    The ID provides a deterministic tie-breaker.
    """

    statement = (
        select(VerificationRecord)
        .where(
            VerificationRecord.user_id == user_id,
            VerificationRecord.provider_name == "dojah",
        )
        .order_by(
            desc(VerificationRecord.created_at),
            desc(VerificationRecord.id),
        )
        .limit(1)
    )

    return db.scalars(statement).first()


def enforce_eligibility(
    db: Session,
    user: User,
    operation: FinancialOperation,
) -> None:
    """
    Enforce whether a user can perform a particular operation.

    Rules:

    1. Inactive accounts cannot perform operations.
    2. Email verification is required for all protected operations.
    3. Dashboard, profile, verification and configuration operations
       are allowed before KYC approval.
    4. Restricted financial operations require approved KYC.
    5. If liveness is mandatory, it must also be approved.

    This function implements the KYC eligibility gate only.
    Payment authorization, balances, transaction limits, account
    restrictions and other financial controls must be checked separately.
    """

    # ---------------------------------------------------------
    # 1. Account status
    # ---------------------------------------------------------

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Your account is inactive.",
        )

    # ---------------------------------------------------------
    # 2. Email verification
    # ---------------------------------------------------------

    if not user.is_email_verified:
        _raise_eligibility_error(
            code="email_verification_required",
            message="Verify your email address before continuing.",
            operation=operation,
        )

    # ---------------------------------------------------------
    # 3. Operations allowed before KYC approval
    # ---------------------------------------------------------

    if operation in PRE_KYC_ALLOWED_OPERATIONS:
        return

    # ---------------------------------------------------------
    # 4. Validate the operation
    # ---------------------------------------------------------

    if operation not in RESTRICTED_OPERATIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported financial operation.",
        )

    # ---------------------------------------------------------
    # 5. Retrieve the user's latest KYC record
    # ---------------------------------------------------------

    verification = get_latest_verification(
        db=db,
        user_id=user.id,
    )

    if verification is None:
        _raise_eligibility_error(
            code="kyc_required",
            message=(
                "Identity verification is required before "
                "this financial operation can be performed."
            ),
            operation=operation,
            verification_status="not_started",
        )

    current_verification_status = verification.status.value

    # ---------------------------------------------------------
    # 6. KYC approval
    # ---------------------------------------------------------

    if verification.status != VerificationStatus.APPROVED:
        _raise_eligibility_error(
            code="kyc_approval_required",
            message=(
                "Your identity verification must be approved "
                "before this financial operation can be performed."
            ),
            operation=operation,
            verification_status=current_verification_status,
        )

    # ---------------------------------------------------------
    # 7. Mandatory liveness verification
    # ---------------------------------------------------------

    if (
        verification.liveness_required
        and verification.liveness_status != LivenessStatus.APPROVED
    ):
        _raise_eligibility_error(
            code="liveness_approval_required",
            message=(
                "Your mandatory liveness verification must be approved "
                "before this financial operation can be performed."
            ),
            operation=operation,
            verification_status=current_verification_status,
        )
