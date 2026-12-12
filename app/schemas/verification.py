from datetime import datetime
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field

from app.models.verification import IdentityType, LivenessStatus, VerificationStatus


class NigerianIdentityType(str, Enum):
    BVN = "bvn"
    NIN = "nin"


class BVNLookupRequest(BaseModel):
    bvn: str = Field(pattern=r"^\\d{11}$")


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


class BVNLookupResponse(BaseModel):
    verification: VerificationRecordResponse
    identity_match: bool
    matched_fields: list[str]
    liveness_required: bool
    message: str


class VerificationStatusResponse(BaseModel):
    verification: VerificationRecordResponse | None
    message: str


class HostedVerificationLinkResponse(BaseModel):
    verification: VerificationRecordResponse
    verification_url: str
    expires_at: datetime | None
    sandbox: bool
    message: str
