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
    decrypt_salary_account_number,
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


def record_salary_provisioning_event(
    db: Session,
    *,
    provider_name: str,
    event_reference: str,
    event_type: str,
    is_simulated: bool = False,
) -> tuple[SalaryProvisioningEvent, bool]:
    """Persist provider event metadata once; never persist raw payloads."""
    if not provider_name or len(provider_name) > 100:
        raise ValueError("A valid provider name is required.")
    if not event_reference or len(event_reference) > 150:
        raise ValueError("A valid provider event reference is required.")
    if not event_type or len(event_type) > 100:
        raise ValueError("A valid provider event type is required.")

    existing = db.scalar(
        select(SalaryProvisioningEvent).where(
            SalaryProvisioningEvent.provider_name == provider_name,
            SalaryProvisioningEvent.event_reference == event_reference,
        )
    )
    if existing is not None:
        return existing, False

    event = SalaryProvisioningEvent(
        provider_name=provider_name,
        event_reference=event_reference,
        event_type=event_type,
        is_simulated=is_simulated,
        processing_status=(
            SalaryProvisioningEventStatus.IGNORED
            if is_simulated
            else SalaryProvisioningEventStatus.RECEIVED
        ),
        processed_at=utc_now() if is_simulated else None,
    )
    db.add(event)
    try:
        db.commit()
        db.refresh(event)
        return event, True
    except IntegrityError:
        db.rollback()
        existing = db.scalar(
            select(SalaryProvisioningEvent).where(
                SalaryProvisioningEvent.provider_name == provider_name,
                SalaryProvisioningEvent.event_reference == event_reference,
            )
        )
        if existing is not None:
            return existing, False
        raise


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
    consent_to_dva_identity_validation: bool = False,
    identity_type: str | None = None,
    identity_number: str | None = None,
) -> SalaryProvisioningRequest:
    """
    Create an idempotent salary-account provisioning request.

    Monnify reserved-account details are read back from the provider before
    they are encrypted and activated.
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

    if provider_name == "monnify":
        if consent_to_dva_identity_validation is not True:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Explicit consent is required for Monnify BVN/NIN validation.",
            )
        if identity_type not in {"BVN", "NIN"} or not isinstance(identity_number, str) or len(identity_number) != 11 or not identity_number.isdigit():
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Monnify DVA provisioning requires an 11-digit BVN or NIN.",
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
        identity_type=identity_type,
        identity_number=identity_number,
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
        provisioning_request.requires_reconciliation = provider_name == "monnify"

    elif result.status == ProviderProvisioningStatus.SUCCEEDED:
        if provider_name == "monnify":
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
                    provider_name="monnify",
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




def reconcile_monnify_salary_provisioning_request(
    db: Session,
    *,
    request_id: int,
    provider=None,
) -> SalaryProvisioningRequest:
    """Reconcile one uncertain DVA using a read-only Monnify lookup."""
    request_record = db.scalar(
        select(SalaryProvisioningRequest)
        .where(SalaryProvisioningRequest.id == request_id)
        .with_for_update()
    )
    if request_record is None:
        raise ValueError("Salary provisioning request was not found.")
    if (
        request_record.provider_name != "monnify"
        or request_record.status != SalaryProvisioningStatus.PENDING
        or not request_record.requires_reconciliation
        or not request_record.provider_request_reference
    ):
        return request_record

    reference = request_record.provider_request_reference
    user_id = request_record.user_id
    currency_code = settings.salary_account_currency_code
    db.commit()  # release row locks before the provider read

    owns_provider = provider is None
    active_provider = provider
    try:
        if active_provider is None:
            active_provider = get_salary_account_provider()
        if getattr(active_provider, "provider_name", None) != "monnify":
            raise ValueError("Monnify reconciliation requires the Monnify provider.")
        result = active_provider.reconcile_reserved_account(reference, currency_code)
    except Exception:
        db.rollback()
        # The lookup may be temporarily unavailable. Keep the request pending
        # and unresolved; never issue another create operation or mark failed.
        current = db.get(SalaryProvisioningRequest, request_id)
        if current is None:
            raise
        return current
    finally:
        if owns_provider and active_provider is not None:
            close = getattr(active_provider, "close", None)
            if close:
                close()

    if result is None:
        current = db.get(SalaryProvisioningRequest, request_id)
        if current is None:
            raise ValueError("Salary provisioning request disappeared during reconciliation.")
        return current
    _validate_provider_result(active_provider, result, currency_code)
    if result.status != ProviderProvisioningStatus.SUCCEEDED:
        current = db.get(SalaryProvisioningRequest, request_id)
        if current is None:
            raise ValueError("Salary provisioning request disappeared during reconciliation.")
        return current

    try:
        encrypted_number = encrypt_salary_account_number(result.account_number)
    except SalaryAccountEncryptionError:
        current = db.get(SalaryProvisioningRequest, request_id)
        if current is None:
            raise
        return current

    request_record = db.scalar(
        select(SalaryProvisioningRequest)
        .where(SalaryProvisioningRequest.id == request_id)
        .with_for_update()
    )
    if (
        request_record is None
        or request_record.status != SalaryProvisioningStatus.PENDING
        or request_record.provider_request_reference != reference
        or not request_record.requires_reconciliation
    ):
        db.rollback()
        if request_record is None:
            raise ValueError("Salary provisioning request disappeared during reconciliation.")
        return request_record

    existing_account = db.scalar(
        select(SalaryAccount)
        .where(
            SalaryAccount.provider_name == "monnify",
            SalaryAccount.provider_account_reference == reference,
        )
        .with_for_update()
    )
    if existing_account is not None:
        try:
            existing_number = decrypt_salary_account_number(
                existing_account.account_number_encrypted
            )
        except SalaryAccountEncryptionError as exc:
            raise ValueError("Existing Monnify salary account cannot be verified.") from exc
        if (
            existing_account.user_id != user_id
            or existing_number != result.account_number
            or existing_account.bank_name != result.bank_name
            or existing_account.account_name != result.account_name
            or existing_account.currency_code != result.currency_code
            or existing_account.status != SalaryAccountStatus.ACTIVE
        ):
            raise ValueError("Existing Monnify salary account conflicts with verified provider details.")
    else:
        db.add(SalaryAccount(
            user_id=user_id,
            provider_name="monnify",
            provider_account_reference=reference,
            bank_name=result.bank_name,
            account_name=result.account_name,
            account_number_encrypted=encrypted_number,
            account_number_last4=result.account_number[-4:],
            currency_code=result.currency_code,
            status=SalaryAccountStatus.ACTIVE,
            provisioned_at=utc_now(),
        ))

    request_record.status = SalaryProvisioningStatus.SUCCEEDED
    request_record.requires_reconciliation = False
    request_record.failure_code = None
    request_record.failure_message = None
    request_record.completed_at = utc_now()
    db.commit()
    db.refresh(request_record)
    return request_record
