from datetime import datetime
from decimal import Decimal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from app.models.split_rule import (
    AllocationType,
    SplitRuleStatus,
)


class SplitRuleCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    destination_type: str
    destination_id: int = Field(gt=0)
    allocation_type: AllocationType
    allocation_value: Decimal = Field(gt=0, max_digits=18, decimal_places=4)
    priority: int = Field(ge=1, le=10)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Rule name cannot be empty.")
        return value

    @field_validator("destination_type")
    @classmethod
    def validate_destination_type(cls, value: str) -> str:
        value = value.strip().lower()
        if value not in {"wallet", "beneficiary"}:
            raise ValueError(
                "Destination type must be 'wallet' or 'beneficiary'."
            )
        return value

    @model_validator(mode="after")
    def validate_allocation(self):
        if self.allocation_type == AllocationType.PERCENTAGE:
            if self.allocation_value > Decimal("100"):
                raise ValueError(
                    "Percentage allocation cannot exceed 100."
                )

        if self.allocation_type == AllocationType.FIXED:
            if self.allocation_value.as_tuple().exponent < -2:
                raise ValueError(
                    "Fixed amount can have at most two decimal places."
                )

        return self


class SplitRuleUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=100)
    allocation_type: AllocationType | None = None
    allocation_value: Decimal | None = Field(
        default=None,
        gt=0,
        max_digits=18,
        decimal_places=4,
    )
    priority: int | None = Field(default=None, ge=1, le=10)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str | None) -> str | None:
        if value is None:
            return None

        value = value.strip()
        if not value:
            raise ValueError("Rule name cannot be empty.")

        return value


class SplitRuleDestinationResponse(BaseModel):
    type: str
    id: int
    name: str
    category: str


class SplitRuleResponse(BaseModel):
    id: int
    name: str
    destination: SplitRuleDestinationResponse
    allocation_type: AllocationType
    allocation_value: Decimal
    priority: int
    status: SplitRuleStatus
    created_at: datetime
    updated_at: datetime


class SplitRuleStatusResponse(BaseModel):
    message: str
    rule: SplitRuleResponse