from datetime import date, datetime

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
