from datetime import datetime
from decimal import Decimal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
)

from app.models.destinations import (
    BeneficiaryCategory,
    WalletCategory,
)


class WalletCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=100)
    category: WalletCategory
    target_amount: Decimal | None = Field(default=None, gt=0, max_digits=18, decimal_places=2)
    description: str | None = Field(default=None, max_length=500)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Wallet name cannot be empty.")
        return value

    @field_validator("description")
    @classmethod
    def normalize_description(cls, value: str | None):
        if value is None:
            return None
        return value.strip() or None


class WalletUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=100)
    category: WalletCategory | None = None
    target_amount: Decimal | None = Field(default=None, gt=0, max_digits=18, decimal_places=2)
    description: str | None = Field(default=None, max_length=500)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str | None):
        if value is None:
            return value
        value = value.strip()
        if not value:
            raise ValueError("Wallet name cannot be empty.")
        return value

    @field_validator("description")
    @classmethod
    def normalize_description(cls, value: str | None):
        if value is None:
            return None
        return value.strip() or None


class WalletResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    category: WalletCategory
    description: str | None
    target_amount: Decimal | None
    currency_code: str
    created_at: datetime
    updated_at: datetime
    balance: Decimal
    balance_status: str
    target_progress: Decimal | None
    split_rule_status: str


class BeneficiaryCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=150)
    category: BeneficiaryCategory
    bank_name: str = Field(min_length=1, max_length=150)
    bank_code: str | None = Field(default=None, min_length=2, max_length=30)
    account_number: str = Field(min_length=10, max_length=10, pattern=r"^[0-9]{10}$")
    account_name: str | None = Field(default=None, max_length=150)
    narration: str | None = Field(default=None, max_length=140)

    @field_validator("name", "bank_name")
    @classmethod
    def validate_required_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("This field cannot be empty.")
        return value

    @field_validator("account_name", "narration")
    @classmethod
    def normalize_optional_text(cls, value: str | None):
        if value is None:
            return None
        return value.strip() or None


class BeneficiaryUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=150)
    category: BeneficiaryCategory | None = None
    bank_name: str | None = Field(default=None, min_length=1, max_length=150)
    bank_code: str | None = Field(default=None, min_length=2, max_length=30)
    account_number: str | None = Field(default=None, min_length=10, max_length=10, pattern=r"^[0-9]{10}$")
    account_name: str | None = Field(default=None, max_length=150)
    narration: str | None = Field(default=None, max_length=140)

    @field_validator("name", "bank_name")
    @classmethod
    def validate_required_text(cls, value: str | None):
        if value is None:
            return value
        value = value.strip()
        if not value:
            raise ValueError("This field cannot be empty.")
        return value

    @field_validator("account_name", "narration")
    @classmethod
    def normalize_optional_text(cls, value: str | None):
        if value is None:
            return None
        return value.strip() or None


class BeneficiaryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    category: BeneficiaryCategory
    bank_name: str
    bank_code: str | None
    account_number_masked: str
    account_name: str | None
    account_name_source: str | None
    narration: str | None
    account_validation_status: str
    account_verified_at: datetime | None
    created_at: datetime
    updated_at: datetime
    split_rule_status: str = "not_integrated"
    transfer_history_status: str = "not_integrated"



class BeneficiaryAccountLookupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account_number: str = Field(min_length=10, max_length=10, pattern=r"^[0-9]{10}$")
    bank_code: str = Field(min_length=2, max_length=30)


class BeneficiaryAccountLookupResponse(BaseModel):
    account_name: str
    account_number_masked: str
    bank_code: str


class BeneficiaryAccountConfirmationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account_name_confirmation: str = Field(min_length=1, max_length=150)

    @field_validator("account_name_confirmation")
    @classmethod
    def normalize_confirmation(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("Account name confirmation is required.")
        return value
