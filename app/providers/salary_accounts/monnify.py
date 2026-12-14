"""Monnify Sandbox reserved-account provisioning adapter."""
import hashlib

from app.core.config import settings
from app.providers.monnify import MonnifyClient, MonnifyError
from app.providers.salary_accounts.base import (
    ProviderProvisioningStatus,
    SalaryAccountProvisioningRequest,
    SalaryAccountProviderResult,
)


class MonnifyProvisioningOutcomeUnknown(RuntimeError):
    def __init__(self, message: str, *, provider_request_reference: str):
        super().__init__(message)
        self.provider_request_reference = provider_request_reference


class MonnifySalaryAccountProvider:
    provider_name = "monnify"

    def __init__(self, *, client: MonnifyClient | None = None):
        if client is not None:
            self._client = client
        else:
            if not settings.monnify_api_key or not settings.monnify_secret_key:
                raise RuntimeError("Monnify Sandbox credentials are not configured.")
            self._client = MonnifyClient(
                api_key=settings.monnify_api_key.get_secret_value(),
                secret_key=settings.monnify_secret_key.get_secret_value(),
                base_url=settings.monnify_base_url,
            )

    def close(self) -> None:
        self._client.close()

    @staticmethod
    def _extract_details(body: dict, reference: str, currency: str):
        """Normalize Monnify reserved-account responses without trusting partial data.

        Monnify documents account details under accounts and returns
        the reserved-account status at the response-body level. Some
        account lookup responses may expose a single account at the top
        level, so support both forms while requiring an ACTIVE status.
        """
        if str(body.get("accountReference") or "") != reference:
            raise MonnifyError("Reserved-account reference did not match.", code="response_mismatch")
        if str(body.get("currencyCode") or "").upper() != currency.upper():
            raise MonnifyError("Reserved-account currency did not match.", code="response_mismatch")

        account_status = str(body.get("status") or body.get("accountStatus") or "").strip().upper()
        if account_status != "ACTIVE":
            return None

        accounts = body.get("accounts")
        candidates = accounts if isinstance(accounts, list) else []
        if not candidates and any(
            body.get(key) for key in ("accountNumber", "bankName", "accountName")
        ):
            candidates = [body]

        # Monnify's reserved-account name is also present at the parent
        # level; use it only when an individual bank account omits its name.
        parent_account_name = str(body.get("accountName") or "").strip()
        for item in candidates:
            if not isinstance(item, dict):
                continue
            number = str(item.get("accountNumber") or "").strip()
            bank = str(item.get("bankName") or body.get("bankName") or "").strip()
            name = str(item.get("accountName") or parent_account_name).strip()
            if len(number) == 10 and number.isdigit() and bank and name:
                return number, bank, name
        return None

    def reconcile_reserved_account(self, reference: str, currency_code: str) -> SalaryAccountProviderResult | None:
        """Read an existing reserved account without creating or mutating it."""
        body = self._client.get_reserved_account(reference)
        details = self._extract_details(body, reference, currency_code)
        if details is None:
            return None
        number, bank, account_name = details
        return SalaryAccountProviderResult(
            provider_name=self.provider_name,
            status=ProviderProvisioningStatus.SUCCEEDED,
            provider_request_reference=reference,
            provider_account_reference=reference,
            bank_name=bank,
            account_name=account_name,
            account_number=number,
            currency_code=currency_code,
        )

    def request_salary_account(self, request: SalaryAccountProvisioningRequest) -> SalaryAccountProviderResult:
        if request.identity_type not in {"BVN", "NIN"} or not request.identity_number or len(request.identity_number) != 11 or not request.identity_number.isdigit():
            raise ValueError("Monnify DVA provisioning requires one valid 11-digit BVN or NIN.")
        if request.consent_to_dva_identity_validation is not True:
            raise ValueError("Explicit consent is required for identity validation.")
        if not request.email or not request.email.strip():
            raise ValueError("A verified customer email is required.")
        if not settings.monnify_contract_code:
            raise RuntimeError("MONNIFY_CONTRACT_CODE is not configured.")
        digest = hashlib.sha256(
            f"paysplit:monnify:dva:{request.user_reference}:{request.idempotency_key}".encode()
        ).hexdigest()
        reference = f"ps_dva_{request.user_reference}_{digest[:20]}"
        customer_name = " ".join(x for x in (request.first_name, request.last_name) if x).strip()
        if not customer_name:
            raise ValueError("Customer name is required.")
        try:
            self._client.reserve_account(
                account_reference=reference,
                account_name=f"PaySplit {request.user_reference}"[:50],
                customer_email=request.email,
                customer_name=customer_name,
                contract_code=settings.monnify_contract_code,
                currency_code=request.currency_code,
                identity_type=request.identity_type,
                identity_number=request.identity_number,
            )
        except MonnifyError as exc:
            if exc.code == "outcome_unknown" or exc.retryable:
                raise MonnifyProvisioningOutcomeUnknown(
                    "Monnify DVA creation outcome is uncertain; reconcile before any retry.",
                    provider_request_reference=reference,
                ) from exc
            return SalaryAccountProviderResult(
                provider_name=self.provider_name,
                status=ProviderProvisioningStatus.FAILED,
                provider_request_reference=reference,
                currency_code=request.currency_code,
                failure_code=f"monnify_{exc.code}"[:100],
                failure_message="Monnify rejected the reserved-account request.",
            )

        # Once the create request has succeeded, every read-after-write
        # failure is ambiguous. Never convert it to FAILED: the DVA may
        # already exist at Monnify and must be reconciled by this reference.
        try:
            verified = self._client.get_reserved_account(reference)
        except MonnifyError as exc:
            raise MonnifyProvisioningOutcomeUnknown(
                "Monnify accepted DVA creation but read-back failed; reconcile this reference before any retry.",
                provider_request_reference=reference,
            ) from exc
        details = self._extract_details(verified, reference, request.currency_code)
        if details is None:
            return SalaryAccountProviderResult(
                provider_name=self.provider_name,
                status=ProviderProvisioningStatus.PENDING,
                provider_request_reference=reference,
                currency_code=request.currency_code,
            )
        number, bank, account_name = details
        return SalaryAccountProviderResult(
            provider_name=self.provider_name,
            status=ProviderProvisioningStatus.SUCCEEDED,
            provider_request_reference=reference,
            provider_account_reference=reference,
            bank_name=bank,
            account_name=account_name,
            account_number=number,
            currency_code=request.currency_code,
        )
