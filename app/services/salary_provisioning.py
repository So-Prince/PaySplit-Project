import hashlib
from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.salary_account import SalaryAccount, SalaryAccountStatus
from app.services.salary_account_encryption import (
    SalaryAccountEncryptionError,
    encrypt_salary_account_number,
)
from app.models.salary_provisioning import (
    SalaryProvisioningEvent,
    SalaryProvisioningEventStatus,
    SalaryProvisioningRequest,
    SalaryProvisioningStatus,
)
from app.models.user import User
from app.providers.salary_accounts.base import (
    ProviderProvisioningStatus,
    SalaryAccountProvisioningRequest as ProviderRequest,
    SalaryAccountProviderResult,
)
from app.providers.salary_accounts.factory import (
    ProviderNotConfiguredError,
    get_salary_account_provider,
)
from app.services.eligibility import (
    FinancialOperation,
    enforce_eligibility,
)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _provider_idempotency_key(
    user_id: int,
    idempotency_key: str,
) -> str:
    value = f"paysplit:{user_id}:{idempotency_key}"
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def get_provisioning_request(
    db: Session,
    user_id: int,
    request_id: int,
) -> SalaryProvisioningRequest | None:
    statement = select(SalaryProvisioningRequest).where(
        SalaryProvisioningRequest.id == request_id,
        SalaryProvisioningRequest.user_id == user_id,
    )
    return db.scalar(statement)


def get_request_by_idempotency_key(
    db: Session,
    user_id: int,
    idempotency_key: str,
) -> SalaryProvisioningRequest | None:
    statement = select(SalaryProvisioningRequest).where(
        SalaryProvisioningRequest.user_id == user_id,
        SalaryProvisioningRequest.idempotency_key == idempotency_key,
    )
    return db.scalar(statement)


def _mark_outcome_uncertain(
    db: Session,
    request_record: SalaryProvisioningRequest,
) -> SalaryProvisioningRequest:
    """
    Preserve an unresolved provider outcome without recording
    it as a confirmed provider failure.
    """
    request_record.status = SalaryProvisioningStatus.PENDING
    request_record.failure_code = None
    request_record.failure_message = None
    request_record.requires_reconciliation = True

    db.commit()
    db.refresh(request_record)
    return request_record


def _validate_provider_result(
    provider,
    result: SalaryAccountProviderResult,
    requested_currency: str,
) -> None:
    """
    Validate the provider's identity and response metadata.

    A provider response is not trusted merely because it conforms
    to the expected Python type.
    """
    expected_provider_name = getattr(provider, "provider_name", None)

    if result.currency_code.strip().upper() != requested_currency.strip().upper():
        raise ValueError("Provider returned an unexpected currency.")

    if not isinstance(expected_provider_name, str):
        raise ValueError("Provider does not declare a canonical name.")

    if result.provider_name != expected_provider_name:
        raise ValueError("Provider identity mismatch.")

    if not result.provider_request_reference.strip():
        raise ValueError("Provider request reference is missing.")

    if len(result.provider_request_reference) > 150:
        raise ValueError("Provider request reference is too long.")

    if result.status not in {
        ProviderProvisioningStatus.PENDING,
        ProviderProvisioningStatus.SUCCEEDED,
        ProviderProvisioningStatus.FAILED,
    }:
        raise ValueError("Unsupported provider provisioning status.")

    if result.status == ProviderProvisioningStatus.FAILED:
        if not result.failure_code or not result.failure_code.strip():
            raise ValueError("Provider failure code is missing.")

        if len(result.failure_code) > 100:
            raise ValueError("Provider failure code is too long.")


def create_salary_provisioning_request(
    db: Session,
    user: User,
    idempotency_key: str,
    bvn: str | None = None,
    bank_account_number: str | None = None,
    bank_code: str | None = None,
    consent_to_dva_identity_validation: bool = False,
    identity_type: str | None = None,
    identity_number: str | None = None,
) -> SalaryProvisioningRequest:
    """
    Create an idempotent salary-account provisioning request.

    HePaid returns virtual-account details synchronously when its status is
    Active; those details are encrypted and activated atomically. Other
    provider success responses remain pending until reconciled.
    """

    enforce_eligibility(
        db=db,
        user=user,
        operation=FinancialOperation.RECEIVE_SALARY,
    )

    existing_request = get_request_by_idempotency_key(
        db=db,
        user_id=user.id,
        idempotency_key=idempotency_key,
    )

    if existing_request is not None:
        return existing_request

    existing_open_request = db.scalar(
        select(SalaryProvisioningRequest).where(
            SalaryProvisioningRequest.user_id == user.id,
            SalaryProvisioningRequest.status.in_(
                [
                    SalaryProvisioningStatus.PENDING,
                    SalaryProvisioningStatus.SUCCEEDED,
                ]
            ),
        )
    )

    if existing_open_request is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "A salary-account provisioning request is already "
                "pending or completed. Please wait for reconciliation."
            ),
        )

    try:
        provider = get_salary_account_provider()
    except ProviderNotConfiguredError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Salary-account provisioning is currently unavailable.",
        )
    provider_name = getattr(provider, "provider_name", None)

    if (
        not isinstance(provider_name, str)
        or not provider_name.strip()
        or len(provider_name.strip()) > 100
        ):
        raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Salary-account provisioning is currently unavailable.",
    )

    provider_name = provider_name.strip()

    # PaySplit is confirmed to operate under Paystack's Financial Services
    # category. Paystack requires BVN + a bank account linked to that BVN
    # before DVA assignment. These values are request-scoped only.
    if provider_name == "hepaid":
        if consent_to_dva_identity_validation is not True:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Explicit consent is required for HePaid BVN/NIN validation.",
            )
        if identity_type not in {"BVN", "NIN"} or not isinstance(identity_number, str) or len(identity_number) != 11 or not identity_number.isdigit():
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="HePaid virtual-account provisioning requires an 11-digit BVN or NIN.",
            )

    if provider_name == "paystack":
        if consent_to_dva_identity_validation is not True:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Explicit consent is required for Paystack identity validation.",
            )
        if not all(
            isinstance(value, str) and value.strip()
            for value in (bvn, bank_account_number, bank_code)
        ):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    "Paystack Financial Services onboarding requires a BVN, "
                    "a bank account number linked to that BVN, and its bank code."
                ),
            )

    existing_account = db.scalar(
        select(SalaryAccount).where(
            SalaryAccount.user_id == user.id,
            SalaryAccount.status.in_(
                [
                    SalaryAccountStatus.PENDING,
                    SalaryAccountStatus.ACTIVE,
                ]
            ),
        )
    )

    if existing_account is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="You already have a pending or active salary account.",
        )

    is_simulated = provider_name == "paysplit_simulation"

    provisioning_request = SalaryProvisioningRequest(
        user_id=user.id,
        idempotency_key=idempotency_key,
        provider_name=provider_name,
        status=SalaryProvisioningStatus.PENDING,
        is_simulated=is_simulated,    )

    db.add(provisioning_request)

    try:
        db.commit()
        db.refresh(provisioning_request)
    except IntegrityError:
        db.rollback()

        existing_request = get_request_by_idempotency_key(
            db=db,
            user_id=user.id,
            idempotency_key=idempotency_key,
        )

        if existing_request is not None:
            return existing_request

        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A conflicting provisioning request already exists.",
        )

    provider_request = ProviderRequest(
        user_reference=str(user.id),
        idempotency_key=_provider_idempotency_key(
            user.id,
            idempotency_key,
        ),
        currency_code=settings.salary_account_currency_code,
        email=user.email,
        first_name=user.first_name,
        last_name=user.last_name,
        phone_number=user.phone_number,
        bvn=bvn,
        identity_type=identity_type,
        identity_number=identity_number,
        bank_account_number=bank_account_number,
        bank_code=bank_code,
        consent_to_dva_identity_validation=consent_to_dva_identity_validation,
    )

    result = None

    try:
        result = provider.request_salary_account(provider_request)

        if not isinstance(result, SalaryAccountProviderResult):
            raise ValueError("Provider returned an invalid response.")

        _validate_provider_result(
        provider,
        result,
        settings.salary_account_currency_code,
        )

    except Exception as exc:
        # Preserve only an opaque provider reference when available.
        # Provider adapters must never attach raw BVN or bank details here.
        safe_reference = None
        if (
            isinstance(result, SalaryAccountProviderResult)
            and result.provider_name == provider_name
        ):
            safe_reference = result.provider_request_reference
        else:
            safe_reference = getattr(exc, "provider_request_reference", None)

        if (
            isinstance(safe_reference, str)
            and safe_reference.strip()
            and len(safe_reference) <= 150
        ):
            provisioning_request.provider_request_reference = safe_reference

        return _mark_outcome_uncertain(
            db,
            provisioning_request,
        )

    provisioning_request.provider_name = result.provider_name
    provisioning_request.provider_request_reference = (
        result.provider_request_reference
    )
    provisioning_request.is_simulated = result.is_simulated

    if result.status == ProviderProvisioningStatus.FAILED:
        provisioning_request.status = SalaryProvisioningStatus.FAILED
        provisioning_request.failure_code = result.failure_code[:100]
        provisioning_request.failure_message = (
            "The provider reported that provisioning failed."
        )
        provisioning_request.requires_reconciliation = False
        provisioning_request.completed_at = utc_now()

    elif result.status == ProviderProvisioningStatus.PENDING:
        provisioning_request.status = SalaryProvisioningStatus.PENDING
        provisioning_request.failure_code = None
        provisioning_request.failure_message = None
        provisioning_request.requires_reconciliation = provider_name == "hepaid"

    elif result.status == ProviderProvisioningStatus.SUCCEEDED:
        if provider_name == "hepaid":
            try:
                encrypted_number = encrypt_salary_account_number(result.account_number)
            except SalaryAccountEncryptionError:
                # The provider may already have created the account. Preserve
                # the unresolved outcome and never issue another create call.
                provisioning_request.status = SalaryProvisioningStatus.PENDING
                provisioning_request.requires_reconciliation = True
                provisioning_request.failure_code = None
                provisioning_request.failure_message = None
            else:
                db.add(SalaryAccount(
                    user_id=user.id,
                    provider_name="hepaid",
                    provider_account_reference=result.provider_account_reference,
                    bank_name=result.bank_name,
                    account_name=result.account_name,
                    account_number_encrypted=encrypted_number,
                    account_number_last4=result.account_number[-4:],
                    currency_code=result.currency_code,
                    status=SalaryAccountStatus.ACTIVE,
                    provisioned_at=utc_now(),
                ))
                provisioning_request.status = SalaryProvisioningStatus.SUCCEEDED
                provisioning_request.failure_code = None
                provisioning_request.failure_message = None
                provisioning_request.requires_reconciliation = False
                provisioning_request.completed_at = utc_now()
        else:
            # Other providers must not activate an account from an
            # unverified synchronous response.
            provisioning_request.status = SalaryProvisioningStatus.PENDING
            provisioning_request.failure_code = None
            provisioning_request.failure_message = None
            provisioning_request.requires_reconciliation = True

    try:
        db.commit()
        db.refresh(provisioning_request)

    except Exception:
        db.rollback()

        # Best-effort recovery: preserve the unresolved outcome
        # if the database becomes available again.
        try:
            uncertain_request = db.get(
                SalaryProvisioningRequest,
                provisioning_request.id,
            )

            if uncertain_request is not None:
                _mark_outcome_uncertain(
                    db,
                    uncertain_request,
                )

        except Exception:
            db.rollback()

        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "The provisioning outcome could not be fully recorded. "
                "Do not submit another provisioning request. "
                "Reconciliation is required."
            ),
        )

    return provisioning_request


def reconcile_hepaid_salary_provisioning_request(
    db: Session,
    *,
    request_id: int,
) -> SalaryProvisioningRequest:
    """Reconcile one unresolved HePaid virtual-account request by reference.

    This is a read-only provider lookup. It never repeats account creation.
    """
    request_record = db.scalar(
        select(SalaryProvisioningRequest)
        .where(SalaryProvisioningRequest.id == request_id)
        .with_for_update()
    )
    if request_record is None:
        raise ValueError("Salary provisioning request was not found.")
    if request_record.provider_name != "hepaid":
        raise ValueError("Only HePaid provisioning requests can use this reconciler.")
    if request_record.status != SalaryProvisioningStatus.PENDING:
        return request_record
    if not request_record.requires_reconciliation:
        return request_record
    reference = request_record.provider_request_reference
    if not isinstance(reference, str) or not reference:
        raise ValueError("HePaid provisioning reference is missing.")

    provider = get_salary_account_provider()
    try:
        account = provider.get_virtual_account(reference)
    except Exception:
        db.rollback()
        raise
    finally:
        close = getattr(provider, "close", None)
        if callable(close):
            close()

    if account.reference != reference or account.currency_code != "NGN":
        raise ValueError("HePaid virtual-account lookup returned mismatched identity or currency.")

    if account.status == "Pending":
        return request_record

    if account.status in {"Failed", "Deallocated"}:
        request_record.status = SalaryProvisioningStatus.FAILED
        request_record.failure_code = "hepaid_virtual_account_failed"
        request_record.failure_message = (
            "HePaid reported that the virtual account is no longer available."
        )
        request_record.requires_reconciliation = False
        request_record.completed_at = utc_now()
        db.commit()
        db.refresh(request_record)
        return request_record

    if account.status != "Active" or not account.accounts:
        raise ValueError("HePaid marked the virtual account active without account details.")

    bank_account = account.accounts[0]
    account_number = bank_account.get("accountNumber", "")
    bank_name = bank_account.get("bankName", "")
    account_name = bank_account.get("accountName", "")
    if (
        len(account_number) != 10 or not account_number.isdigit()
        or not bank_name.strip() or not account_name.strip()
    ):
        raise ValueError("HePaid returned incomplete active virtual-account details.")

    existing_account = db.scalar(
        select(SalaryAccount).where(
            SalaryAccount.provider_name == "hepaid",
            SalaryAccount.provider_account_reference == reference,
        )
    )
    if existing_account is not None:
        if existing_account.user_id != request_record.user_id:
            raise ValueError("HePaid virtual account is already associated with another user.")
        if existing_account.status != SalaryAccountStatus.ACTIVE:
            raise ValueError("Existing HePaid salary account is not active.")
        request_record.status = SalaryProvisioningStatus.SUCCEEDED
        request_record.requires_reconciliation = False
        request_record.completed_at = request_record.completed_at or utc_now()
        db.commit()
        db.refresh(request_record)
        return request_record

    encrypted_number = encrypt_salary_account_number(account_number)
    db.add(SalaryAccount(
        user_id=request_record.user_id,
        provider_name="hepaid",
        provider_account_reference=reference,
        bank_name=bank_name,
        account_name=account_name,
        account_number_encrypted=encrypted_number,
        account_number_last4=account_number[-4:],
        currency_code=account.currency_code,
        status=SalaryAccountStatus.ACTIVE,
        provisioned_at=utc_now(),
    ))
    request_record.status = SalaryProvisioningStatus.SUCCEEDED
    request_record.failure_code = None
    request_record.failure_message = None
    request_record.requires_reconciliation = False
    request_record.completed_at = utc_now()
    db.commit()
    db.refresh(request_record)
    return request_record


def record_salary_provisioning_event(
    db: Session,
    *,
    provider_name: str,
    event_reference: str,
    event_type: str,
    provisioning_request_id: int | None = None,
    is_simulated: bool = False,
) -> tuple[SalaryProvisioningEvent, bool]:
    """
    Persist provider-event metadata idempotently.

    Simulated events are marked ignored. Genuine events remain
    received until authenticated event processing is implemented.

    This function never activates a SalaryAccount.
    """

    existing_event = db.scalar(
        select(SalaryProvisioningEvent).where(
            SalaryProvisioningEvent.provider_name == provider_name,
            SalaryProvisioningEvent.event_reference == event_reference,
        )
    )

    if existing_event is not None:
        return existing_event, False

    if provisioning_request_id is not None:
        request_record = db.get(
            SalaryProvisioningRequest,
            provisioning_request_id,
        )

        if request_record is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Provisioning request not found.",
            )

        if request_record.provider_name != provider_name:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Provider does not match the provisioning request.",
            )

    now = utc_now()

    event = SalaryProvisioningEvent(
        provisioning_request_id=provisioning_request_id,
        provider_name=provider_name,
        event_reference=event_reference,
        event_type=event_type,
        processing_status=(
            SalaryProvisioningEventStatus.IGNORED
            if is_simulated
            else SalaryProvisioningEventStatus.RECEIVED
        ),
        is_simulated=is_simulated,
        processed_at=now if is_simulated else None,
    )

    db.add(event)

    try:
        db.commit()
        db.refresh(event)
        return event, True

    except IntegrityError:
        db.rollback()

        existing_event = db.scalar(
            select(SalaryProvisioningEvent).where(
                SalaryProvisioningEvent.provider_name == provider_name,
                SalaryProvisioningEvent.event_reference == event_reference,
            )
        )

        if existing_event is not None:
            return existing_event, False

        raise