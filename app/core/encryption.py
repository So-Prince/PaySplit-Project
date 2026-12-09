import base64
import hashlib
import hmac

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import settings


class EncryptionError(Exception):
    """Raised when sensitive data cannot be encrypted or decrypted."""


def get_encryption_cipher() -> Fernet:
    """
    Return the Fernet encryption cipher.

    A dedicated BENEFICIARY_ENCRYPTION_KEY is preferred.

    During development, the application can derive a separate
    encryption key from SECRET_KEY using domain separation.

    Production deployments should configure a dedicated,
    securely managed encryption key.
    """

    configured_key = settings.beneficiary_encryption_key

    if configured_key:
        key = configured_key.get_secret_value().encode("utf-8")
        return Fernet(key)

    secret = settings.secret_key.get_secret_value().encode("utf-8")

    derived_key = hmac.new(
        secret,
        b"paysplit:beneficiary-account-number:v1",
        hashlib.sha256,
    ).digest()

    return Fernet(base64.urlsafe_b64encode(derived_key))


def encrypt_value(value: str) -> str:
    """Encrypt a sensitive string before database storage."""

    try:
        cipher = get_encryption_cipher()
        encrypted = cipher.encrypt(value.encode("utf-8"))
        return encrypted.decode("utf-8")

    except Exception as exc:
        raise EncryptionError(
            "Unable to securely encrypt sensitive information."
        ) from exc


def decrypt_value(encrypted_value: str) -> str:
    """
    Decrypt a stored value for trusted internal processing.

    Never return decrypted beneficiary account numbers
    through ordinary API response schemas.
    """

    try:
        cipher = get_encryption_cipher()

        decrypted = cipher.decrypt(
            encrypted_value.encode("utf-8")
        )

        return decrypted.decode("utf-8")

    except (InvalidToken, ValueError) as exc:
        raise EncryptionError(
            "Unable to decrypt the stored information."
        ) from exc


def mask_account_number(last_four_digits: str) -> str:
    """Return a masked account number."""

    return f"******{last_four_digits}"
