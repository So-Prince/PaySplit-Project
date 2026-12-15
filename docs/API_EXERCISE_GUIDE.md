
# PaySplit API — OpenAPI and Postman Exercise Guide

**Current provider:** Monnify Sandbox. Historical HePaid/Paystack instructions in old tickets or screenshots are not valid for current operations.

## Purpose and safety

This guide explains how to exercise the FastAPI backend using Swagger UI, generated OpenAPI and the committed Postman collection.

Use an isolated local database, disposable test accounts and synthetic information only. PaySplit is not approved for production financial use. Keep live payout/funding gates false. Do not use real BVN/NIN, bank details, production credentials or customer data.

For the complete product journey and payment-flow diagrams, read [PAYSPLIT_USER_AND_OPERATIONS_GUIDE.md](PAYSPLIT_USER_AND_OPERATIONS_GUIDE.md).

## 1. Start the API

Follow setup in the repository README. From the repository root:

~~~bash
source .venv/bin/activate
alembic upgrade head
uvicorn app.main:app --reload
~~~

Base URL: http://127.0.0.1:8000

Check:

~~~bash
curl --fail http://127.0.0.1:8000/api/v1/health
curl --fail http://127.0.0.1:8000/openapi.json
~~~

Open:
- Swagger UI: http://127.0.0.1:8000/docs
- ReDoc: http://127.0.0.1:8000/redoc
- OpenAPI JSON: http://127.0.0.1:8000/openapi.json

The running OpenAPI document is the authoritative reference for the route set and schemas in that deployment.

## 2. Export OpenAPI

~~~bash
python scripts/export_openapi.py
~~~

Default output: docs/openapi.json.

~~~bash
python scripts/export_openapi.py --output /tmp/paysplit-openapi.json
~~~

The exporter derives the schema from the FastAPI application. It does not make provider requests or perform financial operations.

## 3. Navigate Swagger UI

1. Open /docs.
2. Expand the relevant route group.
3. Inspect endpoint description, authentication, parameters, request body and response schema.
4. Select **Try it out** only after confirming that the operation is appropriate for the local/test environment.
5. For protected routes, use **Authorize** and provide the access token as a Bearer token.
6. Execute the request and inspect the status code and response body.
7. Save returned resource IDs for later requests belonging to the same test user.
8. Avoid admin, webhook, provider-write and payout endpoints unless following the relevant runbook.

Swagger is generated from the code currently running. Do not assume an endpoint is available based on an old export or screenshot.

## 4. Import Postman collection

1. Open Postman and select **Import**.
2. Select postman/PaySplit-Backend.postman_collection.json.
3. Open **PaySplit Backend API**.
4. Set baseUrl to http://127.0.0.1:8000.
5. Change the test email for each new registration and use a unique local test password.
6. Review collection variables before sending requests.

The collection includes variables for base URL, test credentials, verification token, access/refresh tokens and IDs for created wallets, beneficiaries, split rules and eligible salary receipts. These variables are convenience state, not a source of financial truth.

## 5. Recommended request order

### A. Authentication
1. Register a disposable test account.
2. Retrieve the one-time email verification token from configured email delivery/outbox.
3. Verify the email.
4. Log in and capture access and refresh tokens.
5. Retrieve the current user.
6. Refresh the session when required; use the newly rotated refresh token.
7. Log out to revoke the active refresh session.

Do not replay a refresh token after successful rotation. Never expose one-time tokens in logs/screenshots.

### B. Profile and onboarding
Retrieve/update the authenticated user's profile and inspect profile completion/onboarding status. Use synthetic profile data. A financial endpoint may correctly return 403 until eligibility requirements are met.

### C. Identity verification
Use the configured Dojah Sandbox widget and opaque reference. The signed provider webhook is authoritative for KYC; a browser redirect is not. Follow PHASE_2_DOJAH_KYC_SETUP.md. Do not submit real identity information.

### D. Wallets
1. List wallets.
2. Create a supported wallet category.
3. Save its returned ID.
4. Retrieve the wallet and its transactions.
5. Use the wallet ID as a split-rule destination where supported.

Balances are ledger-derived. Do not edit them directly.

### E. Beneficiaries
1. Retrieve supported banks.
2. Resolve a provider-issued Sandbox account number.
3. Review the resolved account name.
4. Create the beneficiary.
5. Retrieve it and confirm its state.
6. Save the beneficiary ID for a split-rule destination.

Never use real bank details in a test.

### F. Split rules
1. Create or select a valid destination.
2. Create a percentage or fixed-amount rule.
3. Save the returned rule ID.
4. Activate only when eligibility requirements are met.
5. Preview against an existing eligible salary receipt.
6. Execute only after reviewing the preview and supplying an Idempotency-Key.

A percentage value of 10 represents 10 percent. A fixed rule represents a currency amount. Follow the current endpoint schema for numeric formatting.

The salary receipt ID must refer to an existing eligible receipt in the isolated test environment. Do not fabricate ledger transactions or salary receipts to force execution.

### G. Salary account and incoming payments
Salary-account provisioning depends on provider configuration and identity consent. Follow MONNIFY_SANDBOX_ACCEPTANCE.md. A webhook is only a notification; the collection worker must verify the transaction with Monnify before the incoming-payment service can post an eligible credit. Do not invoke provider write endpoints as routine API exercises.

### H. Transactions and notifications
Use read-oriented endpoints to inspect the authenticated user's transactions, financial summary, receipts and notifications. A fresh test account may correctly return empty lists.

## 6. Authentication, idempotency and errors

- Protected endpoints use Bearer access tokens.
- Refresh tokens rotate; do not reuse an old token after successful refresh.
- Split execution requires an Idempotency-Key. Reuse the same key only to retry the same logical request after an uncertain client/network outcome.
- Provider write APIs have additional provider-specific idempotency, authorization and reconciliation requirements.
- Never retry an uncertain payout by creating a new payout or transfer reference.

| HTTP status | Typical interpretation |
|---|---|
| 200 | Request succeeded |
| 201 | Resource created |
| 202 | Accepted for asynchronous processing |
| 400 | Invalid request or business state |
| 401 | Missing, invalid or expired authentication |
| 403 | Authorization, role or eligibility requirement not met |
| 404 | Resource absent or not visible to this user |
| 409 | Conflict, duplicate or invalid lifecycle transition |
| 422 | Request schema/business validation failed |
| 502 / 503 | Provider unavailable, unconfigured or upstream failure |

Use the actual response body and current Swagger schema for endpoint-specific details. A fail-closed 403/409/503 may be an intentional safety control.

## 7. Workers

Workers are not ordinary API requests. Run them from the repository root with the virtual environment active and only after reviewing their configuration:

~~~bash
python -m app.workers.emails --once
python -m app.workers.monnify_salary_reconciliation --limit 20
python -m app.workers.monnify_collections --once --batch-size 20
~~~

Payout worker execution is a separate Sandbox acceptance activity. Review the Monnify runbook before enabling or running it.

## 8. Financial safety boundaries

- Monnify Sandbox is the current provider environment; do not use historical HePaid/Paystack instructions.
- Keep PAYOUT_LIVE_ENABLED=false and PAYOUT_FUNDING_CONFIRMED=false.
- Sandbox payout dispatch is opt-in and should remain off during ordinary local API exploration.
- Incoming notifications are not proof of payment; require authenticated server-side verification.
- A split allocation or payout reservation is not a completed bank transfer.
- A provider timeout or unknown status is not proof of failure. Reconcile the original reference.
- Never edit the ledger, balances or payout state manually.
- A successful API response, automated test or Sandbox transaction does not prove live settlement or production readiness.
