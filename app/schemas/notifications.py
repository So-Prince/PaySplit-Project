from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator


class NotificationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    notification_type: str
    title: str
    body: str
    data: dict | None
    read_at: datetime | None
    created_at: datetime


class UnreadNotificationCountResponse(BaseModel):
    unread_count: int


class MarkAllNotificationsReadResponse(BaseModel):
    updated_count: int


class NotificationPreferencesResponse(BaseModel):
    salary_received_email_enabled: bool = True
    successful_disbursement_email_enabled: bool = True
    monthly_split_summary_email_enabled: bool = True
    mandatory_email_types: list[str] = Field(default_factory=lambda: [
        "email_verification",
        "password_reset",
        "verification_result",
        "beneficiary_payout_failed",
        "beneficiary_payout_reversed",
    ])
    supported_optional_channels: list[str] = Field(default_factory=lambda: ["email"])


class NotificationPreferencesUpdate(BaseModel):
    salary_received_email_enabled: bool | None = None
    successful_disbursement_email_enabled: bool | None = None
    monthly_split_summary_email_enabled: bool | None = None

    @model_validator(mode="after")
    def require_at_least_one_preference(self):
        if not self.model_fields_set:
            raise ValueError("At least one notification preference must be supplied.")
        if any(value is None for value in self.model_dump(exclude_unset=True).values()):
            raise ValueError("Notification preference values must be true or false.")
        return self
