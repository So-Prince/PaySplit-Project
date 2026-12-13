"""Monnify API client restricted to the official Sandbox host."""
from __future__ import annotations

import time
from typing import Any
from urllib.parse import urlparse

import httpx


class MonnifyError(RuntimeError):
    def __init__(self, message: str, *, code: str = "monnify_error", retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.retryable = retryable


class MonnifyClient:
    def __init__(self, *, api_key: str, secret_key: str, base_url: str,
                 timeout_seconds: float = 15.0, http_client: httpx.Client | None = None):
        parsed = urlparse(base_url)
        if parsed.scheme != "https" or parsed.hostname != "sandbox.monnify.com" or parsed.path not in ("", "/"):
            raise ValueError("This integration only permits Monnify Sandbox.")
        if not api_key.strip() or not secret_key.strip():
            raise ValueError("Monnify Sandbox API credentials are required.")
        self._api_key, self._secret_key = api_key.strip(), secret_key.strip()
        self._base_url = base_url.rstrip("/")
        self._http = http_client or httpx.Client(timeout=timeout_seconds)
        self._owns_client = http_client is None
        self._token: str | None = None
        self._expires_at = 0.0

    def close(self) -> None:
        if self._owns_client:
            self._http.close()

    def _authenticate(self) -> str:
        if self._token and time.monotonic() < self._expires_at - 60:
            return self._token
        try:
            response = self._http.post(
                f"{self._base_url}/api/v1/auth/login",
                auth=(self._api_key, self._secret_key),
            )
            response.raise_for_status()
            payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise MonnifyError("Monnify Sandbox authentication failed.", code="auth_failed", retryable=True) from exc
        body = payload.get("responseBody") if isinstance(payload, dict) else None
        token = body.get("accessToken") if isinstance(body, dict) else None
        expires = body.get("expiresIn", 3600) if isinstance(body, dict) else 3600
        if not isinstance(token, str) or not token:
            raise MonnifyError("Monnify returned an invalid authentication response.", code="invalid_auth_response")
        try:
            lifetime = max(120, int(expires))
        except (TypeError, ValueError):
            lifetime = 3600
        self._token, self._expires_at = token, time.monotonic() + lifetime
        return token

    def _request(self, method: str, path: str, *, json_body: dict | None = None, params: dict | None = None) -> dict[str, Any]:
        token = self._authenticate()
        try:
            response = self._http.request(
                method, f"{self._base_url}{path}", json=json_body, params=params,
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            )
            if response.status_code == 401:
                self._token = None
                token = self._authenticate()
                response = self._http.request(
                    method, f"{self._base_url}{path}", json=json_body, params=params,
                    headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                )
            response.raise_for_status()
            payload = response.json()
        except httpx.TimeoutException as exc:
            raise MonnifyError("Monnify request timed out; its outcome may be unknown.", code="outcome_unknown", retryable=True) from exc
        except httpx.HTTPStatusError as exc:
            code = f"http_{exc.response.status_code}"
            raise MonnifyError("Monnify could not process the request.", code=code, retryable=exc.response.status_code >= 500) from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise MonnifyError("Monnify request failed; its outcome may be unknown.", code="outcome_unknown", retryable=True) from exc
        if not isinstance(payload, dict) or payload.get("requestSuccessful") is not True:
            code = str(payload.get("responseCode", "provider_error")) if isinstance(payload, dict) else "invalid_response"
            raise MonnifyError("Monnify returned an unsuccessful response.", code=code, retryable=code.startswith("5"))
        body = payload.get("responseBody")
        if not isinstance(body, dict):
            raise MonnifyError("Monnify returned an invalid response body.", code="invalid_response")
        return body

    def initiate_single_transfer(
        self,
        *,
        amount: str,
        reference: str,
        narration: str,
        destination_bank_code: str,
        destination_account_number: str,
        destination_account_name: str,
        currency: str,
        source_account_number: str,
    ) -> dict:
        """Submit a single disbursement; callers must enforce all payout gates."""
        if not amount or not reference or not narration:
            raise ValueError("Monnify transfer amount, reference and narration are required.")
        if not destination_bank_code or not destination_account_name.strip():
            raise ValueError("Verified destination bank code and account name are required.")
        if len(destination_account_number) != 10 or not destination_account_number.isdigit():
            raise ValueError("A 10-digit destination account number is required.")
        if len(source_account_number) != 10 or not source_account_number.isdigit():
            raise ValueError("A 10-digit Monnify disbursement source account is required.")
        if currency != "NGN":
            raise ValueError("Monnify disbursements are currently restricted to NGN.")
        return self._request(
            "POST",
            "/api/v2/disbursements/single",
            json_body={
                "amount": amount,
                "reference": reference,
                "narration": narration[:140],
                "destinationBankCode": destination_bank_code,
                "destinationAccountNumber": destination_account_number,
                "destinationAccountName": destination_account_name.strip(),
                "currency": currency,
                "sourceAccountNumber": source_account_number,
            },
        )

    def validate_single_transfer_otp(self, *, reference: str, authorization_code: str) -> dict:
        if not reference.strip() or not authorization_code.strip():
            raise ValueError("Transfer reference and OTP authorization code are required.")
        return self._request(
            "POST",
            "/api/v2/disbursements/single/validate-otp",
            json_body={"reference": reference, "authorizationCode": authorization_code},
        )

    def resend_single_transfer_otp(self, *, reference: str) -> dict:
        if not reference.strip():
            raise ValueError("A Monnify transfer reference is required.")
        return self._request(
            "POST",
            "/api/v2/disbursements/single/resend-otp",
            json_body={"reference": reference},
        )

    def get_single_transfer_summary(self, *, reference: str) -> dict:
        if not reference.strip():
            raise ValueError("A Monnify transfer reference is required.")
        return self._request(
            "GET",
            "/api/v2/disbursements/single/summary",
            params={"reference": reference},
        )

    def get_disbursement_wallet_balance(self, *, account_number: str) -> dict:
        if len(account_number) != 10 or not account_number.isdigit():
            raise ValueError("A 10-digit Monnify disbursement account number is required.")
        return self._request(
            "GET",
            "/api/v2/disbursements/wallet-balance",
            params={"accountNumber": account_number},
        )

    def verify_transaction(self, *, transaction_reference: str) -> dict:
        """Verify a collection using Monnify's server-side transaction query."""
        reference = transaction_reference.strip()
        if not reference or len(reference) > 150:
            raise ValueError("A valid Monnify transaction reference is required.")
        return self._request(
            "GET",
            "/api/v2/merchant/transactions/query",
            params={"transactionReference": reference},
        )

    def validate_bank_account(self, *, account_number: str, bank_code: str) -> dict:
        if len(account_number) != 10 or not account_number.isdigit():
            raise ValueError("A 10-digit Nigerian bank account number is required.")
        if not bank_code or len(bank_code) > 20:
            raise ValueError("A valid Monnify bank code is required.")
        return self._request(
            "GET",
            "/api/v2/disbursements/account/validate",
            params={"accountNumber": account_number, "bankCode": bank_code},
        )

    def list_banks(self) -> list[dict[str, Any]]:
        token = self._authenticate()
        try:
            response = self._http.get(
                f"{self._base_url}/api/v1/banks",
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            )
            if response.status_code == 401:
                self._token = None
                token = self._authenticate()
                response = self._http.get(
                    f"{self._base_url}/api/v1/banks",
                    headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
                )
            response.raise_for_status()
            payload = response.json()
        except httpx.TimeoutException as exc:
            raise MonnifyError("Monnify bank directory timed out.", code="outcome_unknown", retryable=True) from exc
        except httpx.HTTPStatusError as exc:
            raise MonnifyError("Monnify bank directory request failed.", code=f"http_{exc.response.status_code}", retryable=exc.response.status_code >= 500) from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise MonnifyError("Monnify bank directory request failed.", code="provider_unavailable", retryable=True) from exc
        body = payload.get("responseBody") if isinstance(payload, dict) else None
        if not isinstance(payload, dict) or payload.get("requestSuccessful") is not True or not isinstance(body, list):
            raise MonnifyError("Monnify returned an invalid bank directory.", code="invalid_response")
        return [item for item in body if isinstance(item, dict)]

    def reserve_account(self, *, account_reference: str, account_name: str,
                        customer_email: str, customer_name: str, contract_code: str,
                        currency_code: str, identity_type: str, identity_number: str) -> dict:
        if identity_type not in {"BVN", "NIN"}:
            raise ValueError("Identity type must be BVN or NIN.")
        payload = {
            "accountReference": account_reference,
            "accountName": account_name,
            "currencyCode": currency_code,
            "contractCode": contract_code,
            "customerEmail": customer_email,
            "customerName": customer_name,
            "getAllAvailableBanks": True,
            identity_type.lower(): identity_number,
        }
        return self._request("POST", "/api/v2/bank-transfer/reserved-accounts", json_body=payload)

    def get_reserved_account(self, account_reference: str) -> dict:
        return self._request("GET", f"/api/v2/bank-transfer/reserved-accounts/{account_reference}")
