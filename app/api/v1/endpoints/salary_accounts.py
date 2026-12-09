from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.user import User
from app.schemas.salary_account import (
    SalaryAccountResponse,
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
