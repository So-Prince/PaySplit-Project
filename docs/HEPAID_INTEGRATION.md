# HePaid integration implementation status

Implementation: `main` (HePaid provider integration)

## Implemented in this branch

- HePaid v1 client for bank listing, bank-account resolution, virtual-account
  creation, transaction verification, transfer creation and transfer lookup.
- The client enforces an exact test/live API-host and secret-key pairing; arbitrary
  HTTPS hosts cannot receive HePaid credentials.
- Incoming-credit verification binds the provider-confirmed payment to the same
  virtual-account reference from the signed webhook, requires exact integer
  amounts and NGN currency, and accepts only a valid timezone-aware paidAt value.
- Secret-key prefix and test/live base-URL checks; write requests require an
  `Idempotency-Key`.
- Raw-body HMAC-SHA256 webhook verification using the full `whsec_` secret
  and a five-minute timestamp tolerance.
- `POST /api/v1/webhooks/hepaid` verifies event headers against the signed
  body, deduplicates provider event IDs, and writes supported events to the
  transactional outbox. Unrelated documented events are acknowledged without
  financial side effects.
- Salary-account provisioning uses HePaid virtual accounts and the documented
  `identity.number` / `identity.type` fields. Explicit BVN/NIN consent is
  required; raw identity data is not persisted. An Active account is encrypted
  and activated atomically from the provider response.
- `python -m app.workers.hepaid_events --once` verifies each virtual-account
  credit with a fresh idempotency key and checks the reference, amount,
  amountPaid, NGN currency, Succeeded status and VirtualAccount source before
  calling PaySplit's existing incoming-payment ledger service.
- Beneficiary bank listing and account resolution use HePaid's bank codes and
  exact resolved account names. HePaid recipient provisioning is skipped.
- Payout dispatch sends verified beneficiary bank details directly to HePaid
  with a persisted attempt idempotency key.
- Automatic salary split execution now reserves eligible HePaid beneficiary
  allocations and creates payout-dispatch outbox records atomically with the
  split execution. The split remains pending until all beneficiary payouts are
  reconciled; completion notifications are deferred until then.
- Legacy Paystack beneficiaries are excluded from new HePaid payout
  reservations and must be re-verified with HePaid before use.
- Collection posting is fail-closed unless the HePaid organization is
  explicitly confirmed to use balance-held settlement.
- Payout webhooks are treated as notifications only. The payout worker fetches
  the latest transfer state from HePaid before changing financial state.
- The fee ledger migration adds a provider-fee expense account and payout fee
  journal reference. Successful transfers book the fee; failed transfers do
  not book an expense; reversals restore the transfer amount but retain the
  fee expense.

## Not yet complete; production must remain disabled

- HePaid's supplied API documentation does not expose an organization balance
  endpoint. Automated available-balance preflight is therefore unavailable.
- HePaid virtual-account creation may return Pending. The integration now
  reconciles by `GET /v1/virtual-accounts/{reference}` using the original
  provider reference. The bounded worker command
  `python -m app.workers.hepaid_virtual_accounts --once` activates only an Active account
  with complete bank details (account number encrypted at rest), leaves
  Pending accounts unresolved, and marks Failed/Deallocated accounts failed.
  It never repeats the create request. The provider lookup contract is covered
  by mocked HTTP tests; no live HePaid sandbox request has been run.
- Provider funding-statement ingestion and the Model A pooled-funding movement
  still require the Get balances contract plus authenticated HePaid statement
  evidence and reconciliation. Do not infer available funds or mark funding
  confirmed without this evidence.
- HePaid's organization must be confirmed as balance-held settlement.
  Direct-split organizations cannot use virtual accounts or transfers.
- Paystack is disabled in provider configuration and its webhook routes are no
  longer registered. Some legacy Paystack adapter/source modules and
  provider-specific tests remain in the repository and should be removed in a
  separate cleanup after the HePaid cutover is validated. Historical Paystack
  ledger and provider-event records must remain auditable.
- Existing active Paystack salary accounts are not automatically deactivated
  or overwritten. They must be formally retired with the provider before a
  user can provision a new HePaid salary account. Existing beneficiaries must
  be re-verified through HePaid before they can be used for HePaid payouts.
- GitHub Actions run #50 completed successfully before the virtual-account
  GET/reconciliation changes: application/migration compilation passed,
  Alembic upgraded PostgreSQL to head, and pytest reported 380 passed,
  9 skipped and 5 warnings. The new reconciliation changes and added tests
  have not yet completed a CI run. No live HePaid sandbox transaction has
  been executed.
- No HePaid sandbox API transaction, virtual-account creation or bank transfer
  has been executed against HePaid's servers.
- Production API availability, credentials, webhook registration, operational
  support and settlement reports remain unconfirmed.

## Safe deployment configuration

```env
SALARY_ACCOUNT_PROVIDER=hepaid
PAYOUT_PROVIDER=hepaid
HEPAID_BALANCE_HELD_SETTLEMENT_CONFIRMED=false
HEPAID_LIVE_API_AVAILABLE=false
PAYOUT_LIVE_ENABLED=false
PAYOUT_FUNDING_CONFIRMED=false
```

Keep secret keys and webhook signing secrets in the deployment secret store,
never in source control. Do not enable live payout execution until the
production API is deployed, the HePaid organization settlement model is
confirmed, and funding reconciliation has been validated.
