"""Dojah EasyOnboard API adapter; never logs or stores identity payloads."""

import re
from urllib.parse import quote

import httpx


_SAFE_DIAGNOSTIC = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


def _safe_provider_code(response: httpx.Response) -> str | None:
    """Extract only a short machine code; never retain provider prose or payloads."""
    try:
        body = response.json()
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    for key in ("error_code", "code"):
        value = body.get(key)
        if isinstance(value, (str, int)):
            candidate = str(value)
            if _SAFE_DIAGNOSTIC.fullmatch(candidate):
                return candidate
    return None


def _safe_request_id(response: httpx.Response) -> str | None:
    for key in ("x-request-id", "request-id", "x-correlation-id"):
        value = response.headers.get(key)
        if value and _SAFE_DIAGNOSTIC.fullmatch(value):
            return value
    return None


class DojahProviderError(RuntimeError):
    """Raised when Dojah rejects a request or returns an invalid response."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        provider_code: str | None = None,
        request_id: str | None = None,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.provider_code = provider_code
        self.request_id = request_id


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

    @property
    def _request(self):
        return self.client.request if self.client else httpx.request

    def _headers(self) -> dict[str, str]:
        # Dojah requires the raw secret in Authorization, not a Bearer token.
        return {
            "Authorization": self.secret_key,
            "AppId": self.app_id,
            "Content-Type": "application/json",
        }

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

        try:
            response = self._request(
                "POST",
                f"{self.base_url}/api/v1/kyc/verification/initiate",
                headers=self._headers(),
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
            provider_response = exc.response
            raise DojahProviderError(
                "Dojah rejected the KYC initiation request.",
                status_code=provider_response.status_code,
                provider_code=_safe_provider_code(provider_response),
                request_id=_safe_request_id(provider_response),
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

    def get_verification(self, *, reference_id: str) -> dict:
        """Fetch a Dojah EasyOnboard result; callers must discard raw identity data."""
        if not reference_id or len(reference_id) > 255:
            raise ValueError("Invalid Dojah verification reference.")

        try:
            response = self._request(
                "GET",
                f"{self.base_url}/api/v1/kyc/verification",
                headers=self._headers(),
                params={"reference_id": reference_id},
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()
            body = response.json()
        except httpx.HTTPStatusError as exc:
            provider_response = exc.response
            raise DojahProviderError(
                "Dojah rejected the verification lookup request.",
                status_code=provider_response.status_code,
                provider_code=_safe_provider_code(provider_response),
                request_id=_safe_request_id(provider_response),
            ) from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise DojahProviderError(
                "Dojah verification lookup is temporarily unavailable."
            ) from exc

        if not isinstance(body, dict):
            raise DojahProviderError("Dojah returned an invalid verification result.")
        # EasyOnboard returns its result at the top level. Never return or log
        # this payload directly from the API; it can contain identity data/URLs.
        return body
