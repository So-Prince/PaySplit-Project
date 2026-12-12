> **Superseded historical document (December 2026):** This runbook records the former HePaid/Paystack integration acceptance work. Those provider integrations have been removed from active PaySplit code. Do not use the provider-specific commands, credentials, endpoints or acceptance criteria below for current deployments. Monnify is the selected provider; current DVA provisioning is Sandbox-only, incoming webhook events are queued for server-side verification, and payout dispatch remains disabled pending acceptance.

# PaySplit v1.2 — Phase 3 and Phase 6 Provider Acceptance Runbook

**Scope:** Backend acceptance for salary collection and beneficiary payouts. This runbook follows the approved PaySplit v1.2 PRD and does not authorize live money movement.

**Payment provider:** HePaid only. Paystack is not an active gateway. Historical Paystack records remain historical records and must not be dispatched.

## 1. Current implementation boundary

The repository contains the following backend foundations:

- HePaid virtual-account provisioning with a stable provider reference and idempotency key.
- Pending virtual-account lookup/reconciliation using the original provider reference; the worker does not repeat account creation.
- Signed HePaid webhook intake using the exact raw body and timestamped HMAC-SHA256 signature.
- Deduplicated collection-event outbox and a worker that verifies each payment against HePaid before processing.
- Salary receipt posting through the double-entry ledger and the existing split-execution service.
- HePaid bank directory and account-resolution adapter.
- Beneficiary payout reservation, durable outbox dispatch, persisted attempts, provider verification, event reconciliation, and ledger accounting for success, failure and reversal.
- Independent dispatch gates. HePaid dispatch requires the HePaid provider credentials, webhook secret, `PAYOUT_LIVE_ENABLED=true`, `PAYOUT_FUNDING_CONFIRMED=true`, and `HEPAID_BALANCE_HELD_SETTLEMENT_CONFIRMED=true`.

These are implementation foundations, not provider acceptance evidence. Unit tests and mocked HTTP tests do not prove that HePaid has enabled the relevant products on PaySplit's actual account.

## 2. Phase 3 — Salary collection acceptance

### 2.1 Provider and environment prerequisites

Before a provider-backed test:

1. Use HePaid's documented test API host and a test secret key. Do not mix test keys with the production host.
2. Obtain a rotated test webhook signing secret if the current secret may have been exposed.
3. Confirm in writing that PaySplit's HePaid organisation is configured for **balance-held settlement**. Direct-split settlement is incompatible with the current PaySplit collection-to-ledger-to-payout design.
4. Obtain HePaid's documented transaction-finality, available-balance, virtual-account credit, refund/return, fee and reconciliation semantics.
5. Register the HTTPS webhook endpoint `POST /api/v1/webhooks/hepaid` in the matching HePaid environment.
6. Keep production API, payout and funding gates disabled.

### 2.2 Virtual-account provisioning tests

| ID | Scenario | Expected result |
|---|---|---|
| SC-01 | Eligible, KYC-approved user requests an NGN salary account | One HePaid create request; persisted request and provider reference |
| SC-02 | Same user repeats the same idempotency key | Existing request returned; no second provider create |
| SC-03 | Provider returns Active with valid NGN account details | Account number encrypted at rest; only masked number returned |
| SC-04 | Provider returns Pending | Request remains pending; no account details presented as active |
| SC-05 | Provider returns Failed/Deallocated | Terminal failed state with safe failure code |
| SC-06 | Provider times out after create request | Outcome marked uncertain; no second create; reconcile by original reference |
| SC-07 | Provider response has wrong currency/reference or malformed bank details | Do not activate; preserve for review |
| SC-08 | User is ineligible or has not completed required KYC/liveness | Provisioning denied before provider call |
| SC-09 | Direct-split settlement or balance-held confirmation absent | Provisioning worker/provider factory fails closed |

### 2.3 Incoming-credit tests

The webhook is a notification, not proof of settlement. The collection worker must fetch and verify the transaction with HePaid before invoking the incoming-payment service.

| ID | Scenario | Expected result |
|---|---|---|
| SC-10 | Valid signed virtual-account credit; verification confirms matching reference, amount, currency, source and Succeeded status | Exactly one incoming-payment record and one balanced salary receipt journal |
| SC-11 | Duplicate webhook event ID | Acknowledge idempotently; no second outbox item or ledger posting |
| SC-12 | Same payment reference under a different event ID | Detect existing journal; no duplicate salary receipt or split |
| SC-13 | Invalid signature, stale timestamp or malformed signature | Reject webhook; no event or financial mutation |
| SC-14 | Provider verification returns Pending | Retry/reconcile; no salary credit |
| SC-15 | Provider verification is unavailable or outcome is unknown | Retain unresolved state; do not credit or split |
| SC-16 | Verified reference, amount or currency differs from signed event | Needs review; no salary credit |
| SC-17 | Verified source is not VirtualAccount | No salary credit |
| SC-18 | Account reference is unknown, inactive or belongs to a different currency | Needs review; no salary credit |
| SC-19 | Owner is no longer eligible | Needs review; no salary credit |
| SC-20 | Replayed or out-of-order notifications | One journal at most; no repeated split execution |

### 2.4 Salary identification policy — product decision required

HePaid's verified `source=VirtualAccount` confirms the collection rail, but it does not necessarily prove that the payer is the customer's employer or that the funds are payroll. The dedicated PaySplit account is intended for salary, but this is not the same as a provider-confirmed payroll classification.

Before enabling automatic split execution on incoming credits, Product, Compliance and the regulated partner must approve one of these policies in writing:

- **Policy A — dedicated-account policy:** every successfully verified credit to a user's dedicated PaySplit salary account is contractually treated as salary, subject to approved customer terms, monitoring and exception handling; or
- **Policy B — additional classification:** credits remain unclassified/held for review until an agreed payer, employer, payroll-reference or operational classification control is satisfied.

Do not silently infer employer identity from the provider source. Do not create a fake payroll classification. If the policy is not approved, keep automatic salary posting/splitting blocked for ambiguous credits.

### 2.5 Expected salary date

The expected salary day is informational only. It must accept 1–31, clamp days 29–31 to the final calendar day of a month, account for leap years, and never create a receipt, initiate a provider request or trigger a split. Test this independently from actual collection events.

## 3. Phase 6 — Beneficiary payout acceptance

### 3.1 Beneficiary controls

- Obtain the current bank directory from HePaid.
- Resolve account number and bank code through HePaid before saving or activating a beneficiary.
- Persist the exact resolved account name; do not let a client-supplied name override it.
- Encrypt account number at rest and expose only masked details.
- Revalidate a beneficiary if its bank/account details change.
- A reserved payout must use an immutable snapshot of the verified beneficiary details.
- Historical Paystack beneficiaries must not be assumed valid for HePaid. Re-verify them through HePaid before they can be used for a new payout.

### 3.2 Transfer lifecycle matrix

| ID | Scenario | Expected result |
|---|---|---|
| BP-01 | Valid HePaid bank/account resolution | Return provider-resolved account name and verified bank/account details |
| BP-02 | Account resolution mismatch or provider error | Do not activate beneficiary |
| BP-03 | Beneficiary changes after payout reservation | Dispatch rejects snapshot mismatch; no provider transfer |
| BP-04 | Payout is reserved while gates are disabled | Durable reservation/outbox may exist; no provider POST |
| BP-05 | All dispatch gates enabled in an approved isolated test environment | One persisted STARTED attempt precedes provider POST |
| BP-06 | Provider accepts transfer as Pending/Processing | Keep payout pending; do not book success |
| BP-07 | Provider verification confirms Succeeded | Validate reference, amount, currency and provider identifier; post payout and fee journals once |
| BP-08 | Provider verification confirms Failed | Release reserved amount and apply documented fee-return semantics once |
| BP-09 | Provider verification confirms Reversed | Restore transfer amount; retain the fee as expense per HePaid's documented contract |
| BP-10 | Duplicate/out-of-order webhook | Verify current provider state; no duplicate ledger journal |
| BP-11 | Timeout or worker crash after transfer POST | Mark attempt UNKNOWN; reconcile original reference; never blindly initiate another transfer |
| BP-12 | Amount, currency or reference mismatch | Quarantine for manual review; no ledger transition |
| BP-13 | Provider returns unsupported/unknown status | Preserve pending/review state; never infer success or failure |
| BP-14 | Provider funding/settlement gate absent | Dispatch worker claims zero payout events |

### 3.3 Required provider evidence

Obtain written confirmation from HePaid for:

- Balance-held settlement and how funds become available for beneficiary transfers.
- Whether virtual-account credits and transfers share the same available balance.
- Transfer amount limits, fees, cut-off times, settlement windows and supported banks.
- Exact status meanings and finality of Pending, Processing, Succeeded, Failed and Reversed.
- Failed-transfer refund treatment and reversal fee treatment.
- Transfer lookup consistency, reference uniqueness and idempotency retention.
- Authenticated transaction/funding/settlement statements and their delivery cadence.
- Support escalation path and incident SLA.

A successful mocked test or HTTP 200 response is not proof of provider settlement.

## 4. Operational acceptance evidence

For every provider-backed run, retain a redacted evidence record containing:

- Test environment and date/time.
- Test case ID.
- Internal PaySplit correlation ID.
- Provider reference and event ID (non-secret identifiers only).
- Expected and observed status, amount and currency.
- Ledger journal reference and whether the journal balances.
- Duplicate/replay result.
- Reviewer and outcome.

Never store or share API keys, webhook secrets, full BVN/NIN, full beneficiary account numbers, hosted KYC URLs or unredacted provider payloads in the evidence pack.

## 5. Release boundary

The following must remain false until written provider, funding, legal/compliance and operational approvals have been recorded:

```dotenv
HEPAID_LIVE_API_AVAILABLE=false
HEPAID_BALANCE_HELD_SETTLEMENT_CONFIRMED=false
PAYOUT_LIVE_ENABLED=false
PAYOUT_FUNDING_CONFIRMED=false
```

The test credentials and test API may be used only in the isolated provider test environment. Do not flip a safety flag to make a test pass. A failed prerequisite is a blocked acceptance criterion, not an instruction to bypass the control.
