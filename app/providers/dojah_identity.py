"""Backend-only Dojah adapter for EasyOnboard and government BVN lookup."""

import re
from urllib.parse import quote

import httpx


_SAFE_DIAGNOSTIC = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


def _safe_provider_code(response: httpx.Response) -> str | None:
    try:
        body = response.json()
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    for key in ("error_code", "code"):
        value = body.get(key)
        if isinstance(value, (str, int)) and _SAFE_DIAGNOSTIC.fullmatch(str(value)):
            return str(value)
    return None


def _safe_request_id(response: httpx.Response) -> str | None:
    for key in ("x-request-id", "request-id", "x-correlation-id"):
        value = response.headers.get(key)
        if value and _SAFE_DIAGNOSTIC.fullmatch(value):
            return value
    return None


class DojahProviderError(RuntimeError):
    """Sanitized provider failure; never contains raw provider data."""

    def __init__(self, message: str, *, status_code: int | None = None,
                 provider_code: str | None = None, request_id: str | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.provider_code = provider_code
        self.request_id = request_id


class DojahIdentityProvider:
    HOSTS = {"https://sandbox.dojah.io", "https://api.dojah.io"}

    def __init__(self, *, app_id: str, secret_key: str,
                 base_url: str = "https://sandbox.dojah.io",
                 client: httpx.Client | None = None, timeout_seconds: int = 25):
        normalized = base_url.rstrip("/")
        if not app_id or not secret_key:
            raise ValueError("Dojah App ID and secret are required.")
        if normalized not in self.HOSTS:
            raise ValueError("Unsupported Dojah API host.")
        if not 1 <= timeout_seconds <= 60:
            raise ValueError("Dojah timeout must be between 1 and 60 seconds.")
        self.app_id = app_id
        self.secret_key = secret_key
        self.base_url = normalized
        self.client = client
        self.timeout_seconds = timeout_seconds

    def _request(self, method: str, path: str, **kwargs) -> dict:
        request = self.client.request if self.client else httpx.request
        request_headers = {"Authorization": self.secret_key, "AppId": self.app_id}
        request_headers.update(kwargs.pop("headers", {}))
        try:
            response = request(
                method, f"${self.base_url}{path}",
                headers=request_headers,
                timeout=self.timeout_seconds, **kwargs,
            )
            response.raise_for_status()
            body = response.json()
        except httpx.HTTPStatusError as exc:
            response = exc.response
            raise DojahProviderError(
                "Dojah rejected the request.", status_code=response.status_code,
                provider_code=_safe_provider_code(response),
                request_id=_safe_request_id(response),
            ) from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise DojahProviderError("Dojah KYC is temporarily unavailable.") from exc
        if not isinstance(body, dict):
            raise DojahProviderError("Dojah returned an invalid response.")
        return body

    def verify_bvn(self, *, bvn: str) -> dict[str, str | bool]:
        """Call Dojah's documented server-side BVN lookup endpoint.

        The BVN is sent only in the outbound query and is never persisted or logged.
        """
        if not re.fullmatch(r"\d{11}", bvn):
            raise ValueError("BVN must contain exactly 11 digits.")
        body = self._request("GET", "/api/v1/kyc/bvn", params={"bvn": bvn})
        entity = body.get("entity")
        if not isinstance(entity, dict):
            raise DojahProviderError("Dojah returned no BVN verification record.")
        first = entity.get("first_name") or entity.get("firstname") or entity.get("firstName")
        last = entity.get("last_name") or entity.get("surname") or entity.get("lastName")
        if not isinstance(first, str) or not isinstance(last, str):
            raise DojahProviderError("Dojah returned an incomplete BVN record.")
        return {
            "first_name": first.strip(),
            "last_name": last.strip(),
            "provider_reference": str(entity.get("uuid") or "")[:255],
            "sandbox": self.base_url == "https://sandbox.dojah.io",
        }

    def initiate_verification(self, *, widget_id: str, identity_type: str,
                              first_name: str, last_name: str,
                              customer_reference: str) -> dict[str, str | bool]:
        identity_kind = identity_type.lower()
        if (identity_kind not in {"bvn", "nin"} or not widget_id
                or not customer_reference or len(customer_reference) > 64):
            raise ValueError("Invalid Dojah KYC session configuration.")
        body = self._request(
            "POST", "/api/v1/kyc/verification/initiate",
            headers={"Content-Type": "application/json"},
            json={
                "widget_id": widget_id, "type": f"{identity_kind}_with_selfie",
                "first_name": first_name, "last_name": last_name,
                "metadata": {"customer_id": customer_reference},
            },
        )
        entity = body.get("entity")
        if not isinstance(entity, dict):
            raise DojahProviderError("Dojah returned an invalid session.")
        ucode, reference_id = entity.get("ucode"), entity.get("reference_id")
        if (not isinstance(ucode, (str, int)) or not str(ucode).strip()
                or not isinstance(reference_id, (str, int))
                or not str(reference_id).strip()
                or entity.get("existing_verification") is True):
            raise DojahProviderError("Dojah returned an invalid or existing session.")
        return {
            "reference_id": str(reference_id)[:255],
            "url": f"https://identity.dojah.io/verify/{quote(str(ucode), safe='')}",
            "sandbox": self.base_url == "https://sandbox.dojah.io",
        }
