# HePaid integration implementation status

Implementation: `main` (HePaid provider integration)

## Implemented

- HePaid v1 client for bank listing, bank-account resolution, virtual-account
  creation, transaction verification, transfer creation and transfer lookup.
- Exact test/live API-host and secret-key pairing; arbitrary HTTPS hosts cannot
  receive HePaid credentials.
- Incoming-credit verification binds the provider-confirmed payment to the
  signed webhook's virtual-account reference by retrieving that account and
  matching its HePaid ID to the transaction's documented `virtualAccountId`.
  It also checks exact integer amounts, NGN currency, VirtualAccount source
  and timezone-aware `paidAt`. The webhook alone is never treated as proof
  that a payment settled.
- Secret-key prefix and test/live base-URL checks; write requests require an
  `Idempotency-Key`.
- Raw-body HMAC-SHA256 webhook verification using the full `whsec_` secret
  and a five-minute timestamp tolerance.
- `POST /api/v1/webhooks/hepaid` verifies event headers against the signed
  body, deduplicates provider event IDs and writes supported events to the
  transactional outbox.
- Salary-account provisioning uses HePaid virtual accounts and the documented
  `identity.number` / `identity.type` fields. Explicit BVN/NIN consent is
  required; raw identity data is not persisted.
- Pending virtual accounts are reconciled by
  `GET /v1/virtual-accounts/{reference}`; the create request is never repeated.
- Incoming credits are verified with HePaid before the existing incoming-payment
  ledger service can post a salary receipt.
- Beneficiary bank listing/account resolution, transfer dispatch, transfer
  verification, durable payout outbox processing and fee/reversal accounting.
- Payout dispatch remains fail-closed behind the independent provider,
  settlement, funding and live-dispatch gates.

## HePaid wallet balance is not organisation payout balance

The supplied HePaid documentation includes `GET /v1/wallets/{reference}`.
It returns a `WalletDto` for a **customer's wallet**: a customer balance with
HePaid, funded through that wallet's funding account and spent by transfers
out. Its `balance.available` and `balance.inTransit` fields describe that
specific customer wallet.

This endpoint is not documented as the HePaid organisation's settlement or
merchant balance. It must not be used by PaySplit's payout preflight to infer
how much the organisation can spend on beneficiary transfers. PaySplit's
internal Wallet destinations are also not interchangeable with HePaid
customer-owned wallets.

The supplied virtual-account documentation says incoming virtual-account
payments credit "your balance", while the transfer documentation says
transfers debit the organisation's available balance plus fees. It also
documents that virtual accounts and transfers are unavailable to organisations
on direct-split settlement. These statements do not, by themselves, define a
read API for the organisation balance or prove the settlement configuration
of PaySplit's HePaid product.

## Remaining provider acceptance blockers

- **No organisation-level balance inquiry contract has been supplied.** The
  customer-wallet endpoint above is not a substitute. The adapter deliberately
  returns `hepaid_balance_contract_pending`; it does not guess an endpoint,
  treat an unknown balance as zero, or claim funds are available.
- The read-only command `python -m app.workers.payout_preflight` checks
  authenticated bank-directory access. Until an organisation-level balance
  contract is integrated, it reports `status=incomplete` and exits with code 2
  for HePaid. A successful bank-directory check is connectivity evidence only,
  not payout readiness.
- Provider-backed sandbox virtual-account creation, pending-account lookup,
  incoming-credit verification/webhook delivery and bank-transfer lifecycle
   have not yet been executed against PaySplit's actual HePaid test account.
- HePaid must confirm in writing that the organisation uses balance-held
  settlement, that incoming virtual-account credits become available for
  transfers, and the precise organisation balance/statement/reconciliation
  contract.
- Salary identification policy, provider fee/refund/reversal semantics,
  operational support and production availability require documented approval.
  Before fee-bearing credits can be enabled, confirm with HePaid whether
  `amount`/`amountPaid` are gross or net, the meaning and allowed values of
  `feePaidBy`/`feeBearer`, the exact amount credited to the organisation
  balance, and the applicable fee/refund/reversal rules. Then implement
  balanced gross-receipt, fee-expense/liability and net-funding entries, with
  an explicit product decision on whether the user or PaySplit bears the fee.
  Do not simply subtract the fee from the salary amount: that would silently
  change percentage split bases and user-facing salary receipts.
- Historical Paystack records remain audit-only; no Paystack provider route is
  enabled for new transactions.

## Safe configuration

Keep the following values false until provider, funding, legal/compliance and
operational acceptance has been completed:

```env
HEPAID_LIVE_API_AVAILABLE=false
HEPAID_BALANCE_HELD_SETTLEMENT_CONFIRMED=false
PAYOUT_LIVE_ENABLED=false
PAYOUT_FUNDING_CONFIRMED=false
```

Never place API keys, webhook secrets, BVN/NIN values or full beneficiary
account numbers in source control, logs or acceptance evidence.
