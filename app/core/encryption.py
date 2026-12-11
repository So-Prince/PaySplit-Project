import base64
import hashlib
import hmac

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import settings


class EncryptionError(Exception):
    """Raised when sensitive data cannot be encrypted or decrypted."""


def _derive_cipher(domain: bytes) -> Fernet:
    """
    Derive a domain-separated Fernet key from SECRET_KEY.

    This fallback supports development. Production deployments
    should configure dedicated encryption keys.
    """

    secret = settings.secret_key.get_secret_value().encode("utf-8")

    derived_key = hmac.new(
        secret,
        domain,
        hashlib.sha256,
    ).digest()

    return Fernet(base64.urlsafe_b64encode(derived_key))


def get_encryption_cipher() -> Fernet:
    """
    Return the beneficiary encryption cipher.
    """

    configured_key = settings.beneficiary_encryption_key

    if configured_key:
        key = configured_key.get_secret_value().encode("utf-8")
        return Fernet(key)

    return _derive_cipher(
        b"paysplit:beneficiary-account-number:v1"
    )


def get_salary_account_encryption_cipher() -> Fernet:
    """
    Return the salary-account encryption cipher.

    A dedicated SALARY_ACCOUNT_ENCRYPTION_KEY is preferred.
    """

    configured_key = settings.salary_account_encryption_key

    if configured_key:
        key = configured_key.get_secret_value().encode("utf-8")
        return Fernet(key)

    return _derive_cipher(
        b"paysplit:salary-account-number:v1"
    )


def _encrypt(value: str, cipher: Fernet) -> str:
    try:
        encrypted = cipher.encrypt(value.encode("utf-8"))
        return encrypted.decode("utf-8")

    except Exception as exc:
        raise EncryptionError(
            "Unable to securely encrypt sensitive information."
        ) from exc


def _decrypt(encrypted_value: str, cipher: Fernet) -> str:
    try:
        decrypted = cipher.decrypt(
            encrypted_value.encode("utf-8")
        )

        return decrypted.decode("utf-8")

    except (InvalidToken, ValueError) as exc:
        raise EncryptionError(
            "Unable to decrypt the stored information."
        ) from exc


def encrypt_value(value: str) -> str:
    """Encrypt a beneficiary account number."""

    return _encrypt(value, get_encryption_cipher())


def decrypt_value(encrypted_value: str) -> str:
    """Decrypt a beneficiary account number internally."""

    return _decrypt(
        encrypted_value,
        get_encryption_cipher(),
    )


def encrypt_salary_account_number(value: str) -> str:
    """Encrypt a salary-account number."""

    return _encrypt(
        value,
        get_salary_account_encryption_cipher(),
    )


def decrypt_salary_account_number(encrypted_value: str) -> str:
    """Decrypt a salary-account number for trusted internal use."""

    return _decrypt(
        encrypted_value,
        get_salary_account_encryption_cipher(),
    )


def mask_account_number(last_four_digits: str) -> str:
    """Return a masked account number."""

    return f"******{last_four_digits}"


def _get_auth_token_cipher() -> Fernet:
    """Use a dedicated domain-separated key for queued one-time auth tokens."""
    return _derive_cipher(b"paysplit:auth-email-token:v1")


def encrypt_auth_email_token(token: str) -> str:
    """Encrypt a short-lived raw auth token before placing it in the DB outbox."""
    return _encrypt(token, _get_auth_token_cipher())


def decrypt_auth_email_token(encrypted_token: str) -> str:
    """Decrypt a queued auth token only inside the trusted email worker."""
    return _decrypt(encrypted_token, _get_auth_token_cipher())
