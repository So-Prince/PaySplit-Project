# Monnify Sandbox Acceptance Runbook

**Status:** Development-only. No real money movement is enabled.

## Current provider boundaries

- Monnify Sandbox is the only active payment provider.
- HePaid and Paystack are not active providers or fallbacks.
- Salary-account provisioning uses Monnify reserved accounts and requires an explicit BVN-or-NIN selection with consent.
- Incoming payment webhooks are treated as notifications, not proof of payment.
- The collection worker verifies each transaction with Monnify before passing it to the existing salary-receipt ledger service.
- Automatic salary credit is held for review when `amountPaid` and `settlementAmount` differ. Fee accounting has not been approved.
- Unsigned Sandbox webhooks are accepted as triggers but cannot authenticate the reserved-account association; the worker places them in review and does not credit a salary ledger.
- Payout initiation remains disabled. When `PAYOUT_PROVIDER=monnify` is selected for Sandbox testing, the payout webhook endpoint `/api/v1/webhooks/payouts/monnify` queues Monnify disbursement notifications. The payout worker performs read-only status queries and reconciles existing Monnify payout records; it cannot initiate a transfer. An authoritative, distinct reversal reference is required before reversal accounting; otherwise the payout is held for operator review.

## Important Sandbox limitation

Monnify's reserved-account documentation states that real transactions are not supported in Sandbox. The Sandbox can exercise account provisioning and mocked/simulated API responses, but it cannot establish production settlement behaviour or prove that a live reserved-account collection will settle to the intended disbursement wallet.

## Local configuration

Use a private local `.env` file. Do not commit it or paste its values into tickets, source files or chat.

For a local Monnify Sandbox provisioning session:

```dotenv
APP_ENV=development
MONNIFY_ENV=sandbox
MONNIFY_BASE_URL=https://sandbox.monnify.com
SALARY_ACCOUNT_PROVIDER=monnify
PAYMENT_WEBHOOK_PROVIDER=monnify
PAYOUT_PROVIDER=disabled
PAYOUT_LIVE_ENABLED=false
PAYOUT_FUNDING_CONFIRMED=false
```

Set the Monnify Sandbox API key, secret key and contract code locally. Keep BVN/NIN out of logs, shell history, screenshots and support messages. The application requires exactly one selected identity type for a provisioning request.

## Worker commands

Run each bounded worker from the repository root with the virtual environment activated:

```bash
python -m app.workers.monnify_salary_reconciliation --limit 20
python -m app.workers.monnify_collections --once --batch-size 20
# Only when PAYOUT_PROVIDER=monnify and Monnify Sandbox keys are configured:
python -m app.workers.payouts --once --batch-size 20
```

The salary-account worker performs read-only lookup by the existing Monnify account reference. It must never create a second reserved account to resolve an uncertain first request.

The collection worker claims only `monnify.successful_transaction` outbox events. It verifies the transaction reference and payment reference with Monnify, requires a final `PAID` status, checks currency and amounts, and then delegates eligibility, idempotency, ledger posting and split execution to the existing incoming-payment service.

## Collection acceptance rules

An event may be automatically credited only when all of the following are true:

1. The webhook HMAC is valid.
2. The webhook identifies a `RESERVED_ACCOUNT` product and includes its account reference.
3. Monnify's authenticated transaction query returns the same transaction and payment references.
4. Monnify reports `PAID`.
5. The transaction currency is NGN.
6. Both `amountPaid` and `settlementAmount` are valid NGN amounts and are exactly equal.
7. The account reference maps to an active PaySplit Monnify salary account.
8. The account owner passes the existing financial eligibility checks.

Any mismatch is held for review or rejected without posting a salary credit. A `REVERSED` collection is not automatically reversed in the ledger by this worker; it is escalated for operator review until a dedicated, audited reversal workflow is accepted.

Monnify Sandbox webhook notifications do not contain `monnify-signature`. Consequently, actual unsigned Sandbox notifications cannot automatically establish the account-to-payment association and are not eligible for automatic salary credit. The HMAC path is covered with controlled test fixtures.

## Disbursement acceptance gates

Monnify disbursement is not enabled by default. Before production webhooks or any future transfer dispatch are considered, enforce Monnify's documented webhook source-IP allowlist at the trusted network edge, obtain Monnify disbursement approval, configure a static source account, satisfy disbursement IP allowlisting requirements, and decide how merchant-email OTP authorization will be handled. Do not trust arbitrary forwarded-IP headers; only use forwarding metadata from a configured trusted proxy. The current code keeps dispatch disabled regardless of provider status responses.

Configure `PAYOUT_PROVIDER=monnify` only if you need read-only reconciliation of Sandbox payout records; the API's dispatch gate remains hard-disabled. No one should enable `PAYOUT_LIVE_ENABLED`, `PAYOUT_FUNDING_CONFIRMED`, or use live Monnify credentials as part of this Sandbox acceptance stage.

## Validation

Run the complete suite, not a provider-specific subset:

```bash
python -m compileall -q app migrations
pytest -q
```

The CI pipeline also validates PostgreSQL migrations and concurrency behaviour, runs the full test suite, and performs dependency security checks.

## Provider references

- [Monnify API reference](https://developers.monnify.com/api)
- [Reserved accounts](https://developers.monnify.com/docs/collections/recurring-payments/reserved-accounts)
- [Webhook events and signature validation](https://developers.monnify.com/docs/webhooks)
- [Server-side transaction verification](https://developers.monnify.com/docs/collections/manage-payments/verify-transactions)
- [Single transfers, OTP and wallet balance](https://developers.monnify.com/docs/disbursements/single-transfers)
