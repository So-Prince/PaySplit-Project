from datetime import date, datetime

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class SalarySettingsUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_salary_day: int = Field(ge=1, le=31)


class SalarySettingsResponse(BaseModel):
    expected_salary_day: int | None
    next_expected_salary_date: date | None
    message: str


class SalaryAccountResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    status: str
    provisionable: bool
    provider_name: str | None = None
    bank_name: str | None = None
    account_name: str | None = None
    account_number_masked: str | None = None
    currency_code: str | None = None
    provisioned_at: datetime | None = None
    message: str


class SalaryProvisioningRequestResponse(BaseModel):
    id: int
    status: str
    provider_name: str
    provider_request_reference: str | None
    failure_code: str | None
    failure_message: str | None
    is_simulated: bool
    requires_reconciliation: bool
    requested_at: datetime
    completed_at: datetime | None
    message: str


class SalaryAccountFinancialSummaryResponse(BaseModel):
    account_status: str
    currency_code: str | None
    balance_minor: int
    balance_status: str
    total_received_minor: int
    receipt_count: int


class SalaryReceiptListItem(BaseModel):
    id: int
    transaction_reference: str
    status: str
    currency_code: str
    amount_minor: int
    description: str | None
    created_at: datetime
    posted_at: datetime | None



class PaystackDvaValidationRequest(BaseModel):
    """One-time, consented inputs for Financial Services DVA validation.

    Values are forwarded to Paystack only and must never be persisted or logged.
    """

    model_config = ConfigDict(extra="forbid")

    consent_to_identity_validation: Literal[True]
    bvn: str = Field(min_length=11, max_length=11, pattern=r"^\d{11}$")
    bank_account_number: str = Field(
        min_length=10, max_length=10, pattern=r"^\d{10}$"
    )
    bank_code: str = Field(min_length=3, max_length=6, pattern=r"^\d{3,6}$")


class HePaidVirtualAccountIdentityRequest(BaseModel):
    """Consent and request-scoped BVN/NIN input for HePaid virtual-account provisioning."""

    model_config = ConfigDict(extra="forbid")

    consent_to_identity_validation: Literal[True]
    identity_type: Literal["BVN", "NIN"]
    identity_number: str = Field(min_length=11, max_length=11, pattern=r"^\\d{11}$")
