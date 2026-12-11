"""Ninja identity and hosted KYC adapter.

The server uses the Ninja secret key directly. Raw BVN/NIN values are never
returned to callers or persisted by this adapter. Hosted KYC is preferred
when selfie and liveness checks are mandatory.
"""
from urllib.parse import urlparse

import httpx


class NinjaProviderError(RuntimeError):
    """Safe provider error that contains no identity data."""


class NinjaIdentityProvider:
    provider_name = "ninja"

    def __init__(
        self,
        *,
        secret_key: str,
        base_url: str = "https://api.sandbox.ninja.boucloud.io",
        timeout_seconds: float = 30.0,
        client: httpx.Client | None = None,
    ):
        if not secret_key:
            raise ValueError("Ninja secret key is required.")
        if not base_url.startswith("https://"):
            raise ValueError("Ninja API must use HTTPS.")
        self.secret_key = secret_key
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.client = client

    def _post(self, path: str, payload: dict) -> tuple[httpx.Response, dict]:
        try:
            if self.client is not None:
                response = self.client.post(
                    f"{self.base_url}{path}",
                    json=payload,
                    headers={
                        "Authorization": f"Bearer {self.secret_key}",
                        "Content-Type": "application/json",
                    },
                    timeout=self.timeout_seconds,
                )
            else:
                response = httpx.post(
                    f"{self.base_url}{path}",
                    json=payload,
                    headers={
                        "Authorization": f"Bearer {self.secret_key}",
                        "Content-Type": "application/json",
                    },
                    timeout=self.timeout_seconds,
                )
            response.raise_for_status()
            body = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise NinjaProviderError(
                "Ninja identity verification is temporarily unavailable."
            ) from exc
        if not isinstance(body, dict):
            raise NinjaProviderError("Ninja returned an invalid response.")
        return response, body

    def verify(
        self,
        *,
        identity_type: str,
        identity_number: str,
        first_name: str,
        last_name: str,
        reference: str,
        date_of_birth: str | None = None,
    ) -> tuple[str, str | None]:
        normalized_type = identity_type.strip().lower()
        if normalized_type not in {"bvn", "nin"}:
            raise ValueError("Only BVN and NIN verification are supported.")
        if len(identity_number) != 11 or not identity_number.isdigit():
            raise ValueError("The identity number format is invalid.")
        if not first_name.strip() or not last_name.strip():
            raise ValueError("A completed customer name is required.")

        payload = {
            "idType": normalized_type,
            "mode": "verify",
            "idNumber": identity_number,
            "firstName": first_name.strip(),
            "lastName": last_name.strip(),
            "reference": reference[:64],
        }
        if date_of_birth:
            payload["dateOfBirth"] = date_of_birth

        response, body = self._post("/api/identity/identify", payload)
        recommendation = body.get("recommendation")
        if body.get("found") is False:
            recommendation = "not_found"
        if recommendation not in {"accept", "review", "reject", "not_found"}:
            raise NinjaProviderError("Ninja returned an unsupported verification verdict.")

        # Do not return or persist the supplied ID, echoed values, or registry data.
        provider_reference = response.headers.get("X-Reference")
        return recommendation, provider_reference

    def create_hosted_link(
        self,
        *,
        flow_id: str,
        customer_name: str,
        customer_email: str,
        customer_reference: str,
        first_name: str,
        last_name: str,
    ) -> dict:
        if not flow_id.startswith("vf_"):
            raise ValueError("A configured Ninja KYC flow ID is required.")
        if len(customer_reference) > 64:
            raise ValueError("Ninja customer reference is too long.")

        _, body = self._post(
            f"/api/flows/{flow_id}/links",
            {
                "customer_name": customer_name,
                "customer_email": customer_email,
                "customer_ref": customer_reference,
                "values": {
                    "first_name": first_name,
                    "last_name": last_name,
                },
            },
        )
        # Ninja's hosted-link API returns the session identifier as "id".
        verification_id = body.get("id")
        url = body.get("url")
        if not isinstance(verification_id, str) or not verification_id.startswith("vs_"):
            raise NinjaProviderError("Ninja returned an invalid hosted-verification reference.")
        if not isinstance(url, str):
            raise NinjaProviderError("Ninja returned an invalid hosted-verification link.")
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.hostname != "www.ninja.ng":
            raise NinjaProviderError("Ninja returned an untrusted hosted-verification URL.")
        return {
            "verification_id": verification_id,
            "url": url,
            "expires_at": body.get("expires_at"),
            "sandbox": body.get("sandbox") is True,
        }
