from datetime import datetime
from enum import Enum

from pydantic import BaseModel, ConfigDict


class TransactionStatusFilter(str, Enum):
    PENDING = "pending"
    POSTED = "posted"
    FAILED = "failed"


class TransactionTypeFilter(str, Enum):
    SALARY_RECEIPT = "salary_receipt"
    WALLET_ALLOCATION = "wallet_allocation"
    WALLET_TRANSFER = "wallet_transfer"
    BENEFICIARY_TRANSFER = "beneficiary_transfer"
    TRANSACTION_FEE = "transaction_fee"
    REVERSAL = "reversal"
    ADJUSTMENT = "adjustment"


class TransactionListItem(BaseModel):
    id: int
    transaction_reference: str
    transaction_type: str
    status: str
    currency_code: str
    amount_minor: int
    description: str | None
    failure_code: str | None
    failure_message: str | None
    created_at: datetime
    posted_at: datetime | None


class TransactionDetail(TransactionListItem):
    model_config = ConfigDict(from_attributes=True)
    entries: list[dict]



class TransactionReceipt(TransactionDetail):
    receipt_issued_at: datetime
    split_execution: dict | None = None
