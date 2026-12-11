from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import require_eligibility
from app.core.encryption import encrypt_value, decrypt_value, mask_account_number
from app.models.destinations import Beneficiary
from app.models.user import User
from app.schemas.destinations import (
    BeneficiaryCreateRequest,
    BeneficiaryResponse,
    BeneficiaryUpdateRequest,
    BeneficiaryAccountLookupRequest,
    BeneficiaryAccountLookupResponse,
    BeneficiaryAccountConfirmationRequest,
)
from app.services.destinations import (
    beneficiary_response_data,
    get_owned_beneficiary,
)
from app.services.eligibility import FinancialOperation
from app.services.split_rules import (
    ensure_destination_has_no_split_rule,
)
from app.services.payout_providers import (
    get_payout_provider,
    PayoutProviderError,
)

router = APIRouter(
    prefix="/beneficiaries",
    tags=["Beneficiaries"],
)


def utc_now():
    return datetime.now(timezone.utc)



def _provider_http_error(exc: PayoutProviderError) -> HTTPException:
    if exc.code in {"provider_not_configured"}:
        code = status.HTTP_503_SERVICE_UNAVAILABLE
    elif exc.code in {"account_verification_failed", "invalid_recipient"}:
        code = status.HTTP_422_UNPROCESSABLE_ENTITY
    else:
        code = status.HTTP_502_BAD_GATEWAY
    return HTTPException(status_code=code, detail=str(exc))


def _normalized_account_name(value: str) -> str:
    return " ".join(value.casefold().split())


@router.get("/banks")
def list_supported_banks(
    current_user: User = Depends(
        require_eligibility(FinancialOperation.MANAGE_BENEFICIARIES)
    ),
):
    try:
        provider = get_payout_provider()
        try:
            return provider.list_banks()
        finally:
            close = getattr(provider, "close", None)
            if close:
                close()
    except PayoutProviderError as exc:
        raise _provider_http_error(exc)


@router.post(
    "/resolve-account",
    response_model=BeneficiaryAccountLookupResponse,
)
def resolve_beneficiary_account(
    request: BeneficiaryAccountLookupRequest,
    current_user: User = Depends(
        require_eligibility(FinancialOperation.MANAGE_BENEFICIARIES)
    ),
):
    try:
        provider = get_payout_provider()
        try:
            resolved = provider.resolve_account(
                account_number=request.account_number,
                bank_code=request.bank_code,
            )
        finally:
            close = getattr(provider, "close", None)
            if close:
                close()
    except PayoutProviderError as exc:
        raise _provider_http_error(exc)

    return {
        "account_name": resolved.account_name,
        "account_number_masked": mask_account_number(
            resolved.account_number[-4:]
        ),
        "bank_code": resolved.bank_code,
    }


@router.post(
    "/{beneficiary_id}/verify-account",
    response_model=BeneficiaryResponse,
)
def verify_saved_beneficiary_account(
    beneficiary_id: int,
    request: BeneficiaryAccountConfirmationRequest,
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
    if not beneficiary.bank_code:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A bank routing code is required before account verification.",
        )

    account_number = decrypt_value(beneficiary.account_number_encrypted)
    try:
        provider = get_payout_provider()
        try:
            resolved = provider.resolve_account(
                account_number=account_number,
                bank_code=beneficiary.bank_code,
            )
        finally:
            close = getattr(provider, "close", None)
            if close:
                close()
    except PayoutProviderError as exc:
        raise _provider_http_error(exc)

    if _normalized_account_name(request.account_name_confirmation) != _normalized_account_name(
        resolved.account_name
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="The confirmed account name does not match the verified bank account name.",
        )

    beneficiary.account_name = resolved.account_name
    provider_name = getattr(provider, "name", "unknown")
    beneficiary.account_name_source = provider_name
    beneficiary.account_validation_status = "verified"
    beneficiary.payout_provider = provider_name
    beneficiary.provider_recipient_code = None
    beneficiary.provider_recipient_status = (
        "not_required" if provider_name == "hepaid" else "not_created"
    )
    beneficiary.provider_recipient_attempted_at = None
    beneficiary.account_verified_at = utc_now()
    beneficiary.updated_at = utc_now()
    db.commit()
    db.refresh(beneficiary)
    return beneficiary_response_data(beneficiary)


@router.post(
    "/{beneficiary_id}/provision-recipient",
    response_model=BeneficiaryResponse,
)
def provision_beneficiary_recipient(
    beneficiary_id: int,
    current_user: User = Depends(
        require_eligibility(FinancialOperation.MANAGE_BENEFICIARIES)
    ),
    db: Session = Depends(get_db),
):
    """Create and persist a Paystack recipient without initiating a transfer."""
    beneficiary = db.scalar(
        select(Beneficiary)
        .where(
            Beneficiary.id == beneficiary_id,
            Beneficiary.user_id == current_user.id,
            Beneficiary.archived_at.is_(None),
        )
        .with_for_update()
    )
    if beneficiary is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Beneficiary not found.",
        )

    if (
        beneficiary.account_validation_status != "verified"
        or beneficiary.account_verified_at is None
        or beneficiary.payout_provider not in {"paystack", "hepaid"}
        or not beneficiary.bank_code
        or not beneficiary.account_name
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Verify the beneficiary bank account before provisioning a payout recipient.",
        )

    if beneficiary.payout_provider == "hepaid":
        beneficiary.provider_recipient_status = "not_required"
        beneficiary.provider_recipient_code = None
        db.commit()
        db.refresh(beneficiary)
        return beneficiary_response_data(beneficiary)

    if beneficiary.provider_recipient_code:
        return beneficiary_response_data(beneficiary)

    if beneficiary.provider_recipient_status in {"creating", "unknown"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "The previous recipient-creation outcome is unresolved. "
                "Do not retry automatically; reconcile the Paystack recipient first."
            ),
        )

    # Persist the in-flight state before making the external request. A
    # process crash or timeout must not make the next request blindly create
    # another provider recipient.
    account_number_encrypted = beneficiary.account_number_encrypted
    account_number_last4 = beneficiary.account_number_last4
    bank_code = beneficiary.bank_code
    account_name = beneficiary.account_name
    account_verified_at = beneficiary.account_verified_at

    beneficiary.provider_recipient_status = "creating"
    beneficiary.provider_recipient_attempted_at = utc_now()
    beneficiary.updated_at = utc_now()
    db.commit()

    account_number = decrypt_value(account_number_encrypted)
    try:
        provider = get_payout_provider()
        try:
            recipient = provider.create_recipient(
                name=account_name,
                account_number=account_number,
                bank_code=bank_code,
                currency_code="NGN",
            )
        finally:
            close = getattr(provider, "close", None)
            if close:
                close()
    except PayoutProviderError as exc:
        beneficiary = db.scalar(
            select(Beneficiary)
            .where(
                Beneficiary.id == beneficiary_id,
                Beneficiary.user_id == current_user.id,
            )
            .with_for_update()
        )
        if beneficiary is not None and beneficiary.provider_recipient_status == "creating":
            beneficiary.provider_recipient_status = (
                "unknown" if exc.code == "provider_outcome_unknown" else "failed"
            )
            beneficiary.updated_at = utc_now()
            db.commit()
        raise _provider_http_error(exc)

    beneficiary = db.scalar(
        select(Beneficiary)
        .where(
            Beneficiary.id == beneficiary_id,
            Beneficiary.user_id == current_user.id,
        )
        .with_for_update()
    )
    if beneficiary is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Beneficiary not found.",
        )

    # Never attach a recipient created for stale bank details to a changed
    # beneficiary. The provider-side record may need manual cleanup.
    if (
        beneficiary.archived_at is not None
        or beneficiary.provider_recipient_status != "creating"
        or beneficiary.account_validation_status != "verified"
        or beneficiary.account_verified_at != account_verified_at
        or beneficiary.account_number_encrypted != account_number_encrypted
        or beneficiary.account_number_last4 != account_number_last4
        or beneficiary.bank_code != bank_code
        or beneficiary.account_name != account_name
        or recipient.bank_code != bank_code
        or recipient.account_number_last4 != account_number_last4
    ):
        beneficiary.provider_recipient_status = "unknown"
        beneficiary.updated_at = utc_now()
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Beneficiary details changed during recipient provisioning. "
                "The provider recipient requires reconciliation before another attempt."
            ),
        )

    beneficiary.provider_recipient_code = recipient.recipient_code
    beneficiary.provider_recipient_status = "provisioned"
    beneficiary.updated_at = utc_now()
    db.commit()
    db.refresh(beneficiary)
    return beneficiary_response_data(beneficiary)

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
    verified_account_name = None
    account_validation_status = "not_integrated"
    account_name_source = "user_provided" if request.account_name else None
    payout_provider = None

    if request.bank_code:
        if not request.account_name:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Resolve the bank account and confirm its account name before saving.",
            )
        try:
            provider = get_payout_provider()
            try:
                resolved = provider.resolve_account(
                    account_number=request.account_number,
                    bank_code=request.bank_code,
                )
            finally:
                close = getattr(provider, "close", None)
                if close:
                    close()
        except PayoutProviderError as exc:
            raise _provider_http_error(exc)

        if _normalized_account_name(request.account_name) != _normalized_account_name(
            resolved.account_name
        ):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="The confirmed account name does not match the verified bank account name.",
            )
        verified_account_name = resolved.account_name
        account_validation_status = "verified"
        provider_name = getattr(provider, "name", "unknown")
        account_name_source = provider_name
        payout_provider = provider_name

    beneficiary = Beneficiary(
        user_id=current_user.id,
        name=request.name,
        category=request.category,
        bank_name=request.bank_name,
        bank_code=request.bank_code,
        account_number_encrypted=encrypt_value(request.account_number),
        account_number_last4=request.account_number[-4:],
        account_name=verified_account_name or request.account_name,
        account_name_source=account_name_source,
        narration=request.narration,
        account_validation_status=account_validation_status,
        payout_provider=payout_provider,
        provider_recipient_status=(
            "not_required" if payout_provider == "hepaid"
            else "not_created" if payout_provider == "paystack"
            else "not_created"
        ),
        account_verified_at=utc_now() if verified_account_name else None,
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
        or "bank_code" in changes
        or "account_number" in changes
        or "account_name" in changes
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
        beneficiary.payout_provider = None
        beneficiary.provider_recipient_code = None
        beneficiary.provider_recipient_status = "invalidated"
        beneficiary.provider_recipient_attempted_at = None
        beneficiary.account_verified_at = None

    for field, value in changes.items():
        if field == "account_number":
            beneficiary.account_number_encrypted = encrypt_value(value)
            beneficiary.account_number_last4 = value[-4:]

        elif field == "account_name":
            beneficiary.account_name = value
            beneficiary.account_name_source = (
                "user_provided" if value else None
            )

        elif field == "bank_code":
            beneficiary.bank_code = value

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
