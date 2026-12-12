from pydantic import BaseModel, EmailStr, Field


class AdminLoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)
    totp_code: str = Field(pattern=r"^\d{6}$")


class AdminTokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int
    admin_id: int
    email: EmailStr
    role: str


class AdminMessageResponse(BaseModel):
    message: str


class AdminOverviewResponse(BaseModel):
    generated_at: str
    customers_total: int
    customers_active: int
    payouts_by_status: dict[str, int]
    funding_statements_by_status: dict[str, int]
    product_events_last_24h: int

class AdminAuditEntry(BaseModel):
    id: int
    admin_id: int | None
    action: str
    target_type: str | None
    target_id: str | None
    purpose_code: str
    request_id: str | None
    outcome: str
    created_at: str


class AdminAuditPage(BaseModel):
    items: list[AdminAuditEntry]
    limit: int
    offset: int


class AdminRefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=32, max_length=256)


class AdminPayoutQueueItem(BaseModel):
    id: int
    transfer_reference: str
    provider: str
    amount_minor: int
    currency_code: str
    status: str
    failure_code: str | None
    created_at: str


class AdminPayoutQueuePage(BaseModel):
    items: list[AdminPayoutQueueItem]
    limit: int
    offset: int


class AdminReconciliationExceptionItem(BaseModel):
    statement_reference: str
    provider: str
    provider_entry_reference: str
    direction: str
    amount_minor: int
    currency_code: str
    status: str
    discrepancy_code: str | None
    created_at: str


class AdminReconciliationExceptionPage(BaseModel):
    items: list[AdminReconciliationExceptionItem]
    limit: int
    offset: int



class AdminForgotPasswordRequest(BaseModel):
    email: EmailStr


class AdminResetPasswordRequest(BaseModel):
    token: str = Field(min_length=32, max_length=256)
    new_password: str = Field(min_length=12, max_length=128)
    totp_code: str = Field(pattern=r"^\\d{6}$")


class AdminChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=12, max_length=128)
    totp_code: str = Field(pattern=r"^\\d{6}$")


class AdminProfileResponse(BaseModel):
    admin_id: int
    email: EmailStr
    role: str
    is_active: bool
    created_at: str
    updated_at: str
