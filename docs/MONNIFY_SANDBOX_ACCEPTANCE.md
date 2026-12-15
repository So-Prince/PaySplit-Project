
# Monnify Sandbox Acceptance Runbook

**Status:** Development-only. No live-money movement is enabled. Monnify Sandbox only.

This runbook governs the current Monnify integration and supersedes older HePaid/Paystack instructions for new PaySplit operations.

## 1. Current provider boundaries

- Monnify Sandbox is the selected payment provider.
- HePaid and Paystack are not active providers or fallbacks for new operations.
- Salary-account provisioning uses Monnify reserved accounts and requires explicit BVN-or-NIN selection and consent.
- Incoming payment webhooks are notifications/triggers, not proof of payment.
- The collection worker verifies each transaction server-to-server with Monnify before delegating an eligible payment to the incoming-payment ledger service.
- Automatic salary credit is held for review when amountPaid and settlementAmount differ. Fee accounting has not been approved.
- Sandbox webhook events may lack the production signature header. In Sandbox, authenticated transaction verification and exact reserved-account product/account-reference matching are required. Production must enforce configured webhook signature and source-network controls.
- Single-transfer initiation is implemented behind PAYOUT_SANDBOX_DISPATCH_ENABLED=false by default. When explicitly enabled in a non-production/non-demo environment, the worker checks the merchant disbursement wallet balance, persists a payout attempt before submission, and uses the verified beneficiary and configured merchant source account.
- PAYOUT_LIVE_ENABLED and PAYOUT_FUNDING_CONFIRMED must remain false. Live API hosts and credentials must never be used in this acceptance stage.
- Unknown POST outcomes are marked unresolved and reconciled by the original merchant reference. Never blindly retry an uncertain payout.
- Reversal accounting requires authoritative provider evidence and a distinct reversal reference; otherwise hold for operator review.

## 2. Sandbox limitations

Monnify Sandbox does not establish production settlement behaviour or prove that live salary collections will settle into the intended disbursement wallet. Sandbox test outcomes are not evidence that real customer funds were received or beneficiaries paid.

## 3. Local configuration

Use a private .env. Never commit credentials or place them in support tickets, screenshots or chat.

For local Sandbox provisioning/collection, configure the relevant settings and Sandbox credentials:

~~~dotenv
APP_ENV=development
MONNIFY_ENV=sandbox
MONNIFY_BASE_URL=https://sandbox.monnify.com
SALARY_ACCOUNT_PROVIDER=monnify
PAYMENT_WEBHOOK_PROVIDER=monnify
PAYOUT_PROVIDER=disabled
PAYOUT_LIVE_ENABLED=false
PAYOUT_FUNDING_CONFIRMED=false
~~~

For an isolated staging payout acceptance exercise only, configure PAYOUT_PROVIDER=monnify, PAYOUT_SANDBOX_DISPATCH_ENABLED=true, the merchant disbursement account number and Sandbox credentials. The environment must be non-production/non-demo, use the exact Sandbox host, and keep both live-money gates false. The dispatch flag is off by default and rejected in production and demo.

Never mix Sandbox and live credentials, hosts, webhook secrets or account references.

## 4. Worker commands

Run bounded workers from the repository root with the virtual environment activated:

~~~bash
# Read-only salary-account reconciliation
python -m app.workers.monnify_salary_reconciliation --limit 20

# Verify queued incoming collection events
python -m app.workers.monnify_collections --once --batch-size 20

# Payout dispatch: only for an explicitly approved Sandbox acceptance exercise
python -m app.workers.payouts --once --batch-size 20
~~~

The salary-account worker looks up the existing provider account reference. It must not create a second reserved account to resolve an uncertain first request.

The collection worker claims eligible Monnify collection events, verifies transaction/payment references and provider status, checks account/product reference, NGN currency and amount conditions, then delegates idempotency, eligibility, ledger posting and split execution to the incoming-payment service.

## 5. Collection acceptance rules

An incoming payment may be credited only when provider evidence and PaySplit eligibility checks all pass:

1. The webhook signature is valid where production signature validation is required.
2. The event identifies the expected reserved-account product and account reference.
3. Monnify's authenticated transaction query returns matching transaction and payment references.
4. Monnify reports final PAID status.
5. Currency is NGN.
6. amountPaid and settlementAmount are valid and exactly equal.
7. The account reference maps to an active PaySplit Monnify salary account.
8. The account owner passes financial eligibility checks.

Any mismatch is held for review or rejected without posting salary credit. A REVERSED collection is not automatically reversed by the collection worker; escalate for operator review under an audited reversal procedure.

## 6. Payout dispatch and merchant OTP

Payout dispatch is not enabled by default. Before production disbursement is considered, obtain provider approval, configure and verify the source account, satisfy provider network requirements, decide the merchant-email OTP operating model, and complete legal, financial and operational acceptance.

For Sandbox testing, the worker can submit an eligible payout after the explicit Sandbox dispatch gates are satisfied. The worker checks merchant wallet balance and persists the attempt before the provider request. The payout retains its original immutable merchant transfer reference.

Monnify merchant MFA OTP is sent to the merchant account's registered email. Only administrators with the permitted operations, finance or super-admin role may submit it through:

POST /api/v1/admin/payouts/{payout_transfer_id}/authorize-monnify-otp

The endpoint is rate-limited. The OTP is not stored as a reusable credential. After authorization, PaySplit queries the provider again and updates the existing payout record.

If Monnify reports a supported OTP state or OTP delivery failure, an authorized administrator may request a resend through:

POST /api/v1/admin/payouts/{payout_transfer_id}/resend-monnify-otp

This operation verifies provider status before requesting a resend and checks status again afterward. It operates on the existing transfer reference; it does not initiate a second payout. If provider status is not verifiable or is not in a supported OTP state, stop. Do not infer failure or create another transfer.

Read-only status reconciliation is available through:

POST /api/v1/admin/payouts/{payout_transfer_id}/reconcile-monnify

Provider webhook notifications are queued for server-side verification. A webhook alone is not authoritative payout settlement evidence.

## 7. Financial-state handling

- **Reserved:** funds are held for an existing payout instruction.
- **Pending / OTP:** provider processing or merchant authorization is incomplete.
- **Paid:** record success only after authoritative provider verification.
- **Failed:** release/adjust reservations only through the audited failure transition supported by the application.
- **Unknown:** retain the reservation and reconcile by original provider reference.
- **Reversed:** require authoritative reversal evidence and a distinct reversal reference before reversal accounting.

A network timeout, expired OTP, 401/5xx provider response or failed status lookup does not prove the transfer failed. Do not manually release the reservation or create a replacement transfer.

## 8. Validation

~~~bash
python -m compileall -q app migrations
pytest -q
~~~

PostgreSQL concurrency tests require a separate disposable database. CI validates tested code paths but does not replace provider acceptance or live settlement evidence.

## 9. Release and production gates

Keep these false:

~~~dotenv
PAYOUT_LIVE_ENABLED=false
PAYOUT_FUNDING_CONFIRMED=false
~~~

Production remains blocked pending provider approval and settlement evidence, source-account/network controls, production webhook security, approved OTP operations, legal/regulatory review, safeguarding and fee decisions, security testing, privacy/retention decisions, incident response, monitoring, backup/restore evidence and formal release approval.

## 10. Provider references

- [Monnify API reference](https://developers.monnify.com/api)
- [Reserved accounts](https://developers.monnify.com/docs/collections/recurring-payments/reserved-accounts)
- [Webhook events and signature validation](https://developers.monnify.com/docs/webhooks)
- [Server-side transaction verification](https://developers.monnify.com/docs/collections/manage-payments/verify-transactions)
- [Single transfers, OTP and wallet balance](https://developers.monnify.com/docs/disbursements/single-transfers)
