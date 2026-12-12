from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.user import User
from app.models.verification import (
    LivenessStatus,
    VerificationStatus,
)
from app.schemas.onboarding import (
    OnboardingFinancialAccess,
    OnboardingProfileStatus,
    OnboardingStatusResponse,
    OnboardingVerificationStatus,
    SalaryAccountReadiness,
)
from app.services.eligibility import get_latest_verification
from app.services.salary_accounts import (
    get_current_salary_account,
    salary_account_response_data,
)

router = APIRouter(
    prefix="/onboarding",
    tags=["Onboarding"],
)

def get_missing_profile_fields(user: User) -> list[str]:
    missing = []

    if not user.first_name:
        missing.append("first_name")

    if not user.last_name:
        missing.append("last_name")

    if not user.country_code:
        missing.append("country_code")

    if not user.phone_number:
        missing.append("phone_number")

    return missing

def build_onboarding_status(
    user: User,
    db: Session,
) -> OnboardingStatusResponse:
    """
    Build a read-only onboarding overview from existing source records.

    No onboarding or verification status is persisted by this function.
    """

    # ---------------------------------------------------------
    # 1. Profile status
    # ---------------------------------------------------------

    missing_fields = get_missing_profile_fields(user)

    profile_completed = (
        user.profile_completed_at is not None
        and len(missing_fields) == 0
    )

    profile = OnboardingProfileStatus(
        completed=profile_completed,
        completed_at=user.profile_completed_at,
        missing_fields=missing_fields,
    )

    # ---------------------------------------------------------
    # 2. Latest identity-verification status
    # ---------------------------------------------------------

    verification = get_latest_verification(
        db=db,
        user_id=user.id,
    )

    if verification is None:
        verification_status = OnboardingVerificationStatus(
            started=False,
            identity_type=None,
            status=None,
            liveness_required=False,
            liveness_status=None,
            action_required_reason=None,
            failure_reason_code=None,
        )
    else:
        verification_status = OnboardingVerificationStatus(
            started=verification.status != VerificationStatus.NOT_STARTED,
            identity_type=verification.identity_type,
            status=verification.status,
            liveness_required=verification.liveness_required,
            liveness_status=verification.liveness_status,
            action_required_reason=verification.action_required_reason,
            failure_reason_code=verification.failure_reason_code,
        )

    # ---------------------------------------------------------
    # 3. Financial access
    # ---------------------------------------------------------

    configuration_allowed = (
        user.is_active
        and user.is_email_verified
    )

    restricted_operations_allowed = False
    restriction_code = None
    financial_message = ""

    if not user.is_active:
        restriction_code = "account_inactive"
        financial_message = "Your account is inactive."

    elif not user.is_email_verified:
        restriction_code = "email_verification_required"
        financial_message = "Verify your email to continue."

    elif verification is None:
        restriction_code = "kyc_required"
        financial_message = (
            "Complete identity verification before using "
            "restricted financial operations."
        )

    elif verification.status != VerificationStatus.APPROVED:
        restriction_code = "kyc_approval_required"
        financial_message = (
            "Your identity verification must be approved "
            "before restricted financial operations are available."
        )

    elif (
        verification.liveness_required
        and verification.liveness_status != LivenessStatus.APPROVED
    ):
        restriction_code = "liveness_approval_required"
        financial_message = (
            "Your mandatory liveness verification must be approved."
        )

    else:
        restricted_operations_allowed = True
        financial_message = (
            "KYC eligibility checks are satisfied. "
            "Individual financial operations still require their "
            "own balance, limits, authorization and payment checks."
        )

    financial_access = OnboardingFinancialAccess(
        configuration_allowed=configuration_allowed,
        restricted_operations_allowed=restricted_operations_allowed,
        restriction_code=restriction_code,
        message=financial_message,
    )

    # ---------------------------------------------------------
    # 4. Salary account readiness
    # ---------------------------------------------------------

    # Salary-account readiness is derived from the user's actual
    # account record. KYC approval alone does not mean an account
    # has been provisioned.
    salary_account_record = get_current_salary_account(
        db=db,
        user_id=user.id,
    )

    salary_account_data = salary_account_response_data(
        salary_account_record
    )

    salary_account = SalaryAccountReadiness(
        status=salary_account_data["status"],
        provisionable=salary_account_data["provisionable"],
        message=salary_account_data["message"],
    )

    # ---------------------------------------------------------
    # 5. Overall onboarding status and next step
    # ---------------------------------------------------------

    if not user.is_active:
        onboarding_status = "account_inactive"
        next_step = "Contact support about your account."

    elif not user.is_email_verified:
        onboarding_status = "email_verification_required"
        next_step = "Verify your email address."

    elif not profile_completed:
        onboarding_status = "profile_completion_required"
        next_step = "Complete your profile."

    elif verification is None:
        onboarding_status = "identity_verification_not_started"
        next_step = "Start identity verification."

    elif verification.status == VerificationStatus.ACTION_REQUIRED:
        onboarding_status = "identity_verification_action_required"
        next_step = (
            verification.action_required_reason
            or "Complete the requested identity-verification action."
        )

    elif verification.status == VerificationStatus.REJECTED:
        onboarding_status = "identity_verification_rejected"
        next_step = (
            "Review your verification result and follow the "
            "available re-verification process."
        )

    elif (
        verification.status == VerificationStatus.REVERIFICATION_REQUIRED
    ):
        onboarding_status = "reverification_required"
        next_step = "Complete identity re-verification."

    elif verification.status != VerificationStatus.APPROVED:
        onboarding_status = "identity_verification_in_progress"
        next_step = "Wait for identity verification to be completed."

    elif (
        verification.liveness_required
        and verification.liveness_status == LivenessStatus.ACTION_REQUIRED
    ):
        onboarding_status = "liveness_action_required"
        next_step = "Complete the requested liveness-verification action."

    elif (
        verification.liveness_required
        and verification.liveness_status != LivenessStatus.APPROVED
    ):
        onboarding_status = "liveness_verification_pending"
        next_step = "Complete mandatory liveness verification."

    elif salary_account.status == "active":
        onboarding_status = "salary_account_active"
        next_step = (
            "Your salary collection account is active. "
            "Share its details with your employer or payroll team."
        )

    elif salary_account.status == "pending":
        onboarding_status = "salary_account_provisioning_pending"
        next_step = (
            "Your salary-account provisioning is pending. "
            "Wait for confirmation."
        )

    elif salary_account.status == "failed":
        onboarding_status = "salary_account_provisioning_failed"
        next_step = (
            "Salary-account provisioning was unsuccessful. "
            "Follow the next step provided by support."
        )

    else:
        onboarding_status = "kyc_approved_salary_account_pending"
        next_step = (
            "Identity verification is approved. "
            "Salary-account provisioning is not yet available "
            "because a banking provider has not been integrated."
        )

    return OnboardingStatusResponse(
        account_active=user.is_active,
        email_verified=user.is_email_verified,
        profile=profile,
        identity_verification=verification_status,
        financial_access=financial_access,
        salary_account=salary_account,
        onboarding_status=onboarding_status,
        next_step=next_step,
    )


@router.get(
    "/status",
    response_model=OnboardingStatusResponse,
)
def get_onboarding_status(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Retrieve the authenticated user's consolidated onboarding status.
    """

    return build_onboarding_status(
        user=current_user,
        db=db,
    )