"""HePaid API client for PaySplit collection and beneficiary payouts.

The client is deliberately transport-only: it never posts to PaySplit's
ledger. Callers own idempotency persistence, webhook verification and
financial state transitions.
"""
from dataclasses import dataclass
from typing import Any

import httpx


class HePaidError(RuntimeError):
    def __init__(self, message: str, *, code: str = "hepaid_error",
                 status_code: int | None = None, retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.status_code = status_code
        self.retryable = retryable


@dataclass(frozen=True)
class HePaidBank:
    code: str
    name: str
    logo_url: str | None = None


@dataclass(frozen=True)
class HePaidResolvedAccount:
    bank_code: str
    account_number: str
    account_name: str
    bank_name: str | None = None


@dataclass(frozen=True)
class HePaidTransfer:
    reference: str
    status: str
    amount_minor: int
    currency_code: str
    fee_minor: int
    provider_id: str | None = None
    failure_reason: str | None = None


@dataclass(frozen=True)
class HePaidVirtualAccount:
    reference: str
    status: str
    currency_code: str
    accounts: tuple[dict[str, str], ...]
    provider_id: str | None = None


class HePaidClient:
    """Small, strict client for the documented HePaid v1 API."""

    def __init__(
        self,
        *,
        secret_key: str,
        base_url: str = "https://hepaid-be-dev-14573850302.europe-west1.run.app/v1",
        timeout_seconds: float = 15.0,
        transport: httpx.BaseTransport | None = None,
    ):
        secret_key = secret_key.strip() if isinstance(secret_key, str) else ""
        normalized_base_url = base_url.rstrip("/")
        test_api_url = "https://hepaid-be-dev-14573850302.europe-west1.run.app/v1"
        live_api_url = "https://api.hepaid.com/v1"
        if not secret_key:
            raise ValueError("HePaid secret key is required.")
        if secret_key.startswith("hp_test_sk_"):
            if normalized_base_url != test_api_url:
                raise ValueError("HePaid test credentials can only use the documented test API URL.")
        elif secret_key.startswith("hp_live_sk_"):
            if normalized_base_url != live_api_url:
                raise ValueError("HePaid live credentials can only use the documented production API URL.")
        else:
            raise ValueError("HePaid server-side secret key must use the documented secret-key prefix.")
        self._client = httpx.Client(
            base_url=normalized_base_url,
            timeout=httpx.Timeout(timeout_seconds),
            headers={
                "Authorization": f"Bearer {secret_key}",
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    @staticmethod
    def _validate_idempotency_key(value: str) -> str:
        if not isinstance(value, str) or not value.strip() or len(value) > 255:
            raise ValueError("HePaid writes require a non-empty Idempotency-Key of at most 255 characters.")
        return value

    def _request(self, method: str, path: str, *, params: dict | None = None,
                 json_body: dict | None = None, idempotency_key: str | None = None) -> Any:
        headers = {}
        if method.upper() in {"POST", "PUT", "PATCH", "DELETE"}:
            if idempotency_key is None:
                raise ValueError("HePaid write requests require an Idempotency-Key.")
            headers["Idempotency-Key"] = self._validate_idempotency_key(idempotency_key)
        try:
            response = self._client.request(
                method, path, params=params, json=json_body, headers=headers
            )
        except httpx.TimeoutException as exc:
            if method.upper() in {"GET", "HEAD"}:
                raise HePaidError(
                    "HePaid read request timed out; retry the read-only request.",
                    code="gateway_unavailable", retryable=True,
                ) from exc
            raise HePaidError(
                "HePaid write request timed out; reconcile the existing reference before retrying.",
                code="provider_outcome_unknown", retryable=False,
            ) from exc
        except httpx.RequestError as exc:
            if method.upper() in {"GET", "HEAD"}:
                raise HePaidError(
                    "HePaid is temporarily unreachable.",
                    code="gateway_unavailable", retryable=True,
                ) from exc
            raise HePaidError(
                "HePaid write request outcome is unknown; reconcile the existing reference before retrying.",
                code="provider_outcome_unknown", retryable=False,
            ) from exc

        try:
            payload = response.json()
        except ValueError as exc:
            raise HePaidError(
                "HePaid returned an unreadable response.",
                code="provider_invalid_response", status_code=response.status_code,
                retryable=response.status_code >= 500,
            ) from exc

        if not isinstance(payload, dict):
            raise HePaidError(
                "HePaid returned an invalid response envelope.",
                code="provider_invalid_response", status_code=response.status_code,
            )
        if response.is_error or payload.get("success") is not True:
            error = payload.get("error")
            error = error if isinstance(error, dict) else {}
            code = str(error.get("code") or "hepaid_request_failed")
            # A write 5xx is ambiguous. HePaid documents that its idempotency
            # key is released on server 5xx, but callers must still reconcile
            # before attempting another financial instruction.
            retryable = response.status_code in {408, 425, 429, 500, 502, 503, 504}
            raise HePaidError(
                "HePaid request failed: " + code,
                code=code, status_code=response.status_code, retryable=retryable,
            )
        return payload.get("data")

    def list_banks(self, *, currency: str = "NGN") -> list[HePaidBank]:
        data = self._request("GET", "/banks", params={"currency": currency.upper()})
        if not isinstance(data, list):
            raise HePaidError("HePaid returned an invalid bank directory.", code="provider_invalid_response")
        banks = []
        for item in data:
            if not isinstance(item, dict):
                continue
            code, name = item.get("code"), item.get("name")
            if isinstance(code, str) and code and isinstance(name, str) and name:
                logo = item.get("logoUrl")
                banks.append(HePaidBank(code, name, logo if isinstance(logo, str) else None))
        return banks

    def resolve_bank_account(self, *, account_number: str, bank_code: str,
                             currency: str = "NGN") -> HePaidResolvedAccount:
        if len(account_number) != 10 or not account_number.isdigit():
            raise ValueError("Nigerian bank account numbers must contain 10 digits.")
        if not bank_code:
            raise ValueError("Bank code is required.")
        data = self._request(
            "GET", "/banks/resolve",
            params={"currency": currency.upper(), "bankCode": bank_code, "accountNumber": account_number},
        )
        if not isinstance(data, dict):
            raise HePaidError("HePaid returned an invalid account-resolution response.", code="provider_invalid_response")
        resolved_number = str(data.get("accountNumber") or "")
        account_name = str(data.get("accountName") or "").strip()
        resolved_bank_code = str(data.get("bankCode") or bank_code)
        if resolved_number != account_number or not account_name or resolved_bank_code != bank_code:
            raise HePaidError("HePaid did not verify the supplied bank account.", code="invalid_recipient")
        bank_name = data.get("bankName")
        return HePaidResolvedAccount(
            bank_code=resolved_bank_code,
            account_number=resolved_number,
            account_name=account_name,
            bank_name=bank_name if isinstance(bank_name, str) else None,
        )

    def create_virtual_account(self, *, reference: str, customer_email: str,
                               customer_name: str | None, external_id: str,
                               idempotency_key: str, identity: dict | None = None,
                               identities: list[dict] | None = None,
                               currency: str = "NGN",
                               metadata: dict[str, str] | None = None) -> HePaidVirtualAccount:
        # The docs allow either identity or identities, never both. Their
        # provider-specific object schema is passed through unchanged here;
        # callers must construct it from the current HePaid contract.
        if identity is not None and identities is not None:
            raise ValueError("Provide identity or identities, not both.")
        def validate_identity(item: dict) -> None:
            if set(item) - {"number", "type"}:
                raise ValueError("HePaid identity contains unsupported fields.")
            number = item.get("number")
            identity_kind = item.get("type")
            if not isinstance(number, str) or len(number) != 11 or not number.isdigit():
                raise ValueError("HePaid identity number must contain exactly 11 digits.")
            if identity_kind is not None and (
                not isinstance(identity_kind, str) or not identity_kind.strip()
            ):
                raise ValueError("HePaid identity type, when supplied, must be a non-empty string.")

        if identity is not None:
            if not isinstance(identity, dict):
                raise ValueError("identity must be an object.")
            validate_identity(identity)
        if identities is not None:
            if (
                not isinstance(identities, list)
                or not 1 <= len(identities) <= 2
                or not all(isinstance(item, dict) for item in identities)
            ):
                raise ValueError("identities must contain one or two identity objects.")
            for item in identities:
                validate_identity(item)
            kinds = [item.get("type") for item in identities if item.get("type") is not None]
            if len(kinds) != len(set(kinds)):
                raise ValueError("identities cannot contain duplicate BVN or NIN types.")
        if not reference or len(reference) > 100 or not all(ch.isalnum() or ch in "_.:-" for ch in reference):
            raise ValueError("HePaid virtual-account reference is invalid.")
        customer = {"email": customer_email, "externalId": external_id}
        if customer_name:
            customer["name"] = customer_name
        body = {
            "reference": reference,
            "customer": customer,
            "currency": currency.upper(),
        }
        if identity is not None:
            body["identity"] = identity
        else:
            body["identities"] = identities
        if metadata:
            body["metadata"] = metadata
        data = self._request(
            "POST", "/virtual-accounts", json_body=body,
            idempotency_key=idempotency_key,
        )
        if not isinstance(data, dict):
            raise HePaidError("HePaid returned an invalid virtual-account response.", code="provider_invalid_response")
        accounts = data.get("accounts")
        if not isinstance(accounts, list):
            accounts = []
        safe_accounts = tuple(
            {
                "bankCode": str(item.get("bankCode") or ""),
                "bankName": str(item.get("bankName") or ""),
                "accountNumber": str(item.get("accountNumber") or ""),
                "accountName": str(item.get("accountName") or ""),
            }
            for item in accounts if isinstance(item, dict)
        )
        return HePaidVirtualAccount(
            reference=str(data.get("reference") or reference),
            status=str(data.get("status") or "Pending"),
            currency_code=str(data.get("currency") or currency).upper(),
            accounts=safe_accounts,
            provider_id=str(data.get("id") or "") or None,
        )

    def get_virtual_account(self, *, reference: str) -> HePaidVirtualAccount:
        """Fetch the latest virtual-account state by our creation reference."""
        if not reference or len(reference) > 100 or not all(
            ch.isalnum() or ch in "_.:-" for ch in reference
        ):
            raise ValueError("HePaid virtual-account reference is invalid.")
        data = self._request("GET", f"/virtual-accounts/{reference}")
        if not isinstance(data, dict):
            raise HePaidError(
                "HePaid returned an invalid virtual-account response.",
                code="provider_invalid_response",
            )
        returned_reference = data.get("reference")
        currency = str(data.get("currency") or "").upper()
        status = str(data.get("status") or "")
        if returned_reference != reference or currency != "NGN":
            raise HePaidError(
                "HePaid virtual-account response failed reference or currency validation.",
                code="provider_response_mismatch",
            )
        if status not in {"Pending", "Active", "Deallocated", "Failed"}:
            raise HePaidError(
                "HePaid returned an unsupported virtual-account status.",
                code="provider_invalid_response",
            )
        accounts = data.get("accounts")
        if not isinstance(accounts, list):
            raise HePaidError(
                "HePaid returned an invalid virtual-account number list.",
                code="provider_invalid_response",
            )
        safe_accounts = tuple(
            {
                "bankCode": str(item.get("bankCode") or ""),
                "bankName": str(item.get("bankName") or ""),
                "accountNumber": str(item.get("accountNumber") or ""),
                "accountName": str(item.get("accountName") or ""),
            }
            for item in accounts if isinstance(item, dict)
        )
        return HePaidVirtualAccount(
            reference=reference,
            status=status,
            currency_code=currency,
            accounts=safe_accounts,
            provider_id=str(data.get("id") or "") or None,
        )

    def verify_transaction(self, *, reference: str, idempotency_key: str) -> dict:
        if not reference or len(reference) > 100 or not all(ch.isalnum() or ch in "_.:-" for ch in reference):
            raise ValueError("HePaid transaction reference is invalid.")
        data = self._request(
            "POST", f"/transactions/{reference}/verify",
            idempotency_key=idempotency_key,
        )
        if not isinstance(data, dict):
            raise HePaidError("HePaid returned an invalid transaction verification response.", code="provider_invalid_response")
        return data

    def create_transfer(self, *, reference: str, amount_minor: int, currency: str,
                        bank_code: str, account_number: str, account_name: str,
                        narration: str, idempotency_key: str,
                        metadata: dict[str, str] | None = None) -> HePaidTransfer:
        if not reference or len(reference) > 100 or not all(ch.isalnum() or ch in "_.:-" for ch in reference):
            raise ValueError("HePaid transfer reference is invalid.")
        if not 100 <= amount_minor <= 10_000_000_000:
            raise ValueError("HePaid transfer amount is outside its documented minor-unit limits.")
        if len(account_number) != 10 or not account_number.isdigit():
            raise ValueError("Nigerian bank account numbers must contain 10 digits.")
        if not account_name.strip():
            raise ValueError("Resolved account name is required.")
        recipient = {
            "bankCode": bank_code,
            "accountNumber": account_number,
            "accountName": account_name,
        }
        body = {
            "reference": reference,
            "amount": amount_minor,
            "currency": currency.upper(),
            "recipient": recipient,
            "narration": narration[:100],
        }
        if metadata:
            body["metadata"] = metadata
        data = self._request(
            "POST", "/transfers", json_body=body,
            idempotency_key=idempotency_key,
        )
        return self._transfer_from_data(data, expected_reference=reference)

    def get_transfer(self, *, reference: str) -> HePaidTransfer:
        if not reference or len(reference) > 100 or not all(ch.isalnum() or ch in "_.:-" for ch in reference):
            raise ValueError("HePaid transfer reference is invalid.")
        data = self._request("GET", f"/transfers/{reference}")
        return self._transfer_from_data(data, expected_reference=reference)

    @staticmethod
    def _transfer_from_data(data: Any, *, expected_reference: str) -> HePaidTransfer:
        if not isinstance(data, dict):
            raise HePaidError("HePaid returned an invalid transfer response.", code="provider_invalid_response")
        reference = str(data.get("reference") or "")
        amount = data.get("amount")
        fee = data.get("fee", 0)
        currency = str(data.get("currency") or "").upper()
        if (
            reference != expected_reference
            or type(amount) is not int
            or not 100 <= amount <= 10_000_000_000
            or type(fee) is not int
            or fee < 0
            or len(currency) != 3
            or not currency.isalpha()
        ):
            raise HePaidError(
                "HePaid transfer response failed reference, amount, fee or currency validation.",
                code="provider_response_mismatch",
            )
        status = str(data.get("status") or "")
        if status not in {"Pending", "Processing", "Succeeded", "Failed", "Reversed"}:
            raise HePaidError("HePaid returned an unsupported transfer status.", code="provider_invalid_response")
        return HePaidTransfer(
            reference=reference, status=status, amount_minor=amount,
            currency_code=currency,
            fee_minor=fee, provider_id=str(data.get("id") or "") or None,
            failure_reason=str(data.get("failureReason") or "") or None,
        )
