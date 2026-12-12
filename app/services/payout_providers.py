"""Provider-neutral payout contracts.

Monnify payout dispatch is deliberately unavailable until the complete
Sandbox disbursement workflow, source-wallet configuration and reconciliation
acceptance tests are implemented. This module contains no legacy provider
adapter and cannot dispatch money.
"""
from dataclasses import dataclass
from typing import Protocol


class PayoutProviderError(Exception):
    def __init__(self, message: str, *, code: str = "provider_error", retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.retryable = retryable


@dataclass(frozen=True)
class ResolvedBankAccount:
    account_name: str
    account_number: str
    bank_code: str


@dataclass(frozen=True)
class ProviderRecipient:
    recipient_code: str
    name: str
    account_number_last4: str
    bank_code: str


@dataclass(frozen=True)
class ProviderTransfer:
    reference: str
    provider_code: str | None
    status: str
    amount_minor: int
    currency_code: str
    fee_minor: int = 0


class PayoutProvider(Protocol):
    name: str

    def list_banks(self) -> list[dict[str, str]]: ...
    def resolve_account(self, *, account_number: str, bank_code: str) -> ResolvedBankAccount: ...
    def create_recipient(self, *, name: str, account_number: str, bank_code: str, currency_code: str) -> ProviderRecipient: ...
    def initiate_transfer(self, *, amount_minor: int, recipient_code: str, reference: str, reason: str, currency_code: str) -> ProviderTransfer: ...
    def verify_transfer(self, *, reference: str) -> ProviderTransfer: ...
    def get_balance_minor(self, *, currency_code: str) -> int: ...


def get_payout_provider() -> PayoutProvider:
    raise PayoutProviderError(
        "Monnify payout dispatch is not enabled. Bank validation and disbursement "
        "must remain unavailable until the Monnify payout adapter passes acceptance.",
        code="provider_not_configured",
        retryable=False,
    )
