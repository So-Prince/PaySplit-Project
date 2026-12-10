# HePaid integration implementation status

Branch: `feature/hepaid-provider-integration`

## Implemented in this branch

- A strict HePaid v1 HTTP client for the documented bank directory, account
  resolution, virtual-account creation, transaction verification, transfer
  creation and transfer lookup endpoints.
- Server-side secret-key prefix and test/live API URL compatibility checks.
- Required `Idempotency-Key` enforcement for write operations.
- Exact HePaid raw-body HMAC-SHA256 webhook signature verification, including
  the `whsec_` prefix and five-minute timestamp tolerance.
- A HePaid webhook intake endpoint at `POST /api/v1/webhooks/hepaid`. It
  checks event headers against the signed body, acknowledges irrelevant event
  types, and queues supported collection/transfer notifications without
  posting ledger entries inside the request.
- HePaid bank directory and account-resolution support in beneficiary bank
  lookup when `PAYOUT_PROVIDER=hepaid`.
- HePaid beneficiaries do not require a provider recipient object.

## Not yet complete; live money movement must remain disabled

- The supplied virtual-account documentation identifies `identity` /
  `identities` as request fields, but the exact nested identity object schema
  must be used by the salary provisioning adapter. The client accepts that
  object without inventing its structure; the existing salary provisioning
  API still has a Paystack-specific BVN request contract.
- The HePaid virtual-account credit outbox consumer now calls transaction
  verification with a fresh per-call idempotency key, validates reference,
  amount, amountPaid, currency, status and source, and then passes verified
  salary credits into PaySplit's existing incoming-payment ledger service.
  Run it with `python -m app.workers.hepaid_events --once`.
- The payout dispatch worker adaptation. HePaid accepts bank details directly
  and does not create recipient codes; the existing dispatch worker is still
  recipient-code oriented.
- Provider-fee accounting. HePaid deducts the transfer amount plus fee on
  success, refunds amount plus fee on failure, and refunds amount but retains
  the fee on reversal. This requires explicit fee journals and a reversal
  accounting update before dispatch can be enabled.
- Complete HePaid transfer-event reconciliation and operator handling for
  unknown/out-of-order outcomes.
- Removal of obsolete Paystack-specific provider routes, adapters, workers,
  configuration and tests while retaining historical Paystack ledger/event
  records.
- Automated test execution and sandbox end-to-end verification.

## Safety

- `PAYOUT_PROVIDER=disabled`, `PAYOUT_LIVE_ENABLED=false`, and
  `PAYOUT_FUNDING_CONFIRMED=false` remain the safe deployment settings.
- The HePaid production API is not deployed according to the supplied docs.
- The HePaid organization must be confirmed as balance-held settlement;
  direct-split organizations cannot use virtual accounts or transfers.
- Do not place API keys or webhook signing secrets in source control.
