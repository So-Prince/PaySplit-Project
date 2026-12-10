"""Ninja BVN/NIN verification adapter.

Only a provider verdict and a correlation reference are returned to the
application. Raw identity numbers and registry data are never persisted.
"""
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
        timeout_seconds: float = 20.0,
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

    def verify(
        self,
        *,
        identity_type: str,
        identity_number: str,
        first_name: str,
        last_name: str,
        reference: str,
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
        headers = {
            "Authorization": f"Bearer {self.secret_key}",
            "Content-Type": "application/json",
        }
        try:
            if self.client is not None:
                response = self.client.post(
                    f"{self.base_url}/api/identity/identify",
                    json=payload,
                    headers=headers,
                    timeout=self.timeout_seconds,
                )
            else:
                response = httpx.post(
                    f"{self.base_url}/api/identity/identify",
                    json=payload,
                    headers=headers,
                    timeout=self.timeout_seconds,
                )
            response.raise_for_status()
            body = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise NinjaProviderError(
                "Ninja identity verification is temporarily unavailable."
            ) from exc

        if not isinstance(body, dict):
            raise NinjaProviderError("Ninja returned an invalid verification response.")

        recommendation = body.get("recommendation")
        if body.get("found") is False:
            recommendation = "not_found"
        if recommendation not in {"accept", "review", "reject", "not_found"}:
            raise NinjaProviderError("Ninja returned an unsupported verification verdict.")

        # Never return or persist the supplied ID number, echoed fields,
        # match-field values, or the registry record.
        provider_reference = response.headers.get("X-Reference")
        return recommendation, provider_reference
