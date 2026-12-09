import hashlib
import hmac
import re
import time


_HEX_SHA512 = re.compile(r"^[0-9a-f]{128}$")
_DIGITS = re.compile(r"^[0-9]+$")
_TOLERANCE_SECONDS = 300


def verify_paystack_signature(
    *,
    raw_body: bytes,
    paystack_signature: str | None,
    legacy_signature: str | None,
    webhook_signing_secret: str | None,
    legacy_secret_key: str | None,
    now: int | None = None,
) -> bool:
    """
    Verify Paystack's timestamped Paystack-Signature header.

    During migration only, fall back to the deprecated
    X-Paystack-Signature when the new header is absent. The raw request
    bytes must be supplied; parsing and re-serializing JSON is unsafe.
    """
    if not isinstance(raw_body, bytes):
        return False

    if paystack_signature:
        if not webhook_signing_secret:
            return False

        timestamp = None
        signatures: list[str] = []
        for part in paystack_signature.split(","):
            key, separator, value = part.partition("=")
            if not separator:
                continue
            key = key.strip()
            value = value.strip()
            if key == "t":
                if timestamp is not None or not _DIGITS.fullmatch(value):
                    return False
                timestamp = int(value)
            elif key == "v1":
                _, separator, signature = value.partition(":")
                if separator and _HEX_SHA512.fullmatch(signature):
                    signatures.append(signature)

        if timestamp is None or not signatures:
            return False

        current_time = int(time.time()) if now is None else int(now)
        if abs(current_time - timestamp) > _TOLERANCE_SECONDS:
            return False

        message = str(timestamp).encode("ascii") + b"." + raw_body
        expected = hmac.new(
            webhook_signing_secret.encode("utf-8"),
            message,
            hashlib.sha512,
        ).hexdigest()
        return any(hmac.compare_digest(expected, candidate) for candidate in signatures)

    if not legacy_signature or not legacy_secret_key:
        return False
    if not _HEX_SHA512.fullmatch(legacy_signature):
        return False

    expected = hmac.new(
        legacy_secret_key.encode("utf-8"),
        raw_body,
        hashlib.sha512,
    ).hexdigest()
    return hmac.compare_digest(expected, legacy_signature)
