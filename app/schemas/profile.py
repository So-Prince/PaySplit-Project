from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.auth import UserResponse


class ProfileUpdateRequest(BaseModel):
    # Optional here so accounts created before Phase 3.1 can complete
    # their missing name fields without a separate migration workflow.
    first_name: str | None = Field(default=None, min_length=1, max_length=100)
    last_name: str | None = Field(default=None, min_length=1, max_length=100)
    country_code: str = Field(min_length=2, max_length=2)
    phone_number: str = Field(min_length=4, max_length=30)

    @field_validator("first_name", "last_name")
    @classmethod
    def normalize_optional_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = " ".join(value.split())
        if not normalized:
            raise ValueError("Name cannot be blank.")
        return normalized

    @field_validator("country_code")
    @classmethod
    def normalize_country_code(cls, value: str) -> str:
        return value.strip().upper()

    @field_validator("phone_number")
    @classmethod
    def normalize_phone_number(cls, value: str) -> str:
        return value.strip()


class ProfileResponse(UserResponse):
    model_config = ConfigDict(from_attributes=True)


class ProfileStatusResponse(BaseModel):
    profile_completed: bool
    profile_completed_at: datetime | None
    missing_fields: list[str]
