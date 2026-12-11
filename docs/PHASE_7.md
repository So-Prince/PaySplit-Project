# PaySplit Phase 7 — Incoming Salary Payments

## Delivered

- A provider-neutral incoming-payment event model.
- A webhook endpoint that checks the configured provider name and verifies
  an HMAC-SHA256 signature over the exact raw request body.
- Strict normalized event validation: provider event ID, payment ID, salary
  account reference, integer minor-unit amount, currency, settlement state,
  category, and timezone-aware settlement timestamp.
- Idempotency at both provider-event and provider-payment levels.
- Salary recognition only when the signed provider event says the payment is
  settled and classifies it as salary.
- Active salary-account matching, currency matching, and a fresh KYC/liveness
  eligibility check before posting.
- Atomic double-entry receipt posting: debit provider clearing, credit the
  user's salary ledger account.
- An internal reconciliation service for previously verified events marked
  `needs_review` or `received`.
- Tests for settlement gating, duplicates, payment-reference collisions,
  KYC eligibility, mismatched account/currency, HMAC validation, and
  reconciliation.

## Webhook contract

`POST /api/v1/webhooks/payments/{provider_name}`

Required header:

`X-PaySplit-Signature: sha256=<lowercase HMAC-SHA256 hex digest>`

The HMAC is computed over the exact raw JSON request body using
`PAYMENT_WEBHOOK_SECRET`.

Example normalized event:

```json
{
  "event_reference": "evt_2026_000001",
  "event_type": "payment.settled",
  "payment_reference": "payment_000001",
  "account_reference": "provider-issued-salary-account-reference",
  "amount_minor": 25000000,
  "currency_code": "NGN",
  "settlement_status": "settled",
  "payment_category": "salary",
  "settled_at": "2026-12-09T10:30:00Z"
}
```

`amount_minor` is an integer in the currency's minor unit. For NGN,
25,000,000 kobo represents NGN 250,000.00.

## Local setup

1. Add these values to the local `.env` file. Generate a secret of at least
   32 characters; do not commit `.env`.

```env
PAYMENT_WEBHOOK_PROVIDER=simulation
PAYMENT_WEBHOOK_SECRET=<long-random-secret>
```

2. Apply the new database migration:

```bash
alembic upgrade head
```

3. Run the tests:

```bash
pytest -q
```

The migration head introduced by Phase 7 is `4c8f2a91d6b3`.

## Processing rules

- Invalid or missing signatures are rejected before event processing.
- Duplicate provider event IDs with identical bodies are idempotent.
- Reusing an event ID with different content returns HTTP 409.
- Different event IDs for the same provider payment reference cannot post
  a second salary receipt.
- Pending/failed, non-salary, unknown-category, mismatched, and ineligible
  payments never credit the salary ledger.
- Events that cannot safely be recognized are retained as `needs_review`.
- `reconcile_incoming_payment_event(db, event_id)` is an internal service
  operation. It must only be called by a trusted operations process after
  the underlying issue has been resolved. No public reconciliation endpoint
  is exposed in this phase.
- Expected salary date is not read by the payment processor and cannot
  trigger a salary receipt.
- This phase does not execute split rules or external transfers.

## Production boundary

The HMAC webhook is a generic development integration contract. No actual
banking/payment provider has been selected or integrated. Before production,
replace/extend the verifier and event normalizer with the selected provider's
official signature scheme, event semantics, account-reference validation,
settlement finality checks, payment-status lookup/reconciliation API, and
operational controls. Do not enable this generic simulation adapter for
production money movement.
