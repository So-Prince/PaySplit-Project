"""HePaid virtual-account provisioning adapter."""
import hashlib

from app.providers.hepaid import HePaidClient, HePaidError
from app.providers.salary_accounts.base import (
    ProviderProvisioningStatus,
    SalaryAccountProvisioningRequest,
    SalaryAccountProviderResult,
)


class HePaidSalaryAccountProvider:
    provider_name = "hepaid"

    def __init__(self, *, client: HePaidClient | None = None):
        if client is not None:
            self._client = client
        else:
            from app.core.config import settings
            if settings.hepaid_secret_key is None:
                raise RuntimeError("HEPAID_SECRET_KEY is not configured.")
            self._client = HePaidClient(
                secret_key=settings.hepaid_secret_key.get_secret_value(),
                base_url=settings.hepaid_base_url,
            )

    def close(self) -> None:
        self._client.close()

    def get_virtual_account(self, reference: str):
        """Return the latest provider state for a previously-created account."""
        return self._client.get_virtual_account(reference=reference)

    def request_salary_account(
        self, request: SalaryAccountProvisioningRequest
    ) -> SalaryAccountProviderResult:
        digest = hashlib.sha256(
            f"paysplit:hepaid:salary:{request.user_reference}:{request.idempotency_key}".encode()
        ).hexdigest()
        reference = f"ps_salary_{request.user_reference}_{digest[:20]}"
        identity = None
        if request.identity_number:
            # Forward the already selected BVN/NIN type with the number so
            # HePaid can apply the correct identity-validation path.
            identity = {
                "number": request.identity_number,
                "type": request.identity_type,
            }

        try:
            account = self._client.create_virtual_account(
                reference=reference,
                customer_email=request.email or "",
                customer_name=" ".join(
                    value for value in (request.first_name, request.last_name) if value
                ) or None,
                external_id=request.user_reference,
                idempotency_key=request.idempotency_key,
                identity=identity,
                currency=request.currency_code,
                metadata={"paysplit_user_id": request.user_reference},
            )
        except HePaidError as exc:
            # Definitive 4xx validation/business rejections are terminal for
            # this idempotency key. Persist a failed request so the user can
            # correct the input and submit a new key. Ambiguous/transient
            # outcomes remain unresolved and must not trigger a second create.
            if exc.retryable or exc.code in {
                "provider_outcome_unknown",
                "idempotency_in_progress",
                "idempotency_key_reused",
                "duplicate_reference",
            }:
                raise RuntimeError(
                    f"HePaid virtual-account outcome requires reconciliation: {exc.code}"
                ) from exc
            return SalaryAccountProviderResult(
                provider_name=self.provider_name,
                status=ProviderProvisioningStatus.FAILED,
                provider_request_reference=reference,
                currency_code=request.currency_code,
                failure_code=f"hepaid_{exc.code}"[:100],
                failure_message="HePaid rejected the virtual-account provisioning request.",
            )

        if account.reference != reference or account.currency_code != request.currency_code.upper():
            raise RuntimeError("HePaid virtual-account response did not match the request.")

        if account.status in {"Failed", "Deallocated"}:
            return SalaryAccountProviderResult(
                provider_name=self.provider_name,
                status=ProviderProvisioningStatus.FAILED,
                provider_request_reference=reference,
                currency_code=request.currency_code,
                failure_code="hepaid_virtual_account_failed",
                failure_message="HePaid could not provision the virtual account.",
            )

        if account.status != "Active":
            return SalaryAccountProviderResult(
                provider_name=self.provider_name,
                status=ProviderProvisioningStatus.PENDING,
                provider_request_reference=reference,
                currency_code=request.currency_code,
            )

        if not account.accounts:
            raise RuntimeError("HePaid marked the virtual account active without bank details.")
        bank_account = account.accounts[0]
        account_number = bank_account.get("accountNumber", "")
        bank_name = bank_account.get("bankName", "")
        account_name = bank_account.get("accountName", "")
        if (
            len(account_number) != 10 or not account_number.isdigit()
            or not bank_name.strip() or not account_name.strip()
        ):
            raise RuntimeError("HePaid returned incomplete active virtual-account details.")

        return SalaryAccountProviderResult(
            provider_name=self.provider_name,
            status=ProviderProvisioningStatus.SUCCEEDED,
            provider_request_reference=reference,
            provider_account_reference=reference,
            bank_name=bank_name,
            account_name=account_name,
            account_number=account_number,
            currency_code=account.currency_code,
        )
