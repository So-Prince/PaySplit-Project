from fastapi import (
    APIRouter,
    Depends,
    Header,
    HTTPException,
    status,
)
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.user import User
from app.schemas.salary_account import (
    SalaryAccountResponse,
    SalaryProvisioningRequestResponse,
    SalarySettingsResponse,
    SalarySettingsUpdateRequest,
)
from app.services.salary_accounts import (
    get_current_salary_account,
    get_salary_settings,
    salary_account_response_data,
    salary_settings_response_data,
    update_salary_settings,
)
from app.services.salary_provisioning import (
    create_salary_provisioning_request,
    get_provisioning_request,
)


router = APIRouter(
    prefix="/salary-account",
    tags=["Salary Account"],
)


def require_configuration_access(user: User) -> None:
    """
    Allow salary preference configuration before KYC,
    but require an active account and verified email.
    """

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your account is inactive.",
        )

    if not user.is_email_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Verify your email before managing salary settings.",
        )


def provisioning_request_response_data(
    request_record,
) -> dict:
    if request_record.requires_reconciliation:
        message = (
            "The provider outcome has not been confirmed. "
            "Your request requires reconciliation. "
            "Do not submit another provisioning request."
        )

    elif request_record.status.value == "pending":
        message = (
            "Your salary-account provisioning request is pending. "
            "Do not assume that an account has been issued."
        )

    elif request_record.status.value == "succeeded":
        message = "The provisioning request succeeded."

    else:
        message = (
            "Salary-account provisioning failed. "
            "Please follow the next step provided by support."
        )

    return {
        "id": request_record.id,
        "status": request_record.status.value,
        "provider_name": request_record.provider_name,
        "provider_request_reference": (
            request_record.provider_request_reference
        ),
        "failure_code": request_record.failure_code,
        "failure_message": request_record.failure_message,
        "requires_reconciliation": (
            request_record.requires_reconciliation
        ),
        "is_simulated": request_record.is_simulated,
        "requested_at": request_record.requested_at,
        "completed_at": request_record.completed_at,
        "message": message,
    }

@router.get(
    "",
    response_model=SalaryAccountResponse,
)
def get_salary_account(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Retrieve the authenticated user's salary-account status.

    This endpoint never returns a full account number.
    """

    account = get_current_salary_account(
        db=db,
        user_id=current_user.id,
    )

    return salary_account_response_data(account)


@router.get(
    "/settings",
    response_model=SalarySettingsResponse,
)
def get_salary_account_settings(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_configuration_access(current_user)

    settings_record = get_salary_settings(
        db=db,
        user_id=current_user.id,
    )

    return salary_settings_response_data(settings_record)


@router.put(
    "/settings",
    response_model=SalarySettingsResponse,
)
def update_salary_account_settings(
    request: SalarySettingsUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_configuration_access(current_user)

    settings_record = update_salary_settings(
        db=db,
        user_id=current_user.id,
        expected_salary_day=request.expected_salary_day,
    )

    return salary_settings_response_data(settings_record)


@router.post(
    "/provisioning-requests",
    response_model=SalaryProvisioningRequestResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def create_provisioning_request(
    idempotency_key: str = Header(
        alias="Idempotency-Key",
        min_length=16,
        max_length=128,
    ),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Request a salary collection account.

    KYC and mandatory liveness eligibility are enforced by the
    provisioning service.

    The endpoint does not activate a salary account.
    """

    request_record = create_salary_provisioning_request(
        db=db,
        user=current_user,
        idempotency_key=idempotency_key,
    )

    return provisioning_request_response_data(request_record)


@router.get(
    "/provisioning-requests/{request_id}",
    response_model=SalaryProvisioningRequestResponse,
)
def get_provisioning_request_status(
    request_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Retrieve a provisioning request owned by the authenticated user.
    """

    request_record = get_provisioning_request(
        db=db,
        user_id=current_user.id,
        request_id=request_id,
    )

    if request_record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Provisioning request not found.",
        )

    return provisioning_request_response_data(request_record)