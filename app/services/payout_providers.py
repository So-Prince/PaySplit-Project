import re
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from app.core.config import settings
from app.providers.hepaid import HePaidClient, HePaidError


class PayoutProviderError(Exception):
    """Safe, provider-neutral error raised by a payout adapter."""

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
    def create_recipient(
        self, *, name: str, account_number: str, bank_code: str, currency_code: str
    ) -> ProviderRecipient: ...
    def initiate_transfer(
        self, *, amount_minor: int, recipient_code: str, reference: str,
        reason: str, currency_code: str
    ) -> ProviderTransfer: ...
    def verify_transfer(self, *, reference: str) -> ProviderTransfer: ...
    def get_balance_minor(self, *, currency_code: str) -> int: ...


class PaystackProvider:
    """
    Paystack implementation of the provider-neutral payout contract.

    This adapter performs provider API calls only. It does not mutate the
    PaySplit ledger or decide whether a payout is financially settled.
    """

    name = "paystack"

    def __init__(
        self,
        *,
        secret_key: str | None = None,
        base_url: str | None = None,
        timeout_seconds: float = 15.0,
        transport: httpx.BaseTransport | None = None,
    ):
        configured_secret = (
            secret_key
            if secret_key is not None
            else (
                settings.paystack_secret_key.get_secret_value()
                if settings.paystack_secret_key
                else None
            )
        )
        if not configured_secret:
            raise PayoutProviderError(
                "Paystack is not configured.", code="provider_not_configured"
            )

        self._base_url = (base_url or settings.paystack_base_url).rstrip("/")
        self._client = httpx.Client(
            base_url=self._base_url,
            timeout=httpx.Timeout(timeout_seconds),
            headers={
                "Authorization": f"Bearer {configured_secret}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        try:
            response = self._client.request(method, path, **kwargs)
            payload = response.json()
        except httpx.RequestError as exc:
            # A timeout/network failure after a transfer POST is ambiguous.
            # Callers must reconcile by the same reference before retrying.
            raise PayoutProviderError(
                "Paystack request outcome is unknown.",
                code="provider_outcome_unknown",
                retryable=False,
            ) from exc
        except ValueError as exc:
            if method == "POST" and path in {"/transfer", "/transferrecipient"}:
                raise PayoutProviderError(
                    "Paystack operation response is unreadable; reconcile the provider record before retrying.",
                    code="provider_outcome_unknown",
                    retryable=False,
                ) from exc
            raise PayoutProviderError(
                "Paystack returned an unreadable response.",
                code="provider_invalid_response",
                retryable=False,
            ) from exc

        if not isinstance(payload, dict):
            raise PayoutProviderError(
                "Paystack returned an invalid response.",
                code="provider_invalid_response",
            )

        if response.is_error or payload.get("status") is not True:
            message = str(payload.get("message") or "Paystack request failed.")
            # A 5xx response to transfer initiation may arrive after the
            # provider has accepted the instruction. Never retry it blindly.
            if (
                method == "POST"
                and path in {"/transfer", "/transferrecipient"}
                and response.status_code >= 500
            ):
                raise PayoutProviderError(
                    "Paystack operation outcome is unknown; reconcile the provider record before retrying.",
                    code="provider_outcome_unknown",
                    retryable=False,
                )
            # Do not expose arbitrary provider response bodies to clients/logs.
            raise PayoutProviderError(
                message[:200],
                code="provider_rejected",
                retryable=False,
            )

        data = payload.get("data")
        if not isinstance(data, dict) and path not in {"/bank", "/balance"}:
            if method == "POST" and path == "/transferrecipient":
                raise PayoutProviderError(
                    "Paystack recipient creation response is incomplete; reconcile before retrying.",
                    code="provider_outcome_unknown",
                    retryable=False,
                )
            raise PayoutProviderError(
                "Paystack response did not contain the expected data.",
                code="provider_invalid_response",
            )
        return payload

    def list_banks(self) -> list[dict[str, str]]:
        payload = self._request(
            "GET",
            "/bank",
            params={"country": "nigeria", "perPage": 100},
        )
        data = payload.get("data")
        if not isinstance(data, list):
            raise PayoutProviderError(
                "Paystack returned an invalid bank list.",
                code="provider_invalid_response",
            )
        banks = []
        for item in data:
            if not isinstance(item, dict):
                continue
            code = item.get("code")
            name = item.get("name")
            if code and name:
                banks.append({"code": str(code), "name": str(name)})
        return banks

    def resolve_account(
        self, *, account_number: str, bank_code: str
    ) -> ResolvedBankAccount:
        payload = self._request(
            "GET",
            "/bank/resolve",
            params={
                "account_number": account_number,
                "bank_code": bank_code,
            },
        )
        data = payload["data"]
        resolved_number = str(data.get("account_number") or "")
        account_name = str(data.get("account_name") or "").strip()
        if resolved_number != account_number or not account_name:
            raise PayoutProviderError(
                "Paystack could not verify the supplied bank account.",
                code="account_verification_failed",
            )
        return ResolvedBankAccount(
            account_name=account_name,
            account_number=resolved_number,
            bank_code=bank_code,
        )

    def create_recipient(
        self, *, name: str, account_number: str, bank_code: str, currency_code: str
    ) -> ProviderRecipient:
        if currency_code.upper() != "NGN":
            raise PayoutProviderError(
                "The Paystack Nigeria payout adapter currently supports NGN only.",
                code="unsupported_currency",
            )
        payload = self._request(
            "POST",
            "/transferrecipient",
            json={
                "type": "nuban",
                "name": name,
                "account_number": account_number,
                "bank_code": bank_code,
                "currency": "NGN",
            },
        )
        data = payload["data"]
        recipient_code = str(data.get("recipient_code") or "")
        if not recipient_code:
            raise PayoutProviderError(
                "Paystack did not return a recipient reference; reconcile before retrying.",
                code="provider_outcome_unknown",
                retryable=False,
            )
        return ProviderRecipient(
            recipient_code=recipient_code,
            name=str(data.get("name") or name),
            account_number_last4=account_number[-4:],
            bank_code=bank_code,
        )

    def initiate_transfer(
        self, *, amount_minor: int, recipient_code: str, reference: str,
        reason: str, currency_code: str
    ) -> ProviderTransfer:
        if currency_code.upper() != "NGN":
            raise PayoutProviderError(
                "The Paystack Nigeria payout adapter currently supports NGN only.",
                code="unsupported_currency",
            )
        if amount_minor <= 0:
            raise PayoutProviderError(
                "Transfer amount must be positive.", code="invalid_amount"
            )
        if not re.fullmatch(r"[a-z0-9_-]{16,50}", reference):
            raise PayoutProviderError(
                "Transfer reference must be 16–50 lowercase letters, digits, underscores or hyphens.",
                code="invalid_reference",
            )
        payload = self._request(
            "POST",
            "/transfer",
            json={
                "source": "balance",
                "amount": amount_minor,
                "recipient": recipient_code,
                "reason": reason[:100],
                "reference": reference,
                "currency": "NGN",
            },
        )
        data = payload["data"]
        return ProviderTransfer(
            reference=str(data.get("reference") or reference),
            provider_code=str(data.get("transfer_code") or "") or None,
            status=str(data.get("status") or "pending").lower(),
            amount_minor=amount_minor,
            currency_code="NGN",
        )

    def verify_transfer(self, *, reference: str) -> ProviderTransfer:
        payload = self._request("GET", f"/transfer/verify/{reference}")
        data = payload["data"]
        amount = int(data.get("amount") or 0)
        return ProviderTransfer(
            reference=str(data.get("reference") or reference),
            provider_code=str(data.get("transfer_code") or "") or None,
            status=str(data.get("status") or "pending").lower(),
            amount_minor=amount,
            currency_code=str(data.get("currency") or "NGN").upper(),
        )

    def get_balance_minor(self, *, currency_code: str) -> int:
        payload = self._request("GET", "/balance")
        data = payload["data"]
        if not isinstance(data, list):
            raise PayoutProviderError(
                "Paystack returned an invalid balance response.",
                code="provider_invalid_response",
            )
        for item in data:
            if (
                isinstance(item, dict)
                and str(item.get("currency") or "").upper() == currency_code.upper()
            ):
                return int(item.get("balance") or 0)
        return 0


class HePaidPayoutDirectoryProvider:
    """HePaid bank-directory and account-resolution adapter.

    HePaid does not create reusable recipient objects. This adapter resolves
    bank accounts and sends transfers using the verified bank details captured
    by PaySplit's beneficiary and payout reservation workflow.
    """

    name = "hepaid"

    def __init__(self, *, client: HePaidClient | None = None):
        if client is not None:
            self._client = client
        else:
            if settings.hepaid_secret_key is None:
                raise PayoutProviderError(
                    "HePaid is not configured.", code="provider_not_configured"
                )
            try:
                self._client = HePaidClient(
                    secret_key=settings.hepaid_secret_key.get_secret_value(),
                    base_url=settings.hepaid_base_url,
                )
            except (ValueError, HePaidError) as exc:
                raise PayoutProviderError(
                    "HePaid configuration is invalid.", code="provider_not_configured"
                ) from exc

    def close(self) -> None:
        self._client.close()

    def list_banks(self) -> list[dict[str, str]]:
        try:
            return [
                {"code": bank.code, "name": bank.name, "logoUrl": bank.logo_url}
                for bank in self._client.list_banks(currency="NGN")
            ]
        except HePaidError as exc:
            raise PayoutProviderError(
                str(exc), code=exc.code, retryable=exc.retryable
            ) from exc

    def resolve_account(self, *, account_number: str, bank_code: str) -> ResolvedBankAccount:
        try:
            result = self._client.resolve_bank_account(
                account_number=account_number, bank_code=bank_code, currency="NGN"
            )
        except HePaidError as exc:
            raise PayoutProviderError(
                str(exc), code=exc.code, retryable=exc.retryable
            ) from exc
        return ResolvedBankAccount(
            account_name=result.account_name,
            account_number=result.account_number,
            bank_code=result.bank_code,
        )

    def create_recipient(self, **kwargs) -> ProviderRecipient:
        raise PayoutProviderError(
            "HePaid does not use recipient provisioning; bank details are supplied to each transfer.",
            code="recipient_provisioning_not_required",
        )

    def initiate_transfer(
        self, *, amount_minor: int, recipient_code: str | None = None,
        reference: str, reason: str, currency_code: str,
        bank_code: str | None = None, account_number: str | None = None,
        account_name: str | None = None, idempotency_key: str | None = None,
    ) -> ProviderTransfer:
        if not 100 <= amount_minor <= 10_000_000_000:
            raise PayoutProviderError(
                "HePaid transfer amount is outside the documented minor-unit limits.",
                code="invalid_amount",
            )
        if currency_code.upper() != "NGN":
            raise PayoutProviderError(
                "Only NGN beneficiary transfers are enabled for HePaid.",
                code="unsupported_currency",
            )
        if (
            not bank_code or not account_number or len(account_number) != 10
            or not account_number.isdigit() or not account_name or not account_name.strip()
            or not idempotency_key
        ):
            raise PayoutProviderError(
                "HePaid transfers require verified bank details and a persisted idempotency key.",
                code="invalid_recipient",
            )
        try:
            transfer = self._client.create_transfer(
                reference=reference,
                amount_minor=amount_minor,
                currency=currency_code,
                bank_code=bank_code,
                account_number=account_number,
                account_name=account_name,
                narration=reason,
                idempotency_key=idempotency_key,
                metadata={"source": "paysplit_beneficiary_payout"},
            )
        except HePaidError as exc:
            code = (
                "provider_outcome_unknown"
                if exc.code in {
                    "provider_outcome_unknown", "gateway_unavailable",
                    "idempotency_in_progress", "idempotency_key_reused",
                    "duplicate_reference", "internal_error",
                } or exc.retryable
                else exc.code
            )
            raise PayoutProviderError(
                str(exc), code=code, retryable=False
            ) from exc
        return ProviderTransfer(
            reference=transfer.reference,
            provider_code=transfer.provider_id,
            status=transfer.status.lower(),
            amount_minor=transfer.amount_minor,
            currency_code=transfer.currency_code,
            fee_minor=transfer.fee_minor,
        )

    def verify_transfer(self, *, reference: str) -> ProviderTransfer:
        try:
            result = self._client.get_transfer(reference=reference)
        except HePaidError as exc:
            raise PayoutProviderError(
                str(exc), code=exc.code, retryable=exc.retryable
            ) from exc
        return ProviderTransfer(
            reference=result.reference,
            provider_code=result.provider_id,
            status=result.status.lower(),
            amount_minor=result.amount_minor,
            currency_code=result.currency_code,
            fee_minor=result.fee_minor,
        )

    def get_balance_minor(self, *, currency_code: str) -> int:
        raise PayoutProviderError(
            "HePaid balance retrieval is not part of the supplied API contract; use provider statements/reconciliation.",
            code="balance_endpoint_not_documented",
        )


def get_payout_provider() -> PayoutProvider:
    provider_name = settings.payout_provider.lower()
    if provider_name == "paystack":
        raise PayoutProviderError(
            "Paystack is no longer a supported payout provider. Configure HePaid.",
            code="provider_not_configured",
        )
    if provider_name == "hepaid":
        return HePaidPayoutDirectoryProvider()
    raise PayoutProviderError(
        "No payout provider is enabled.", code="provider_not_configured"
    )
