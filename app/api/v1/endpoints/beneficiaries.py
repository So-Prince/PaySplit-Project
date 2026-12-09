from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import require_eligibility
from app.core.encryption import encrypt_value
from app.models.destinations import Beneficiary
from app.models.user import User
from app.schemas.destinations import (
    BeneficiaryCreateRequest,
    BeneficiaryResponse,
    BeneficiaryUpdateRequest,
)
from app.services.destinations import (
    beneficiary_response_data,
    get_owned_beneficiary,
)
from app.services.eligibility import FinancialOperation
from app.services.split_rules import (
    ensure_destination_has_no_split_rule,
)

router = APIRouter(
    prefix="/beneficiaries",
    tags=["Beneficiaries"],
)


def utc_now():
    return datetime.now(timezone.utc)


@router.post(
    "",
    response_model=BeneficiaryResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_beneficiary(
    request: BeneficiaryCreateRequest,
    current_user: User = Depends(
        require_eligibility(FinancialOperation.MANAGE_BENEFICIARIES)
    ),
    db: Session = Depends(get_db),
):
    beneficiary = Beneficiary(
        user_id=current_user.id,
        name=request.name,
        category=request.category,
        bank_name=request.bank_name,
        account_number_encrypted=encrypt_value(
            request.account_number
        ),
        account_number_last4=request.account_number[-4:],
        account_name=request.account_name,
        account_name_source=(
            "user_provided" if request.account_name else None
        ),
        narration=request.narration,
        account_validation_status="not_integrated",
    )

    db.add(beneficiary)
    db.commit()
    db.refresh(beneficiary)

    # Saving a Beneficiary does not initiate a bank transfer.
    return beneficiary_response_data(beneficiary)


@router.get("", response_model=list[BeneficiaryResponse])
def list_beneficiaries(
    current_user: User = Depends(
        require_eligibility(FinancialOperation.MANAGE_BENEFICIARIES)
    ),
    db: Session = Depends(get_db),
):
    statement = (
        select(Beneficiary)
        .where(
            Beneficiary.user_id == current_user.id,
            Beneficiary.archived_at.is_(None),
        )
        .order_by(
            Beneficiary.created_at.desc(),
            Beneficiary.id.desc(),
        )
    )

    beneficiaries = db.scalars(statement).all()

    return [
        beneficiary_response_data(item)
        for item in beneficiaries
    ]


@router.get("/{beneficiary_id}", response_model=BeneficiaryResponse)
def get_beneficiary(
    beneficiary_id: int,
    current_user: User = Depends(
        require_eligibility(FinancialOperation.MANAGE_BENEFICIARIES)
    ),
    db: Session = Depends(get_db),
):
    beneficiary = get_owned_beneficiary(
        db=db,
        beneficiary_id=beneficiary_id,
        user_id=current_user.id,
    )

    return beneficiary_response_data(beneficiary)


@router.patch(
    "/{beneficiary_id}",
    response_model=BeneficiaryResponse,
)
def update_beneficiary(
    beneficiary_id: int,
    request: BeneficiaryUpdateRequest,
    current_user: User = Depends(
        require_eligibility(FinancialOperation.MANAGE_BENEFICIARIES)
    ),
    db: Session = Depends(get_db),
):
    beneficiary = get_owned_beneficiary(
        db=db,
        beneficiary_id=beneficiary_id,
        user_id=current_user.id,
    )

    changes = request.model_dump(exclude_unset=True)

    if not changes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No update fields were provided.",
        )

    bank_details_changed = (
        "bank_name" in changes
        or "account_number" in changes
    )

    if "account_number" in changes and changes["account_number"] is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="account_number cannot be null.",
        )

    if bank_details_changed:
        # Account-name results from an earlier lookup must never
        # be retained after the bank details change.
        beneficiary.account_name = None
        beneficiary.account_name_source = None
        beneficiary.account_validation_status = "not_integrated"

    for field, value in changes.items():
        if field == "account_number":
            beneficiary.account_number_encrypted = encrypt_value(value)
            beneficiary.account_number_last4 = value[-4:]

        elif field == "account_name":
            beneficiary.account_name = value
            beneficiary.account_name_source = (
                "user_provided" if value else None
            )

        elif field == "bank_name":
            if value is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="bank_name cannot be null.",
                )
            beneficiary.bank_name = value

        elif field == "name":
            if value is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="name cannot be null.",
                )
            beneficiary.name = value

        elif field == "category":
            if value is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="category cannot be null.",
                )
            beneficiary.category = value

        elif field == "narration":
            beneficiary.narration = value

    beneficiary.updated_at = utc_now()

    db.commit()
    db.refresh(beneficiary)

    return beneficiary_response_data(beneficiary)


@router.delete(
    "/{beneficiary_id}",
    status_code=status.HTTP_200_OK,
)
def archive_beneficiary(
    beneficiary_id: int,
    current_user: User = Depends(
        require_eligibility(FinancialOperation.MANAGE_BENEFICIARIES)
    ),
    db: Session = Depends(get_db),
):
    beneficiary = get_owned_beneficiary(
        db=db,
        beneficiary_id=beneficiary_id,
        user_id=current_user.id,
    )
    ensure_destination_has_no_split_rule(
    db,
    destination_type="beneficiary",
    destination_id=beneficiary.id,
    )

    # Soft deletion preserves the beneficiary record for future
    # transaction-history and audit requirements.
    beneficiary.archived_at = utc_now()
    beneficiary.updated_at = utc_now()

    db.commit()

    return {
        "message": "Beneficiary archived successfully.",
        "beneficiary_id": beneficiary.id,
    }
