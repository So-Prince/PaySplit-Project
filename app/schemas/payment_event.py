from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class ProviderPaymentEventRequest(BaseModel):
    """Normalized provider event contract for the generic HMAC adapter."""

    model_config = ConfigDict(extra="forbid")

    event_reference: str = Field(min_length=1, max_length=150)
    event_type: Literal["payment.updated", "payment.settled"]
    payment_reference: str = Field(min_length=1, max_length=150)
    account_reference: str = Field(min_length=1, max_length=150)
    amount_minor: int = Field(gt=0, le=9_000_000_000_000_000, strict=True)
    currency_code: str = Field(min_length=3, max_length=3)
    settlement_status: Literal["pending", "settled", "failed"]
    payment_category: Literal["salary", "other", "unknown"]
    settled_at: datetime | None = None

    @field_validator(
        "event_reference", "payment_reference", "account_reference"
    )
    @classmethod
    def normalize_references(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Provider references cannot be empty.")
        return value

    @field_validator("currency_code")
    @classmethod
    def normalize_currency(cls, value: str) -> str:
        value = value.upper()
        if not value.isalpha():
            raise ValueError("Currency code must contain three letters.")
        return value

    @model_validator(mode="after")
    def validate_settlement_timestamp(self):
        if self.settlement_status == "settled" and self.settled_at is None:
            raise ValueError("Settled payments must include settled_at.")
        if self.settled_at is not None and self.settled_at.utcoffset() is None:
            raise ValueError("settled_at must include a timezone.")
        return self
