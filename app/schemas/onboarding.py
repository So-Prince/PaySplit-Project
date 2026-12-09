from datetime import datetime

from pydantic import BaseModel

from app.models.verification import (
    IdentityType,
    LivenessStatus,
    VerificationStatus,
)


class OnboardingProfileStatus(BaseModel):
    completed: bool
    completed_at: datetime | None
    missing_fields: list[str]


class OnboardingVerificationStatus(BaseModel):
    started: bool
    identity_type: IdentityType | None
    status: VerificationStatus | None
    liveness_required: bool
    liveness_status: LivenessStatus | None
    action_required_reason: str | None
    failure_reason_code: str | None


class OnboardingFinancialAccess(BaseModel):
    configuration_allowed: bool
    restricted_operations_allowed: bool
    restriction_code: str | None
    message: str


class SalaryAccountReadiness(BaseModel):
    status: str
    provisionable: bool
    message: str


class OnboardingStatusResponse(BaseModel):
    account_active: bool
    email_verified: bool
    profile: OnboardingProfileStatus
    identity_verification: OnboardingVerificationStatus
    financial_access: OnboardingFinancialAccess
    salary_account: SalaryAccountReadiness
    onboarding_status: str
    next_step: str