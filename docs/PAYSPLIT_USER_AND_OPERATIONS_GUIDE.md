
# PaySplit User and Operations Guide

**Status:** Development / technical demonstration. PaySplit is not approved for production financial use. Provider workflows in this guide are Sandbox-only. Never use real customer identity or financial data in development or demonstrations.

This guide explains how to start PaySplit, navigate its API, follow the user journey, understand money movement, and operate the current payment workflows safely. It describes the backend implementation, not a guarantee of third-party settlement.

## 1. Understand PaySplit

PaySplit lets a user define how eligible incoming salary receipts should be allocated. Rules can combine:
- Percentage allocations, such as 10% to savings.
- Fixed allocations, such as ₦50,000 to a beneficiary.
- Wallet/savings destinations.
- Beneficiary destinations for a later payout.

### Money movement

~~~text
USER
 | register / verify email / sign in / complete onboarding
 v
PAYSplit ACCOUNT
 | configure salary account and identity consent
 v
MONNIFY RESERVED ACCOUNT (SANDBOX)
 | incoming payment notification
 v
WEBHOOK / OUTBOX EVENT
 | authenticated server-to-server verification
 | reference + account + PAID status + NGN amount checks
 v
ELIGIBLE INCOMING PAYMENT
 | idempotent ledger posting
 v
DOUBLE-ENTRY LEDGER
 | evaluate active split rules
 v
SPLIT EXECUTION
 |                         |
 v                         v
SAVINGS / WALLET       BENEFICIARY ALLOCATION
 |                         | eligibility and beneficiary checks
 |                         v
 |                    PAYOUT RESERVATION
 |                         | persisted payout attempt
 |                         v
 |                    MONNIFY SANDBOX TRANSFER
 |                         | merchant OTP authorization
 |                         | provider status verification
 +-------------------------+
             |
             v
       RECONCILIATION
       PAID / FAILED / PENDING /
       UNKNOWN / REVERSED (review)
~~~

A webhook is a notification, not proof of payment. A split allocation is not a bank transfer. A payout request or OTP email is not proof that a beneficiary received funds.

## 2. Current backend capabilities

| Area | Current capability | Boundary |
|---|---|---|
| Authentication | Registration, email verification, login, refresh rotation, logout | Email delivery requires configured provider/outbox worker |
| Profile/onboarding | Profile and onboarding status | Financial actions require eligibility |
| Identity verification | Dojah EasyOnboard and signed webhook processing | Sandbox and synthetic identities only |
| Salary account | Monnify reserved-account provisioning and reconciliation | Sandbox only |
| Incoming payments | Notification intake, server-side verification and eligible ledger-posting path | No live settlement evidence |
| Ledger | Double-entry financial records and ledger-derived balances | Never edit historical entries manually |
| Split engine | Fixed/percentage rules, preview and execution | Allocation is not a bank transfer |
| Beneficiaries | Bank directory, account resolution and beneficiary lifecycle | Provider-issued Sandbox data only |
| Payouts | Reservations, persisted attempts, Sandbox dispatch, OTP and reconciliation controls | Sandbox opt-in; live gates remain false |
| Operations | Admin inspection, status checks, reconciliation and recovery controls | Authorized administrators only |
| User records | Notifications, receipts, PDF statements and CSV exports | Depends on user data and service configuration |

Code and tests do not prove provider approval, settlement, production readiness or regulatory compliance.

## 3. Deployed API and external service links

Use these links when working with the shared staging deployment:

| Service | URL | Purpose |
|---|---|---|
| PaySplit staging API | https://paysplit-dojah-staging-api-r9ql.onrender.com | Deployed backend |
| Swagger UI | https://paysplit-dojah-staging-api-r9ql.onrender.com/docs | Interactive API documentation and endpoint testing |
| Render service dashboard | https://dashboard.render.com/web/srv-dcdskqvf3r2c73eeipe0 | Service settings, deploy history, logs and environment variables |
| Monnify Sandbox API | https://sandbox.monnify.com | Configured Sandbox payment-provider API host |
| Monnify API documentation | https://developers.monnify.com/api | Official payment integration documentation |
| Mailtrap | https://mailtrap.io | Email testing and SMTP inbox dashboard |

### Email delivery configuration

PaySplit uses generic SMTP environment variables. To use Mailtrap for development or staging email testing, create or select a Mailtrap inbox and copy its generated SMTP host, port, username and password into the private Render environment (or local `.env`):

- `SMTP_HOST`
- `SMTP_PORT`
- `SMTP_USERNAME`
- `SMTP_PASSWORD`
- `SMTP_FROM_EMAIL`
- `SMTP_USE_STARTTLS`

Mailtrap's SMTP host and credentials are specific to the inbox and integration configuration; retrieve them from the Mailtrap dashboard rather than copying guessed values from this guide. Do not put credentials in source control, documentation, screenshots or support messages.

The deployed API URL is a staging endpoint, not a customer-facing web application. This repository contains a backend API; use its Swagger UI or the Postman collection to navigate API functionality. Monnify remains Sandbox-only, and Sandbox requests do not demonstrate live settlement.

## 4. Start locally

### Prerequisites
- Ubuntu/Linux, macOS or Windows with WSL
- Python 3.12
- PostgreSQL
- Git

### Clone and install

~~~bash
git clone https://github.com/So-Prince/PaySplit-Project.git
cd PaySplit-Project
git switch main
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
~~~

### Create a local PostgreSQL database

On Ubuntu, if PostgreSQL is not installed:

~~~bash
sudo apt update
sudo apt install -y postgresql postgresql-contrib
sudo systemctl enable --now postgresql
sudo -u postgres psql
~~~

At the PostgreSQL prompt:

~~~sql
CREATE ROLE paysplit_user WITH LOGIN PASSWORD 'use-a-local-password';
CREATE DATABASE paysplit OWNER paysplit_user;
\q
~~~

### Configure environment

~~~bash
cp .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(48))"
~~~

Set your generated secret and local database URL in the private .env file. Safe local baseline:

~~~dotenv
APP_NAME=PaySplit API
APP_ENV=development
DEBUG=true
API_V1_PREFIX=/api/v1
DATABASE_URL=postgresql+psycopg://paysplit_user:YOUR_LOCAL_PASSWORD@localhost:5432/paysplit
SECRET_KEY=YOUR_GENERATED_LOCAL_SECRET
LOG_LEVEL=INFO
SALARY_ACCOUNT_PROVIDER=simulation
PAYOUT_PROVIDER=disabled
MONNIFY_ENV=sandbox
MONNIFY_BASE_URL=https://sandbox.monnify.com
PAYOUT_LIVE_ENABLED=false
PAYOUT_FUNDING_CONFIRMED=false
~~~

Keep .env private. Never commit credentials. Do not enable Sandbox payout dispatch until the provider runbook has been reviewed and an isolated acceptance environment is configured.

### Migrate and run

~~~bash
alembic upgrade head
alembic current
uvicorn app.main:app --reload
~~~

## 4. Navigate the API

PaySplit is a backend API. This repository does not contain a first-party web dashboard. Use Swagger UI or Postman to navigate backend features.

| Destination | Local URL | Purpose |
|---|---|---|
| API root | http://127.0.0.1:8000/ | Basic API response |
| Health | http://127.0.0.1:8000/api/v1/health | Application health |
| Swagger UI | http://127.0.0.1:8000/docs | Interactive endpoint explorer |
| ReDoc | http://127.0.0.1:8000/redoc | Readable API reference |
| OpenAPI | http://127.0.0.1:8000/openapi.json | Machine-readable API contract |

### Swagger: step-by-step
1. Start the API and open /docs.
2. Expand the route group for the feature you want.
3. Inspect the description, authentication, parameters, request body and response schema.
4. Select **Try it out** only after confirming the operation is safe for your local/test environment.
5. For protected routes, select **Authorize** and provide the access token as a Bearer token.
6. Execute the request and inspect both HTTP status and response body.
7. Save returned resource IDs for later requests belonging to the same test user.
8. Do not invoke admin, provider-write, payout or webhook endpoints casually. Read their runbook first.

The running OpenAPI document is authoritative for the routes and schemas available in that deployed version. Do not rely on old screenshots or stale API exports.

### Postman
Import postman/PaySplit-Backend.postman_collection.json. Set baseUrl to http://127.0.0.1:8000. Use a disposable email and unique test password. The collection stores tokens and created resource IDs in variables. See API_EXERCISE_GUIDE.md for request sequence.

## 5. User journey: account to active plan

### Step 1 — Register
Use the registration endpoint in Swagger with a disposable email and unique password. Registration creates the account and queues email verification; it does not automatically verify the account.

### Step 2 — Verify email
Retrieve the one-time token from the configured email provider/outbox and submit it to the verification endpoint. Never expose tokens in screenshots or messages.

If email delivery uses the transactional outbox, run:

~~~bash
python -m app.workers.emails --once
~~~

### Step 3 — Sign in
Use the login endpoint and save the access and refresh tokens securely in your API client. Use the access token as a Bearer token for protected routes.

### Step 4 — Manage sessions
Refresh sessions when needed. Refresh tokens rotate; do not replay an old token after successful rotation. Use logout to revoke the active refresh session.

### Step 5 — Complete profile and onboarding
Retrieve profile and onboarding status, then update required fields with synthetic information. Financial actions may remain unavailable until verification and eligibility requirements are met.

### Step 6 — Test identity verification
Use the configured Dojah Sandbox widget and opaque reference. The signed provider webhook—not a browser redirect alone—is authoritative for KYC completion. Use only provider-issued test identity data. Never submit real BVN/NIN values in a development exercise.

## 6. Salary account and incoming salary

### Salary account setup
1. Confirm the test user meets account and KYC eligibility checks.
2. Inspect salary-account endpoints in Swagger.
3. Configure Monnify Sandbox API key, secret and contract code privately.
4. Select the required identity type and consent.
5. Submit the provisioning request once.
6. Save the returned account reference and inspect the salary-account record.
7. If the outcome is uncertain, reconcile the existing reference. Do not create another account to work around an unknown result.

### Incoming payment processing

~~~text
Monnify notification
      |
      v
Webhook event queued
      |
      v
Collection worker claims event
      |
      v
Authenticated Monnify transaction query
      |
      +-- transaction/payment references match?
      +-- reserved-account product/account reference match?
      +-- provider status is PAID?
      +-- currency is NGN?
      +-- amountPaid equals settlementAmount?
      +-- PaySplit account owner is eligible?
      |
      +-- NO --> hold/reject; do not credit
      |
      +-- YES -> idempotent ledger posting
                        |
                        v
                  split execution
~~~

The collection worker verifies the transaction server-to-server before the incoming-payment service can post an eligible credit. A webhook alone must never create a salary credit. Amount or settlement mismatches are held for review. Reversal notifications are not automatically a completed ledger reversal.

Run bounded workers only in a configured Sandbox environment:

~~~bash
python -m app.workers.monnify_collections --once --batch-size 20
python -m app.workers.monnify_salary_reconciliation --limit 20
~~~

## 7. Split rules

A split rule defines how much of an eligible receipt is allocated and where it goes.

### Percentage example
Allocate 10% to an emergency savings wallet:
- Select percentage allocation.
- Set allocation value to 10.
- Select a valid wallet destination.
- Save and review the rule.

### Fixed amount example
Allocate ₦50,000 to a verified beneficiary:
- Select fixed allocation.
- Set the amount using the API's documented numeric format.
- Select the actual beneficiary ID returned by the backend.
- Save and review the rule.

### Preview and execute
1. List the user's rules and confirm intended rules are active.
2. Preview against an existing eligible salary receipt.
3. Review computed amounts and destinations.
4. Execute only after confirming the preview.
5. Supply an Idempotency-Key.
6. If the client times out, retry the same logical request with the same key.
7. Inspect split execution and allocation records.

Never use a new idempotency key to repeat an uncertain execution. A beneficiary allocation may exist before payout dispatch. Savings allocation is not a bank transfer.

## 8. Wallets and savings
1. List the authenticated user's wallets.
2. Create a wallet using a supported category.
3. Save its returned ID.
4. Use that ID as a split-rule destination.
5. Inspect wallet transactions and ledger-backed balance.

Do not change balances directly in the database. An allocation preview is not posted funds.

## 9. Beneficiaries
1. Retrieve supported banks.
2. Resolve a provider-approved Sandbox account.
3. Review the resolved account name.
4. Create the beneficiary.
5. Retrieve it and confirm verification/eligibility state.
6. Use its actual backend ID as a split destination.

Never use real bank details in tests, docs or screenshots. A beneficiary record does not prove a transfer has been made.

## 10. Payout lifecycle and admin operations

~~~text
Eligible beneficiary allocation
             |
             v
      Eligibility checks
             |
             v
       Funds reservation
             |
             v
      Persist payout attempt
             |
             v
     Monnify Sandbox transfer
             |
          OTP needed?
             |
             v
 Merchant email OTP -> authorized admin submits OTP
             |
             v
     Provider status verification
             |
             v
          Reconciliation
        /      |       \
      PAID   FAILED   UNKNOWN/PENDING
       |       |          |
   record   controlled   retain reservation;
   success  failure      reconcile original ref
~~~

### Sandbox dispatch
Sandbox payout dispatch is opt-in and off by default. It requires the Monnify Sandbox host and credentials, a non-production/non-demo environment, the explicit Sandbox dispatch flag, and the configured merchant disbursement account. Both PAYOUT_LIVE_ENABLED and PAYOUT_FUNDING_CONFIRMED must remain false.

Read MONNIFY_SANDBOX_ACCEPTANCE.md before enabling or running the payout worker. Never use live credentials or real funds.

### OTP authorization
1. An authorized administrator signs in through the admin authentication flow.
2. Inspect the existing payout record and provider status.
3. Retrieve the OTP from the merchant account's registered email.
4. Submit it through the documented authorization endpoint.
5. PaySplit queries the provider again and updates the existing payout.
6. The OTP is not stored as a reusable credential.

An authorized administrator may request a resend only when the provider reports a supported OTP state or delivery failure. Resend uses the existing transfer reference; it does not create a new payout. If provider status cannot be verified, stop and retain the reservation pending reconciliation.

### Unknown outcomes
A timeout or failed status lookup does not prove that a transfer failed. Do not create another payout or release reserved funds based only on a client error. Reconcile the original immutable transfer reference. If the provider outcome remains unknown, keep the payout unresolved and escalate for review.

Admin endpoints can include payout inspection, provider balance/status checks, reconciliation, OTP authorization/resend and recovery operations. Use the exact route schemas and role requirements in the deployed Swagger document. Admin access is privileged and must be individually assigned and audited.

## 11. Background workers

Run workers from the repository root with the virtual environment active:

~~~bash
python -m app.workers.emails --once
python -m app.workers.monnify_salary_reconciliation --limit 20
python -m app.workers.monnify_collections --once --batch-size 20
~~~

The payout worker is a separate Sandbox acceptance operation:

~~~bash
python -m app.workers.payouts --once --batch-size 20
~~~

Only run it after reviewing the provider runbook and intentionally configuring the Sandbox gates. Continuous polling requires a supervised process and operational monitoring.

## 12. Tests

~~~bash
python -m compileall -q app migrations
pytest -q
~~~

PostgreSQL concurrency tests require a separate disposable database:

~~~bash
PAY_SPLIT_POSTGRES_TEST_URL='postgresql+psycopg://USER:PASSWORD@localhost:5432/paysplit_test' pytest -q tests/test_postgres_split_concurrency.py
~~~

Never run tests against important or real customer data. Passing tests do not prove provider acceptance or live settlement.

## 13. Troubleshooting

| Symptom | Inspect |
|---|---|
| API startup fails | Virtual environment, requirements, .env, DATABASE_URL, SECRET_KEY and startup logs |
| Database connection fails | PostgreSQL service, database/role, credentials and URL |
| Missing tables | Run alembic upgrade head against the intended database |
| Swagger unavailable | Uvicorn startup and /docs host/port |
| 401 | Login again; inspect access token and Bearer authorization |
| 403 | Role, onboarding, KYC and financial eligibility; do not bypass |
| 409 | Resource lifecycle, duplicate/idempotency key and provider status |
| 502/503 | Sandbox host, credentials, provider availability and logs; do not blindly retry financial writes |
| Payout pending/unknown | Reconcile the original provider reference; do not create a replacement |
| OTP resend rejected | Inspect provider status; resend is allowed only in supported OTP states |
| Worker does not process events | Worker config, event type, retry state and provider setup |

## 14. Financial safety rules

- Monnify Sandbox only; never use live credentials in this development project.
- Keep PAYOUT_LIVE_ENABLED=false and PAYOUT_FUNDING_CONFIRMED=false.
- Keep Sandbox payout dispatch disabled except during a deliberate acceptance exercise.
- A webhook is not proof of payment.
- An initiated payout, OTP email or HTTP success is not proof of beneficiary receipt.
- Never blindly retry a provider write after a timeout or uncertain result.
- Reconcile using the original provider reference.
- Do not manually edit ledger entries, balances, payout states or provider references.
- Use synthetic identities and provider-issued Sandbox account data only.
- Never commit secrets, BVN/NIN, bank details, OTPs, tokens or customer information.
- Production requires separate provider, legal, regulatory, security, privacy, operational and settlement sign-offs.

## 15. Related documentation

- [README](../README.md) — project overview and quick start.
- [API exercise guide](API_EXERCISE_GUIDE.md) — Swagger and Postman.
- [Monnify Sandbox acceptance](MONNIFY_SANDBOX_ACCEPTANCE.md) — collection and payout controls.
- [Dojah KYC setup](PHASE_2_DOJAH_KYC_SETUP.md) — identity verification.
- [Production security runbook](PHASE_9_PRODUCTION_SECURITY_RUNBOOK.md) — security controls and outstanding evidence.
- [Production readiness programme](PHASE_11_READINESS_EXECUTION_PROGRAMME.md) — release workstreams and gates.
