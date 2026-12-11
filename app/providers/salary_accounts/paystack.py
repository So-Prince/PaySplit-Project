"""Paystack Dedicated Virtual Account provisioning adapter.

The adapter intentionally returns PENDING: DVA assignment is asynchronous
and must be confirmed by an authenticated Paystack webhook before activation.
"""
import httpx

from app.providers.salary_accounts.base import (
    ProviderProvisioningStatus,
    SalaryAccountProvisioningRequest,
    SalaryAccountProviderResult,
)


class PaystackProviderError(RuntimeError):
    """A safe Paystack error with an optional opaque customer reference."""

    def __init__(self, message: str, *, provider_request_reference: str | None = None):
        super().__init__(message)
        self.provider_request_reference = provider_request_reference


class PaystackSalaryAccountProvider:
    provider_name = "paystack"

    def __init__(
        self,
        *,
        secret_key: str,
        base_url: str = "https://api.paystack.co",
        preferred_bank: str = "test-bank",
        timeout_seconds: float = 15.0,
        client: httpx.Client | None = None,
    ):
        if not secret_key:
            raise ValueError("Paystack secret key is required.")
        if not base_url.startswith("https://"):
            raise ValueError("Paystack API must use HTTPS.")
        if not preferred_bank:
            raise ValueError("A Paystack preferred bank is required.")
        self.secret_key = secret_key
        self.base_url = base_url.rstrip("/")
        self.preferred_bank = preferred_bank
        self.timeout_seconds = timeout_seconds
        self.client = client

    def _post(self, path: str, payload: dict) -> dict:
        headers = {
            "Authorization": f"Bearer {self.secret_key}",
            "Content-Type": "application/json",
        }
        try:
            if self.client is not None:
                response = self.client.post(
                    f"{self.base_url}{path}",
                    json=payload,
                    headers=headers,
                    timeout=self.timeout_seconds,
                )
            else:
                response = httpx.post(
                    f"{self.base_url}{path}",
                    json=payload,
                    headers=headers,
                    timeout=self.timeout_seconds,
                )
            response.raise_for_status()
            body = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            # Do not include provider response bodies or credentials in logs.
            raise PaystackProviderError(
                "Paystack request failed; the outcome may require reconciliation."
            ) from exc

        if not isinstance(body, dict) or body.get("status") is not True:
            raise PaystackProviderError(
                "Paystack did not confirm the requested operation."
            )
        data = body.get("data")
        return data if isinstance(data, dict) else {}

    def _get(self, path: str) -> dict:
        headers = {"Authorization": f"Bearer {self.secret_key}"}
        try:
            if self.client is not None:
                response = self.client.get(
                    f"{self.base_url}{path}",
                    headers=headers,
                    timeout=self.timeout_seconds,
                )
            else:
                response = httpx.get(
                    f"{self.base_url}{path}",
                    headers=headers,
                    timeout=self.timeout_seconds,
                )
            response.raise_for_status()
            body = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise PaystackProviderError(
                "Paystack verification request failed; retry the read-only verification."
            ) from exc

        if not isinstance(body, dict) or body.get("status") is not True:
            raise PaystackProviderError("Paystack did not return a verified transaction.")
        data = body.get("data")
        if not isinstance(data, dict):
            raise PaystackProviderError("Paystack transaction verification response is incomplete.")
        return data

    def verify_transaction(self, *, reference: str) -> dict:
        """Fetch authoritative transaction details; never trust webhook fields."""
        if not isinstance(reference, str) or not reference.strip() or len(reference) > 150:
            raise PaystackProviderError("A valid Paystack transaction reference is required.")
        from urllib.parse import quote

        data = self._get(f"/transaction/verify/{quote(reference.strip(), safe='')}")
        returned_reference = data.get("reference")
        if returned_reference != reference.strip():
            raise PaystackProviderError("Paystack transaction reference did not match.")
        if str(data.get("status") or "").lower() not in {"success", "successful"}:
            raise PaystackProviderError("Paystack transaction is not successful.")
        amount = data.get("amount")
        if type(amount) is not int or amount <= 0:
            raise PaystackProviderError("Paystack transaction amount is invalid.")
        currency = data.get("currency")
        if not isinstance(currency, str) or currency.upper() != "NGN":
            raise PaystackProviderError("Paystack transaction currency is unsupported.")
        authorization = data.get("authorization")
        customer = data.get("customer")
        if not isinstance(authorization, dict) or not isinstance(customer, dict):
            raise PaystackProviderError("Paystack transaction verification details are incomplete.")
        customer_code = customer.get("customer_code")
        receiver_account = authorization.get("receiver_bank_account_number")
        channel = authorization.get("channel")
        if (
            not isinstance(customer_code, str)
            or not customer_code.startswith("CUS_")
            or channel != "dedicated_nuban"
            or not isinstance(receiver_account, str)
            or len(receiver_account) != 10
            or not receiver_account.isdigit()
        ):
            raise PaystackProviderError("Paystack transaction is not a valid dedicated-account credit.")
        return {
            "reference": returned_reference,
            "amount_minor": amount,
            "currency_code": currency.upper(),
            "customer_code": customer_code,
            "receiver_account_number": receiver_account,
            "channel": channel,
            "paid_at": data.get("paid_at"),
        }

    def assign_dedicated_account(self, *, customer_code: str) -> dict:
        """Request DVA assignment after Paystack confirms customer identification.

        The caller must persist an assignment-started marker before this
        network call and must never blindly repeat it after an ambiguous
        response. Assignment completion is confirmed by Paystack webhook.
        """
        if (
            not isinstance(customer_code, str)
            or not customer_code.startswith("CUS_")
            or len(customer_code) > 150
        ):
            raise PaystackProviderError("A valid Paystack customer reference is required.")

        data = self._post(
            "/dedicated_account",
            {
                "customer": customer_code,
                "preferred_bank": self.preferred_bank,
            },
        )
        # Do not return the complete provider response to generic logs or
        # outbox payloads. The assignment webhook supplies the account details.
        return {
            "customer_code": customer_code,
            "assignment_requested": True,
            "provider_reference": str(data.get("id") or "")[:100] or None,
        }

    def request_salary_account(
        self,
        request: SalaryAccountProvisioningRequest,
    ) -> SalaryAccountProviderResult:
        required = (
            request.email,
            request.first_name,
            request.last_name,
            request.phone_number,
        )
        if not all(isinstance(value, str) and value.strip() for value in required):
            raise PaystackProviderError(
                "A completed customer profile is required for Paystack DVA assignment."
            )
        if request.currency_code.upper() != "NGN":
            raise PaystackProviderError("Paystack DVA currently requires NGN.")

        # PaySplit is onboarded under Paystack's Financial Services
        # category. Validate the customer's BVN against a bank account
        # before requesting the DVA. Paystack completes this asynchronously.
        if (
            request.consent_to_dva_identity_validation is not True
            or not request.bvn
            or not request.bank_account_number
            or not request.bank_code
        ):
            raise PaystackProviderError(
                "Explicit consent and BVN-linked bank details are required."
            )

        # Persisting the PaySplit provisioning request before this call makes
        # an uncertain timeout visible; the caller must not blindly retry it.
        customer = self._post(
            "/customer",
            {
                "email": request.email,
                "first_name": request.first_name,
                "last_name": request.last_name,
                "phone": request.phone_number,
                "metadata": {
                    "paysplit_user_reference": request.user_reference,
                },
            },
        )
        customer_code = customer.get("customer_code")
        if not isinstance(customer_code, str) or not customer_code.startswith("CUS_"):
            raise PaystackProviderError(
                "Paystack customer creation returned no valid customer reference."
            )

        try:
            self._post(
                f"/customer/{customer_code}/identification",
                {
                    "country": "NG",
                    "type": "bank_account",
                    "account_number": request.bank_account_number,
                    "bvn": request.bvn,
                    "bank_code": request.bank_code,
                    "first_name": request.first_name,
                    "last_name": request.last_name,
                },
            )
        except PaystackProviderError as exc:
            raise PaystackProviderError(
                str(exc),
                provider_request_reference=customer_code,
            ) from exc

        return SalaryAccountProviderResult(
            provider_name=self.provider_name,
            status=ProviderProvisioningStatus.PENDING,
            provider_request_reference=customer_code,
            currency_code="NGN",
            is_simulated=False,
        )
