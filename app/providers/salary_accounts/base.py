from dataclasses import dataclass
from enum import Enum
from typing import Protocol


class ProviderProvisioningStatus(str, Enum):
    PENDING = "pending"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


@dataclass(frozen=True)
class SalaryAccountProvisioningRequest:
    """
    Provider-neutral request to provision a salary account.

    The idempotency key must remain unchanged when retrying
    the same logical provisioning request.
    """

    user_reference: str
    idempotency_key: str
    currency_code: str = "NGN"
    email: str | None = None
    first_name: str | None = None
    last_name: str | None = None
    phone_number: str | None = None
    # Financial Services DVA validation data: request-scoped only, never persisted.
    bvn: str | None = None
    identity_type: str | None = None
    identity_number: str | None = None
    bank_account_number: str | None = None
    bank_code: str | None = None
    consent_to_dva_identity_validation: bool = False


@dataclass(frozen=True)
class SalaryAccountProviderResult:
    """
    Standardized response returned by a salary-account provider.

    Account details must never be exposed directly through
    public API responses or stored without encryption.
    """

    provider_name: str
    status: ProviderProvisioningStatus
    provider_request_reference: str

    provider_account_reference: str | None = None
    bank_name: str | None = None
    account_name: str | None = None
    account_number: str | None = None
    currency_code: str = "NGN"

    failure_code: str | None = None
    failure_message: str | None = None

    is_simulated: bool = False

    def __post_init__(self):
        if not isinstance(self.status, ProviderProvisioningStatus):
            raise ValueError(
                "Provider returned an unsupported provisioning status."
            )

        if not isinstance(self.provider_name, str):
            raise ValueError("Provider name must be a string.")

        if not self.provider_name.strip():
            raise ValueError("Provider name cannot be empty.")

        if len(self.provider_name) > 100:
            raise ValueError("Provider name exceeds the maximum length.")

        if not isinstance(self.provider_request_reference, str):
            raise ValueError(
                "Provider request reference must be a string."
            )

        if not self.provider_request_reference.strip():
            raise ValueError(
                "Provider request reference cannot be empty."
            )

        if len(self.provider_request_reference) > 150:
            raise ValueError(
                "Provider request reference exceeds the maximum length."
            )

        if not isinstance(self.currency_code, str):
            raise ValueError("Currency code must be a string.")

        if len(self.currency_code) != 3 or not self.currency_code.isalpha():
            raise ValueError("Currency code must contain three letters.")

        if self.status == ProviderProvisioningStatus.SUCCEEDED:
            required_details = (
                self.provider_account_reference,
                self.bank_name,
                self.account_name,
                self.account_number,
            )

            if not all(
                isinstance(value, str) and value.strip()
                for value in required_details
            ):
                raise ValueError(
                    "A successful provisioning response must "
                    "contain complete account details."
                )

        if self.status == ProviderProvisioningStatus.FAILED:
            if not isinstance(self.failure_code, str) or not self.failure_code.strip():
                raise ValueError(
                    "A failed provisioning response must include "
                    "a failure code."
                )

            if not isinstance(self.failure_message, str) or not self.failure_message.strip():
                raise ValueError(
                    "A failed provisioning response must include "
                    "a failure message."
                )


class SalaryAccountProvider(Protocol):
    """
    Contract for salary-account provisioning providers.

    Each provider must expose a stable canonical provider name.
    """

    provider_name: str

    def request_salary_account(
        self,
        request: SalaryAccountProvisioningRequest,
    ) -> SalaryAccountProviderResult:
        ...