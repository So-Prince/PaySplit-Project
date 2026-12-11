"""Guarded salary-account number encryption using PaySplit's shared cipher."""
from app.core.config import settings
from app.core.encryption import (
    EncryptionError,
    decrypt_salary_account_number as _decrypt,
    encrypt_salary_account_number as _encrypt,
)


class SalaryAccountEncryptionError(RuntimeError):
    """Raised when salary-account encryption is unavailable or invalid."""


def _require_dedicated_key() -> None:
    # The shared encryption module has a domain-separated SECRET_KEY fallback
    # for development. DVA activation requires the dedicated key so the
    # account-number encryption key can be managed independently.
    if settings.salary_account_encryption_key is None:
        raise SalaryAccountEncryptionError(
            "SALARY_ACCOUNT_ENCRYPTION_KEY is required to persist salary-account details."
        )


def encrypt_salary_account_number(account_number: str) -> str:
    if not isinstance(account_number, str) or len(account_number) != 10 or not account_number.isdigit():
        raise SalaryAccountEncryptionError(
            "A numeric Nigerian salary-account number containing 10 digits is required."
        )
    _require_dedicated_key()
    try:
        return _encrypt(account_number)
    except EncryptionError as exc:
        raise SalaryAccountEncryptionError(
            "Salary-account details could not be encrypted."
        ) from exc


def decrypt_salary_account_number(encrypted_value: str) -> str:
    _require_dedicated_key()
    try:
        return _decrypt(encrypted_value)
    except EncryptionError as exc:
        raise SalaryAccountEncryptionError(
            "Salary-account details could not be decrypted."
        ) from exc
