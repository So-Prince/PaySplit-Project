
# PaySplit Backend

PaySplit is a salary-allocation backend. Users define rules that route eligible incoming salary receipts into savings destinations and beneficiary allocations. The backend verifies incoming payment events, records financial movements in a double-entry ledger, calculates split allocations, and manages payout attempts and reconciliation.

> **Project status: Development / technical demonstration.** PaySplit is not approved for production financial use. Provider activity described here is Sandbox-only. Live payout and live funding gates must remain disabled. A Sandbox transfer instruction is not evidence that real funds moved or that a beneficiary received money.

## Start here

**New to PaySplit? Read the [User and Operations Guide](docs/PAYSPLIT_USER_AND_OPERATIONS_GUIDE.md).** It explains setup, Swagger/Postman navigation, onboarding, salary processing, split rules, beneficiaries, payouts, OTP authorization, reconciliation and troubleshooting.

## Deployed service and provider links

| Service | URL | Use |
|---|---|---|
| PaySplit staging API | https://paysplit-dojah-staging-api-r9ql.onrender.com | Deployed backend API |
| PaySplit staging Swagger UI | https://paysplit-dojah-staging-api-r9ql.onrender.com/docs | Explore and test deployed API endpoints |
| PaySplit Render service dashboard | https://dashboard.render.com/web/srv-dcdskqvf3r2c73eeipe0 | Deployment, logs, environment and service settings |
| Monnify Sandbox API | https://sandbox.monnify.com | Payment collections and Sandbox disbursement API host |
| Monnify API documentation | https://developers.monnify.com/api | Payment provider integration reference |
| Mailtrap | https://mailtrap.io | Email testing and SMTP inbox management |

**Environment note:** PaySplit currently integrates with Monnify Sandbox. Do not use the Sandbox host as evidence of live payment capability or settlement. The application accepts generic SMTP settings (`SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, and `SMTP_FROM_EMAIL`). Mailtrap is the email testing service/dashboard; copy the SMTP host, port and credentials generated for your Mailtrap inbox into the private deployment environment. The SMTP host and credentials are inbox-specific, so they are intentionally not hard-coded here. Never commit credentials or API secrets.

## Product flow

~~~text
User account and onboarding
          |
          v
Monnify reserved salary account (Sandbox)
          |
          v
Incoming payment notification
          |
          v
Server-to-server provider verification
          |
          v
Eligible incoming payment -> double-entry ledger
          |
          v
Split rules -> savings/wallet allocations
          |                 |
          |                 +--> ledger-backed balance
          |
          +--> beneficiary allocation
                       |
                       v
                payout reservation
                       |
                       v
              Monnify Sandbox transfer
                       |
                       v
              OTP / status verification
                       |
                       v
                 reconciliation
~~~

## Current capabilities

- Authentication, email verification, password reset and refresh-session lifecycle.
- User profile and onboarding status.
- Dojah EasyOnboard identity verification and signed webhook processing.
- Monnify Sandbox reserved-account provisioning and account reconciliation.
- Incoming payment notification intake, server-to-server verification and eligibility checks before ledger posting.
- Percentage and fixed split rules, previews and split execution.
- Double-entry ledger and ledger-derived balances.
- Wallets, beneficiary records, bank directory and account resolution.
- Payout reservations, persisted attempts and Monnify Sandbox transfer initiation.
- Merchant-email OTP authorization, supported OTP resend and provider-status reconciliation.
- User-scoped notifications, receipts, PDF statements and CSV exports.
- Restricted administrator operations for financial inspection and reconciliation.

Capabilities have different acceptance levels. Code and automated tests do not prove provider approval, settlement, production readiness or regulatory compliance. A payout can remain pending or unknown until its original provider reference is authoritatively reconciled.

## Technology

| Layer | Technology |
|---|---|
| Language | Python 3.12 |
| API | FastAPI |
| Database | PostgreSQL |
| ORM/migrations | SQLAlchemy, Alembic |
| Validation/configuration | Pydantic, pydantic-settings |
| Testing | pytest, HTTPX |
| Identity provider | Dojah EasyOnboard |
| Payment provider | Monnify Sandbox |
| CI | GitHub Actions |

The backend is a modular monolith: one FastAPI service and PostgreSQL database, with API, domain service, persistence, provider-adapter and worker modules. This repository does not contain a first-party web/mobile dashboard.

## Local setup

### 1. Clone and install

~~~bash
git clone https://github.com/So-Prince/PaySplit-Project.git
cd PaySplit-Project
git switch main
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
~~~

### 2. Create PostgreSQL database

On Ubuntu, if PostgreSQL is not installed:

~~~bash
sudo apt update
sudo apt install -y postgresql postgresql-contrib
sudo systemctl enable --now postgresql
sudo -u postgres psql
~~~

Then run:

~~~sql
CREATE ROLE paysplit_user WITH LOGIN PASSWORD 'use-a-local-password';
CREATE DATABASE paysplit OWNER paysplit_user;
\q
~~~

### 3. Configure environment

~~~bash
cp .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(48))"
~~~

Set the generated SECRET_KEY and local DATABASE_URL in the private .env. Keep provider dispatch disabled for ordinary local development:

~~~dotenv
APP_ENV=development
DEBUG=true
DATABASE_URL=postgresql+psycopg://paysplit_user:YOUR_LOCAL_PASSWORD@localhost:5432/paysplit
SECRET_KEY=YOUR_GENERATED_LOCAL_SECRET
SALARY_ACCOUNT_PROVIDER=simulation
PAYOUT_PROVIDER=disabled
MONNIFY_ENV=sandbox
MONNIFY_BASE_URL=https://sandbox.monnify.com
PAYOUT_LIVE_ENABLED=false
PAYOUT_FUNDING_CONFIRMED=false
~~~

### 4. Migrate and run

~~~bash
alembic upgrade head
alembic current
uvicorn app.main:app --reload
~~~

## Navigate the API

| Tool | Local address | Purpose |
|---|---|---|
| API root | http://127.0.0.1:8000/ | Basic API response |
| Health | http://127.0.0.1:8000/api/v1/health | Application health |
| Swagger UI | http://127.0.0.1:8000/docs | Interactive endpoint explorer |
| ReDoc | http://127.0.0.1:8000/redoc | Read API schemas |
| OpenAPI | http://127.0.0.1:8000/openapi.json | Machine-readable contract |

Use Swagger's **Authorize** control for protected routes. The running OpenAPI document is the authoritative route/schema reference. Import postman/PaySplit-Backend.postman_collection.json for curated requests. See [API Exercise Guide](docs/API_EXERCISE_GUIDE.md).

## Workers

Run bounded workers from the repository root with the virtual environment active:

~~~bash
python -m app.workers.emails --once
python -m app.workers.monnify_salary_reconciliation --limit 20
python -m app.workers.monnify_collections --once --batch-size 20
~~~

Payout worker execution is a separate Sandbox acceptance operation. Review [Monnify Sandbox Acceptance](docs/MONNIFY_SANDBOX_ACCEPTANCE.md) before enabling or running it.

## Tests

~~~bash
python -m compileall -q app migrations
pytest -q
~~~

PostgreSQL concurrency tests require a separate disposable database:

~~~bash
PAY_SPLIT_POSTGRES_TEST_URL='postgresql+psycopg://USER:PASSWORD@localhost:5432/paysplit_test' pytest -q tests/test_postgres_split_concurrency.py
~~~

## Payment and security boundaries

- Monnify Sandbox is the selected provider. HePaid and Paystack are not active providers or fallbacks for new operations.
- Sandbox account and payout operations do not establish live collection or settlement behaviour.
- Incoming payment notifications are triggers for authenticated server-to-server verification, not proof of payment.
- Incoming payments must pass reference, account, status, currency, amount and eligibility checks before ledger posting.
- Mismatches are held for review; do not manually credit the ledger.
- Payouts are tracked against their original transfer reference. Unknown outcomes must be reconciled; never blindly initiate a replacement transfer.
- Sandbox payout dispatch is opt-in and disabled by default. It is permitted only in an appropriately configured non-production/non-demo Sandbox environment.
- Keep PAYOUT_LIVE_ENABLED=false and PAYOUT_FUNDING_CONFIRMED=false.
- Never use real BVN/NIN, bank details, customer information, OTPs or provider credentials in tests, screenshots, commits or support messages.

Production requires separate provider acceptance, settlement/safeguarding evidence, legal/regulatory review, security/privacy sign-off, incident readiness, monitoring, backup/restore evidence and controlled release approval.

## Documentation

| Document | Purpose |
|---|---|
| [User and Operations Guide](docs/PAYSPLIT_USER_AND_OPERATIONS_GUIDE.md) | End-to-end guide to navigating PaySplit and payment workflows |
| [API Exercise Guide](docs/API_EXERCISE_GUIDE.md) | Swagger, OpenAPI and Postman |
| [Monnify Sandbox Acceptance](docs/MONNIFY_SANDBOX_ACCEPTANCE.md) | Provider verification, collection worker, payout dispatch, OTP and reconciliation |
| [Dojah KYC Setup](docs/PHASE_2_DOJAH_KYC_SETUP.md) | Dojah Sandbox/Live setup and webhook acceptance |
| [PRD Implementation Audit](docs/PRD_V1_IMPLEMENTATION_AUDIT.md) | Feature traceability and phase status |
| [Production Security Runbook](docs/PHASE_9_PRODUCTION_SECURITY_RUNBOOK.md) | Security controls and remaining evidence |
| [Production Readiness Programme](docs/PHASE_11_READINESS_EXECUTION_PROGRAMME.md) | External workstreams and release gates |
| [Evidence Register](docs/PHASE_11_EVIDENCE_REGISTER.csv) | Production-readiness evidence tracking |
| [Operational Control Templates](docs/PHASE_11_OPERATIONAL_CONTROL_TEMPLATES.md) | Reconciliation, incident and go/no-go templates |
| [Counsel Brief](docs/PHASE_11_COUNSEL_BRIEF.md) | Funds-flow facts and questions for Nigerian counsel |

Runbooks describe procedures and required evidence. They are not proof that a provider, regulator, bank, auditor or legal adviser has approved the product.
