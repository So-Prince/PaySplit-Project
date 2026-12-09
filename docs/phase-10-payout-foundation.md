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

Changing a beneficiary's bank name, bank code or account number invalidates its previous verification and clears the stored provider recipient reference.

## Paystack webhook

Configure the Paystack webhook URL as POST /api/v1/webhooks/paystack.

The endpoint verifies the raw request body using the timestamped Paystack-Signature header. It temporarily supports the legacy X-Paystack-Signature header only when the new header is absent. Timestamped signatures are checked against a 300-second tolerance and compared in constant time.

Only transfer outcome events (transfer.success, transfer.failed, transfer.reversed) are queued. The endpoint stores a payload digest and a minimal, non-sensitive event projection; it does not persist the full provider payload.

## Important limitations — not yet live payout capability

The current branch does not yet dispatch outbox events, create Paystack transfer recipients automatically, initiate transfers, reconcile uncertain outcomes, post payout reservation/settlement/refund journals, or expose completed beneficiary transfer history. Those are subsequent implementation steps and must be tested before any live transfer is enabled.

A Paystack transfer draws from the Paystack integration's available balance. It does not directly debit an individual user's salary virtual account. The business must establish and reconcile the movement of collected salary funds into the Paystack payout balance before external payouts can be activated.
