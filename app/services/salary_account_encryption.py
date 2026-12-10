"""Authenticated encryption for sensitive salary-account identifiers."""
from cryptography.fernet import Fernet, InvalidToken

from app.core.config import settings


class SalaryAccountEncryptionError(RuntimeError):
    """Raised when salary-account encryption is unavailable or invalid."""


def _fernet() -> Fernet:
    configured = settings.salary_account_encryption_key
    if configured is None:
        raise SalaryAccountEncryptionError(
            "SALARY_ACCOUNT_ENCRYPTION_KEY is required to persist salary-account details."
        )
    key = configured.get_secret_value().encode("ascii")
    try:
        return Fernet(key)
    except (ValueError, UnicodeEncodeError) as exc:
        raise SalaryAccountEncryptionError(
            "SALARY_ACCOUNT_ENCRYPTION_KEY is not a valid Fernet key."
        ) from exc


def encrypt_salary_account_number(account_number: str) -> str:
    if not isinstance(account_number, str) or not account_number.isdigit():
        raise SalaryAccountEncryptionError("A numeric salary-account number is required.")
    if len(account_number) != 10:
        raise SalaryAccountEncryptionError("A Nigerian salary-account number must contain 10 digits.")
    return _fernet().encrypt(account_number.encode("ascii")).decode("ascii")


def decrypt_salary_account_number(encrypted_value: str) -> str:
    if not isinstance(encrypted_value, str) or not encrypted_value:
        raise SalaryAccountEncryptionError("Encrypted salary-account details are unavailable.")
    try:
        return _fernet().decrypt(encrypted_value.encode("ascii")).decode("ascii")
    except (InvalidToken, UnicodeEncodeError, ValueError) as exc:
        raise SalaryAccountEncryptionError(
            "Salary-account details could not be decrypted."
        ) from exc
