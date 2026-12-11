import base64
import hashlib
import hmac
import secrets
import struct
import time

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import settings


def _totp_cipher() -> Fernet:
    if settings.admin_mfa_encryption_key is not None:
        return Fernet(settings.admin_mfa_encryption_key.get_secret_value().encode("ascii"))
    if settings.app_env.lower() in {"production", "prod"}:
        raise RuntimeError("ADMIN_MFA_ENCRYPTION_KEY is required in production.")
    secret = settings.secret_key.get_secret_value().encode("utf-8")
    key = hmac.new(secret, b"paysplit:admin-totp:v1", hashlib.sha256).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt_totp_secret(secret: str) -> str:
    return _totp_cipher().encrypt(secret.encode("ascii")).decode("ascii")


def decrypt_totp_secret(value: str) -> str:
    try:
        return _totp_cipher().decrypt(value.encode("ascii")).decode("ascii")
    except (InvalidToken, ValueError, UnicodeError) as exc:
        raise ValueError("Unable to decrypt administrator MFA secret.") from exc


def generate_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def verify_totp(secret: str, code: str, *, now: int | None = None, window: int = 1) -> int | None:
    if not code.isdigit() or len(code) != 6:
        return None
    timestamp = int(time.time() if now is None else now)
    current_counter = timestamp // 30
    normalized = secret.strip().upper()
    padded = normalized + ("=" * ((8 - len(normalized) % 8) % 8))
    try:
        key = base64.b32decode(padded, casefold=True)
    except (ValueError, base64.binascii.Error):
        return None
    for counter in range(current_counter - window, current_counter + window + 1):
        digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
        offset = digest[-1] & 0x0F
        binary = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
        candidate = f"{binary % 1_000_000:06d}"
        if hmac.compare_digest(candidate, code):
            return counter
    return None


def create_admin_access_token(admin_id: int, session_id: int) -> str:
    import jwt
    from datetime import datetime, timedelta, timezone

    now = datetime.now(timezone.utc)
    return jwt.encode(
        {
            "sub": str(admin_id),
            "sid": session_id,
            "type": "admin_access",
            "iat": now,
            "exp": now + timedelta(minutes=10),
            "jti": secrets.token_urlsafe(16),
        },
        settings.secret_key.get_secret_value(),
        algorithm="HS256",
    )


def decode_admin_access_token(token: str) -> dict:
    import jwt

    payload = jwt.decode(
        token,
        settings.secret_key.get_secret_value(),
        algorithms=["HS256"],
        options={"require": ["sub", "sid", "type", "iat", "exp", "jti"]},
    )
    if payload.get("type") != "admin_access":
        raise jwt.InvalidTokenError("Invalid administrator token type")
    return payload
