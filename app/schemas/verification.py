from datetime import datetime
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field

from app.models.verification import (
    IdentityType,
    LivenessStatus,
    VerificationStatus,
)


class NigerianIdentityType(str, Enum):
    BVN = "bvn"
    NIN = "nin"


class VerificationStartRequest(BaseModel):
    identity_type: NigerianIdentityType
    # Used only for the direct Ninja verify-mode request; never persisted or returned.
    id_number: str = Field(min_length=11, max_length=11, pattern=r"^\d{11}$")


class VerificationRecordResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    country_code: str
    identity_type: IdentityType
    status: VerificationStatus
    provider_name: str | None
    provider_status: str | None
    failure_reason_code: str | None
    action_required_reason: str | None
    liveness_required: bool
    liveness_status: LivenessStatus
    submitted_at: datetime | None
    decision_at: datetime | None
    created_at: datetime
    updated_at: datetime


class VerificationStatusResponse(BaseModel):
    verification: VerificationRecordResponse | None
    message: str


class HostedVerificationLinkResponse(BaseModel):
    verification: VerificationRecordResponse
    verification_url: str
    expires_at: datetime | None
    sandbox: bool
    message: str
