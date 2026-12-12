"""Monnify bank validation adapter and fail-closed payout contract."""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Protocol

from app.core.config import settings
from app.providers.monnify import MonnifyClient, MonnifyError


class PayoutProviderError(Exception):
    def __init__(self, message: str, *, code: str = "provider_error", retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.retryable = retryable


@dataclass(frozen=True)
class ResolvedBankAccount:
    account_name: str
    account_number: str
    bank_code: str


@dataclass(frozen=True)
class ProviderRecipient:
    recipient_code: str
    name: str
    account_number_last4: str
    bank_code: str


@dataclass(frozen=True)
class ProviderTransfer:
    reference: str
    provider_code: str | None
    status: str
    amount_minor: int
    currency_code: str
    fee_minor: int = 0


class PayoutProvider(Protocol):
    name: str

    def list_banks(self) -> list[dict[str, str]]: ...
    def resolve_account(self, *, account_number: str, bank_code: str) -> ResolvedBankAccount: ...
    def create_recipient(self, *, name: str, account_number: str, bank_code: str, currency_code: str) -> ProviderRecipient: ...
    def initiate_transfer(self, *, amount_minor: int, recipient_code: str, reference: str, reason: str, currency_code: str) -> ProviderTransfer: ...
    def verify_transfer(self, *, reference: str) -> ProviderTransfer: ...
    def get_balance_minor(self, *, currency_code: str) -> int: ...


class MonnifyPayoutProvider:
    """Monnify bank directory and name enquiry; disbursement remains disabled."""

    name = "monnify"

    def __init__(self, *, client: MonnifyClient | None = None):
        if client is not None:
            self._client = client
        else:
            if not settings.monnify_api_key or not settings.monnify_secret_key:
                raise PayoutProviderError(
                    "Monnify Sandbox credentials are not configured.",
                    code="provider_not_configured",
                )
            try:
                self._client = MonnifyClient(
                    api_key=settings.monnify_api_key.get_secret_value(),
                    secret_key=settings.monnify_secret_key.get_secret_value(),
                    base_url=settings.monnify_base_url,
                )
            except (ValueError, MonnifyError) as exc:
                raise PayoutProviderError(
                    "Monnify Sandbox configuration is invalid.",
                    code="provider_not_configured",
                ) from exc

    def close(self):
        self._client.close()

    def list_banks(self) -> list[dict[str, str]]:
        try:
            response = self._client.list_banks()
        except MonnifyError as exc:
            raise PayoutProviderError(str(exc), code=exc.code, retryable=exc.retryable) from exc
        banks = []
        for item in response:
            code = item.get("code") or item.get("bankCode")
            name = item.get("name") or item.get("bankName")
            if code and name:
                banks.append({"code": str(code), "name": str(name)})
        return banks

    def resolve_account(self, *, account_number: str, bank_code: str) -> ResolvedBankAccount:
        try:
            body = self._client.validate_bank_account(
                account_number=account_number,
                bank_code=bank_code,
            )
        except (MonnifyError, ValueError) as exc:
            code = getattr(exc, "code", "invalid_account")
            retryable = bool(getattr(exc, "retryable", False))
            raise PayoutProviderError(
                "Monnify could not verify the supplied bank account.",
                code=code,
                retryable=retryable,
            ) from exc
        resolved_number = str(body.get("accountNumber") or "")
        account_name = str(body.get("accountName") or "").strip()
        resolved_bank_code = str(body.get("bankCode") or bank_code)
        if resolved_number != account_number or not account_name or resolved_bank_code != bank_code:
            raise PayoutProviderError(
                "Monnify account enquiry did not match the supplied bank details.",
                code="account_verification_failed",
            )
        return ResolvedBankAccount(
            account_name=account_name,
            account_number=resolved_number,
            bank_code=resolved_bank_code,
        )

    def create_recipient(self, **kwargs) -> ProviderRecipient:
        raise PayoutProviderError(
            "Monnify transfers do not use a separate recipient object.",
            code="recipient_provisioning_not_required",
        )

    def initiate_transfer(self, **kwargs) -> ProviderTransfer:
        raise PayoutProviderError(
            "Monnify disbursement is disabled pending OTP, funding and reconciliation acceptance.",
            code="payout_dispatch_disabled",
            retryable=False,
        )

    def verify_transfer(self, *, reference: str) -> ProviderTransfer:
        try:
            body = self._client.get_single_transfer_summary(reference=reference)
            amount = self._to_minor(body.get("amount"), allow_zero=False)
            fee = self._to_minor(body.get("fee", 0), allow_zero=True)
        except (MonnifyError, ValueError) as exc:
            raise PayoutProviderError(
                "Monnify transfer status could not be verified.",
                code=getattr(exc, "code", "invalid_transfer_response"),
                retryable=bool(getattr(exc, "retryable", False)),
            ) from exc
        returned_reference = str(body.get("reference") or "")
        currency = str(body.get("currency") or "").upper()
        raw_status = str(body.get("status") or "").strip().upper()
        status_map = {
            "SUCCESS": "success",
            "COMPLETED": "success",
            "FAILED": "failed",
            "REVERSED": "reversed",
            "PENDING": "pending",
            "AWAITING_PROCESSING": "pending",
            "IN_PROGRESS": "pending",
            "PENDING_AUTHORIZATION": "otp",
            "OTP_EMAIL_DISPATCH_FAILED": "otp",
            "RECEIVED": "received",
            "QUEUED": "queued",
        }
        if returned_reference != reference or currency != "NGN" or raw_status not in status_map:
            raise PayoutProviderError(
                "Monnify transfer status response did not match the requested transfer.",
                code="invalid_transfer_response",
            )
        if raw_status == "REVERSED":
            # Do not treat the original transfer reference as a reversal ID.
            # Monnify must return a distinct authoritative reversal reference.
            provider_code = (
                body.get("reversalReference")
                or body.get("reversalTransactionReference")
            )
        else:
            provider_code = body.get("transactionReference")
        return ProviderTransfer(
            reference=returned_reference,
            provider_code=str(provider_code) if provider_code else None,
            status=status_map[raw_status],
            amount_minor=amount,
            currency_code=currency,
            fee_minor=fee,
        )

    def get_balance_minor(self, *, currency_code: str) -> int:
        account_number = settings.monnify_disbursement_account_number
        if not account_number:
            raise PayoutProviderError(
                "Monnify disbursement source account number is not configured.",
                code="payout_balance_unavailable",
            )
        if currency_code.upper() != "NGN":
            raise PayoutProviderError(
                "Monnify disbursement wallet balance is only supported for NGN.",
                code="unsupported_currency",
            )
        try:
            body = self._client.get_disbursement_wallet_balance(
                account_number=account_number
            )
            return self._to_minor(body.get("availableBalance"), allow_zero=True)
        except (MonnifyError, ValueError) as exc:
            raise PayoutProviderError(
                "Monnify disbursement wallet balance could not be verified.",
                code=getattr(exc, "code", "invalid_balance_response"),
                retryable=bool(getattr(exc, "retryable", False)),
            ) from exc

    @staticmethod
    def _to_minor(value, *, allow_zero: bool) -> int:
        try:
            amount = Decimal(str(value))
        except (InvalidOperation, ValueError, TypeError) as exc:
            raise ValueError("Monnify returned an invalid monetary amount.") from exc
        if not amount.is_finite() or amount < 0 or (amount == 0 and not allow_zero):
            raise ValueError("Monnify returned an invalid monetary amount.")
        quantized = amount.quantize(Decimal("0.01"))
        if amount != quantized:
            raise ValueError("Monnify amount has unsupported fractional kobo.")
        return int(quantized * 100)


def get_payout_provider() -> PayoutProvider:
    if settings.payout_provider == "monnify":
        return MonnifyPayoutProvider()
    raise PayoutProviderError(
        "No payout provider is enabled.", code="provider_not_configured"
    )
