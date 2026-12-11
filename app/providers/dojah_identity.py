"""Dojah EasyOnboard API adapter; never logs or stores identity payloads."""

from urllib.parse import quote

import httpx


class DojahProviderError(RuntimeError):
    """Raised when Dojah cannot create a valid hosted verification session."""

    def __init__(self, message: str, *, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


class DojahIdentityProvider:
    HOSTS = {
        "https://sandbox.dojah.io",
        "https://api.dojah.io",
    }

    def __init__(
        self,
        *,
        app_id: str,
        secret_key: str,
        base_url: str = "https://sandbox.dojah.io",
        client: httpx.Client | None = None,
        timeout_seconds: int = 25,
    ):
        normalized_base_url = base_url.rstrip("/")
        if not app_id or not secret_key:
            raise ValueError("Dojah App ID and secret are required.")
        if normalized_base_url not in self.HOSTS:
            raise ValueError("Unsupported Dojah API host.")
        if not 1 <= timeout_seconds <= 60:
            raise ValueError("Dojah timeout must be between 1 and 60 seconds.")

        self.app_id = app_id
        self.secret_key = secret_key
        self.base_url = normalized_base_url
        self.client = client
        self.timeout_seconds = timeout_seconds

    def initiate_verification(
        self,
        *,
        widget_id: str,
        identity_type: str,
        first_name: str,
        last_name: str,
        customer_reference: str,
    ) -> dict[str, str | bool]:
        identity_kind = identity_type.lower()
        if (
            identity_kind not in {"bvn", "nin"}
            or not widget_id
            or not customer_reference
            or len(customer_reference) > 64
        ):
            raise ValueError("Invalid Dojah KYC session configuration.")

        request = self.client.request if self.client else httpx.request
        try:
            response = request(
                "POST",
                f"{self.base_url}/api/v1/kyc/verification/initiate",
                headers={
                    "Authorization": self.secret_key,
                    "AppId": self.app_id,
                    "Content-Type": "application/json",
                },
                json={
                    "widget_id": widget_id,
                    "type": f"{identity_kind}_with_selfie",
                    "first_name": first_name,
                    "last_name": last_name,
                    "metadata": {"customer_id": customer_reference},
                },
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()
            body = response.json()
        except httpx.HTTPStatusError as exc:
            # Preserve only the HTTP status for safe classification. Never
            # include provider response bodies, headers, or credentials.
            raise DojahProviderError(
                "Dojah rejected the KYC initiation request.",
                status_code=exc.response.status_code,
            ) from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise DojahProviderError(
                "Dojah KYC is temporarily unavailable."
            ) from exc

        if not isinstance(body, dict):
            raise DojahProviderError("Dojah returned an invalid response.")

        entity = body.get("entity")
        if not isinstance(entity, dict):
            raise DojahProviderError("Dojah returned an invalid session.")

        ucode = entity.get("ucode")
        reference_id = entity.get("reference_id")
        if (
            not isinstance(ucode, (str, int))
            or not str(ucode).strip()
            or not isinstance(reference_id, (str, int))
            or not str(reference_id).strip()
            or entity.get("existing_verification") is True
        ):
            raise DojahProviderError(
                "Dojah returned an invalid or existing session."
            )

        safe_ucode = quote(str(ucode), safe="")
        return {
            "reference_id": str(reference_id)[:255],
            "url": f"https://identity.dojah.io/verify/{safe_ucode}",
            "sandbox": self.base_url == "https://sandbox.dojah.io",
        }
