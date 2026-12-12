from pydantic import BaseModel


class AdminCustomerSummary(BaseModel):
    customers_total: int
    customers_verified: int
    customers_unverified: int
    confirmed_salary_receipts_by_currency: dict[str, int]


class AdminCustomerListItem(BaseModel):
    id: int
    email: str
    first_name: str | None
    last_name: str | None
    phone_number: str | None
    country_code: str | None
    is_active: bool
    is_email_verified: bool
    verification_status: str
    liveness_status: str
    salary_account_status: str | None
    salary_account_eligible: bool
    salary_account_ineligibility_reason: str | None
    created_at: str


class AdminCustomerPage(BaseModel):
    items: list[AdminCustomerListItem]
    limit: int
    offset: int
    total: int


class AdminCustomerDetail(BaseModel):
    customer: dict
    verification: dict
    salary_transactions: list[dict]
    salary_accounts: list[dict]
    wallets: list[dict]
    beneficiaries: list[dict]
    split_rules: list[dict]
    split_executions: list[dict]


class AdminSalaryTransactionItem(BaseModel):
    id: int
    user_id: int | None
    transaction_reference: str
    transaction_type: str
    status: str
    currency_code: str
    amount_minor: int
    source_system: str | None
    provider_reference: str | None
    failure_code: str | None
    created_at: str
    posted_at: str | None


class AdminSalaryTransactionPage(BaseModel):
    items: list[AdminSalaryTransactionItem]
    limit: int
    offset: int
    total: int


class AdminSalaryTransactionDetail(AdminSalaryTransactionItem):
    description: str | None
    entries: list[dict]
    split_execution: dict | None


class AdminSplitExecutionPage(BaseModel):
    items: list[dict]
    limit: int
    offset: int
    total: int
