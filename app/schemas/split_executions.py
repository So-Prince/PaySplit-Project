from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class SplitExecutionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    salary_receipt_transaction_id: int = Field(gt=0)


class SplitAllocationResponse(BaseModel):
    id: int
    split_rule_id: int | None
    rule_name: str
    allocation_type: str
    allocation_value: Decimal
    priority: int
    destination_type: str
    destination_id: int
    destination_name: str
    destination_category: str | None
    requested_minor: int
    available_minor: int
    allocated_minor: int
    status: str
    skip_reason: str | None
    journal_transaction_id: int | None
    created_at: datetime


class SplitExecutionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    salary_receipt_transaction_id: int
    execution_type: str
    status: str
    currency_code: str
    original_salary_minor: int
    available_minor: int
    allocated_minor: int
    remaining_minor: int
    initiated_at: datetime
    completed_at: datetime | None
    allocations: list[SplitAllocationResponse]


class SplitExecutionListItem(BaseModel):
    id: int
    salary_receipt_transaction_id: int
    execution_type: str
    status: str
    currency_code: str
    original_salary_minor: int
    available_minor: int
    allocated_minor: int
    remaining_minor: int
    initiated_at: datetime
    completed_at: datetime | None


class SplitExecutionPreviewResponse(BaseModel):
    salary_receipt_transaction_id: int
    currency_code: str
    original_salary_minor: int
    current_salary_balance_minor: int
    previously_allocated_minor: int
    available_for_this_receipt_minor: int
    rules: list[dict]