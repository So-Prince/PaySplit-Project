"""HePaid webhook signature verification.

HePaid signs the exact raw request body as HMAC-SHA256 over
<unix-timestamp>.<raw-body>. The whsec_ prefix is part of the secret.
"""
import hashlib
import hmac
import time


def verify_hepaid_signature(
    *,
    raw_body: bytes,
    signature_header: str | None,
    signing_secret: str | None,
    now_timestamp: int | None = None,
    tolerance_seconds: int = 300,
) -> bool:
    if not signing_secret or not signature_header or tolerance_seconds <= 0:
        return False
    parts: dict[str, str] = {}
    for component in signature_header.split(","):
        key, separator, value = component.strip().partition("=")
        if not separator or key in parts:
            return False
        parts[key] = value
    timestamp_text = parts.get("t")
    supplied = parts.get("v1")
    if not timestamp_text or not supplied or not timestamp_text.isdigit():
        return False
    try:
        timestamp = int(timestamp_text)
    except (TypeError, ValueError):
        return False
    current = int(time.time()) if now_timestamp is None else int(now_timestamp)
    if abs(current - timestamp) > tolerance_seconds:
        return False
    expected = hmac.new(
        signing_secret.encode("utf-8"),
        str(timestamp).encode("ascii") + b"." + raw_body,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, supplied.lower())
