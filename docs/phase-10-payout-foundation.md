# Phase 10 — Beneficiary Payout Foundation

## Current implementation scope

This branch introduces the persistence and provider-integration foundation for beneficiary payouts:

- Durable payout transfer records and immutable provider-attempt records.
- Provider webhook event deduplication.
- Transactional outbox records for asynchronous processing.
- Beneficiary bank-code, provider-recipient and verification metadata.
- A provider-neutral payout interface with a Paystack adapter.
- Nigerian bank listing and account-name resolution.
- Account-name confirmation before a bank-coded beneficiary can be saved as verified.
- Paystack webhook signature verification and safe event enqueueing.
- Regression protection against reprocessing previously attempted split rules during manual Run Now.

## Configuration

Keep live payouts disabled until the payout funding and settlement path has been designed, tested and reconciled.

```dotenv
PAYOUT_PROVIDER=disabled
PAYOUT_LIVE_ENABLED=false
PAYOUT_FUNDING_CONFIRMED=false
PAYSTACK_SECRET_KEY=
PAYSTACK_WEBHOOK_SECRET=
PAYSTACK_BASE_URL=https://api.paystack.co
```

Never commit credentials or share them in chat. Configure secrets only in the deployment environment. The application rejects PAYOUT_LIVE_ENABLED=true unless the Paystack provider, API key, webhook signing secret and explicit funding confirmation are present.

PAYOUT_FUNDING_CONFIRMED is not a technical substitute for a funds-flow design. It must remain false until the collection provider, Paystack merchant balance funding, settlement timing, fees, reconciliation and operational ownership are confirmed.

## Beneficiary account verification API

All endpoints require an authenticated and eligible user.

- GET /api/v1/beneficiaries/banks
- POST /api/v1/beneficiaries/resolve-account with JSON body containing account_number and bank_code. The response contains the provider-resolved account name, bank code and masked account number.
- POST /api/v1/beneficiaries. When bank_code is supplied, account_name must contain the account name the user has reviewed and confirmed. The backend resolves the account again and rejects a mismatch before saving it as verified.
- POST /api/v1/beneficiaries/{beneficiary_id}/verify-account revalidates a saved beneficiary after bank details have changed. The user must confirm the resolved account name again.
- POST /api/v1/beneficiaries/{beneficiary_id}/provision-recipient creates a Paystack transfer recipient for a verified beneficiary and stores the returned recipient_code. This endpoint does not initiate a transfer. Repeated calls after successful provisioning return the existing beneficiary without creating another recipient.

Recipient provisioning has its own persisted state: not_created, creating, provisioned, failed, invalidated or unknown. The endpoint records "creating" before the external call. If the request times out, returns an unreadable response, or otherwise has an ambiguous outcome, the state becomes "unknown" and automatic retries are blocked. Paystack's recipient-creation endpoint does not document an idempotency key, so an unknown outcome requires provider-side reconciliation before an operator resets/retries it. Definitive provider rejections are marked failed and may be retried.

Changing a beneficiary's bank name, bank code, account number or account name invalidates its previous verification and clears the stored provider recipient reference. The old recipient may remain at Paystack and is not reused for changed details.

## Paystack webhook

Configure the Paystack webhook URL as POST /api/v1/webhooks/paystack.

The endpoint verifies the raw request body using the timestamped Paystack-Signature header. It temporarily supports the legacy X-Paystack-Signature header only when the new header is absent. Timestamped signatures are checked against a 300-second tolerance and compared in constant time.

Only transfer outcome events (transfer.success, transfer.failed, transfer.reversed) are queued. The endpoint stores a payload digest and a minimal, non-sensitive event projection; it does not persist the full provider payload.

## Important limitations — not yet live payout capability

The current branch can provision a Paystack recipient on an explicit beneficiary endpoint, but it does not yet dispatch payout outbox events, initiate transfers, reconcile uncertain transfer outcomes, post payout settlement/refund journals, or expose completed beneficiary transfer history. These remain subsequent implementation steps and must be tested before any live transfer is enabled.

A Paystack transfer draws from the Paystack integration's available balance. It does not directly debit an individual user's salary virtual account. The business must establish and reconcile the movement of collected salary funds into the Paystack payout balance before external payouts can be activated.


## Provider reversal audit reference

Payout records persist the provider reversal reference separately from the
original transfer reference and provider transfer code. A reversal is
idempotent only for the same provider reversal reference; a second, different
reference for an already reversed payout is rejected. The database enforces
uniqueness for non-null reversal references within a provider.

The accounting operation still requires an authoritative provider reversal
event/status before it is called. This field does not itself verify a webhook
or prove that the provider has returned funds. Provider event consumption,
outbox dispatch/recovery, and provider-to-ledger funding reconciliation remain
separate work items. Live payout dispatch remains disabled until the funding
and settlement path is confirmed.
