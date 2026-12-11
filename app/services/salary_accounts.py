from calendar import monthrange
from datetime import date

from fastapi import HTTPException, status
from sqlalchemy import case, select
from sqlalchemy.orm import Session

from app.models.salary_account import (
    SalaryAccount,
    SalaryAccountStatus,
    SalarySettings,
)


def calculate_next_expected_salary_date(
    expected_salary_day: int | None,
    today: date | None = None,
) -> date | None:
    """
    Calculate the next expected salary date.

    If the requested day does not exist in a month,
    use that month's final calendar day.

    This date is informational and does not trigger
    salary receipt or split execution.
    """

    if expected_salary_day is None:
        return None

    if not 1 <= expected_salary_day <= 31:
        raise ValueError(
            "Expected salary day must be between 1 and 31."
        )

    today = today or date.today()

    year = today.year
    month = today.month

    final_day = monthrange(year, month)[1]

    candidate = date(
        year,
        month,
        min(expected_salary_day, final_day),
    )

    if candidate < today:
        if month == 12:
            year += 1
            month = 1
        else:
            month += 1

        final_day = monthrange(year, month)[1]

        candidate = date(
            year,
            month,
            min(expected_salary_day, final_day),
        )

    return candidate


def get_salary_settings(
    db: Session,
    user_id: int,
) -> SalarySettings | None:
    statement = select(SalarySettings).where(
        SalarySettings.user_id == user_id
    )

    return db.scalar(statement)


def update_salary_settings(
    db: Session,
    user_id: int,
    expected_salary_day: int,
) -> SalarySettings:
    if not 1 <= expected_salary_day <= 31:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Expected salary day must be between 1 and 31.",
        )

    settings_record = get_salary_settings(db, user_id)

    if settings_record is None:
        settings_record = SalarySettings(
            user_id=user_id,
            expected_salary_day=expected_salary_day,
        )
        db.add(settings_record)
    else:
        settings_record.expected_salary_day = expected_salary_day

    try:
        db.commit()
        db.refresh(settings_record)

    except Exception:
        db.rollback()
        raise

    return settings_record


def salary_settings_response_data(
    settings_record: SalarySettings | None,
) -> dict:
    expected_day = (
        settings_record.expected_salary_day
        if settings_record is not None
        else None
    )

    return {
        "expected_salary_day": expected_day,
        "next_expected_salary_date": (
            calculate_next_expected_salary_date(expected_day)
        ),
        "message": (
            "Your expected salary date is an estimate. "
            "It does not confirm salary receipt or trigger a split."
            if expected_day is not None
            else "Set your expected salary day to see your next expected salary date. An expected salary date is informational and does not confirm salary receipt."
        ),
    }


def get_current_salary_account(
    db: Session,
    user_id: int,
) -> SalaryAccount | None:
    """
    Return the user's current account.

    Active and pending accounts take precedence over historical
    failed accounts. The user ID is always included in the query.
    """

    priority = case(
        (SalaryAccount.status == SalaryAccountStatus.ACTIVE, 0),
        (SalaryAccount.status == SalaryAccountStatus.PENDING, 1),
        (SalaryAccount.status == SalaryAccountStatus.FAILED, 2),
        else_=3,
    )

    statement = (
        select(SalaryAccount)
        .where(
            SalaryAccount.user_id == user_id,
            SalaryAccount.status != SalaryAccountStatus.CLOSED,
        )
        .order_by(
            priority.asc(),
            SalaryAccount.created_at.desc(),
            SalaryAccount.id.desc(),
        )
        .limit(1)
    )

    return db.scalar(statement)


def salary_account_response_data(
    account: SalaryAccount | None,
) -> dict:
    if account is None:
        return {
            "status": "not_integrated",
            "provisionable": False,
            "provider_name": None,
            "bank_name": None,
            "account_name": None,
            "account_number_masked": None,
            "currency_code": None,
            "provisioned_at": None,
            "message": (
                "Salary-account provisioning is not yet available. "
                "A banking provider integration is required."
            ),
        }

    account_number_masked = None

    if (
        account.status == SalaryAccountStatus.ACTIVE
        and account.account_number_last4
    ):
        account_number_masked = (
            f"******{account.account_number_last4}"
        )

    messages = {
        SalaryAccountStatus.PENDING: (
            "Your salary-account provisioning request is pending."
        ),
        SalaryAccountStatus.ACTIVE: (
            "Your salary collection account is active. "
            "Incoming salary must still be confirmed before funds "
            "can be allocated."
        ),
        SalaryAccountStatus.FAILED: (
            "Salary-account provisioning failed. "
            "Please follow the next step provided by support."
        ),
        SalaryAccountStatus.CLOSED: (
            "This salary account is closed."
        ),
    }

    return {
        "status": account.status.value,
        "provisionable": False,
        "provider_name": account.provider_name,
        "bank_name": (
            account.bank_name
            if account.status == SalaryAccountStatus.ACTIVE
            else None
        ),
        "account_name": (
            account.account_name
            if account.status == SalaryAccountStatus.ACTIVE
            else None
        ),
        "account_number_masked": account_number_masked,
        "currency_code": account.currency_code,
        "provisioned_at": account.provisioned_at,
        "message": messages[account.status],
    }


def clear_salary_settings(
    db: Session,
    user_id: int,
) -> None:
    """Remove the user's salary preference without affecting financial records."""
    settings_record = get_salary_settings(db, user_id)
    if settings_record is None:
        return

    try:
        db.delete(settings_record)
        db.commit()
    except Exception:
        db.rollback()
        raise
