# PaySplit Backend

PaySplit is a backend platform that helps users allocate incoming salary across savings and beneficiary destinations using configurable split rules. The backend exposes versioned APIs for separate web and mobile clients.

> **Project status:** Development / technical demonstration. PaySplit is **not approved for production financial use**. Monnify integration is restricted to Sandbox; live funding and payout dispatch remain disabled. Do not use real customer identity or financial data in a demo.

## Product overview

A user configures a salary allocation plan—for example, a fixed amount to a family member, a percentage to savings, and another allocation to a second beneficiary. When an eligible salary receipt is verified and posted, PaySplit's split engine calculates allocations and records the resulting financial movements in a double-entry ledger.

The backend is designed around financial correctness: provider events are authenticated and deduplicated, incoming payments are verified before ledger posting, payout outcomes are reconciled with the provider, and balances are derived from posted ledger entries rather than mutable cached totals.

## Technology stack

| Area | Technology | Purpose |
|---|---|---|
| Language | Python 3.12 | Backend implementation |
| API | FastAPI | Versioned REST API and generated OpenAPI documentation |
| Database | PostgreSQL | Persistent application and financial records |
| ORM / migrations | SQLAlchemy / Alembic | Data access and schema evolution |
| Validation | Pydantic / pydantic-settings | Request, response and configuration validation |
| Testing | pytest / HTTPX | Unit and API integration tests |
| Identity verification | Dojah EasyOnboard | Nigerian BVN/NIN verification integration |
| Payment gateway | Monnify Sandbox | Reserved salary-account provisioning; payment collection and payouts are being integrated in stages |
| CI | GitHub Actions | Automated tests and dependency checks |

## Monnify Sandbox acceptance

See [docs/MONNIFY_SANDBOX_ACCEPTANCE.md](docs/MONNIFY_SANDBOX_ACCEPTANCE.md) for the current provider boundaries, worker commands, signature limitations, fee policy and acceptance gates. In particular, unsigned Sandbox webhook notifications cannot automatically credit salary ledgers, and payout dispatch remains disabled.

## Identity verification

PaySplit uses Dojah EasyOnboard for Nigerian BVN verification with selfie/liveness. The authenticated `POST /api/v1/verification/sdk-session?identity_type=bvn` endpoint returns the public SDK configuration, an opaque `reference_id`, and a ready-to-open `verification_url` in the form `https://identity.dojah.io/?widget_id=<widget_id>&reference_id=<reference_id>`. The URL is built from the configured BVN widget and the same reference persisted for webhook correlation. The Dojah secret key is never returned. PaySplit approves KYC only after a valid signed `kyc_widget` webhook confirms the required government-data and selfie/liveness checks. Sandbox AML is recorded as `not_tested`; production AML remains fail-closed. Browser redirects are not authoritative. See `docs/PHASE_2_DOJAH_KYC_SETUP.md` and `docs/dojah-easyonboard-sandbox-test.md`.

## Architecture at a glance

PaySplit uses a **modular monolith**: one FastAPI application and PostgreSQL database, with business capabilities separated into modules. The API layer validates and authorizes requests; services implement domain workflows; SQLAlchemy models persist state; Alembic manages schema changes. Provider integrations are isolated behind provider/service modules. Durable outbox records and bounded workers handle asynchronous provider verification, payout dispatch and email delivery.

The repository is backend-only. Web and mobile clients are separate consumers of the API.

## Local development

### Prerequisites

- Ubuntu/Linux, macOS or Windows with WSL
- Python **3.12**
- PostgreSQL **16** (or a compatible supported PostgreSQL release)
- Git

### 1. Clone the repository

```bash
git clone https://github.com/So-Prince/PaySplit-Project.git
cd PaySplit-Project
git switch main
```

If you are intentionally working from another branch, replace the branch name with that branch. The feature branch is the current development branch; do not assume it has been merged into `main`.

### 2. Create and activate a virtual environment

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
```

### 3. Create a local PostgreSQL database

On Ubuntu, if PostgreSQL is not already installed:

```bash
sudo apt update
sudo apt install -y postgresql postgresql-contrib
sudo systemctl enable --now postgresql
sudo -u postgres psql
```

At the PostgreSQL prompt, create a development-only role and database (choose your own local password):

```sql
CREATE ROLE paysplit_user WITH LOGIN PASSWORD 'replace-with-a-local-password';
CREATE DATABASE paysplit OWNER paysplit_user;
\q
```

Do not reuse this example password outside your local machine.

### 4. Configure environment variables

```bash
cp .env.example .env
```

Generate a local application secret:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Edit `.env` and set at least these values:

```dotenv
APP_NAME=PaySplit API
APP_ENV=development
DEBUG=true
API_V1_PREFIX=/api/v1
DATABASE_URL=postgresql+psycopg://paysplit_user:YOUR_LOCAL_PASSWORD@localhost:5432/paysplit
SECRET_KEY=PASTE_YOUR_GENERATED_LOCAL_SECRET
LOG_LEVEL=INFO

# Keep all provider/live-money gates disabled for local development.
SALARY_ACCOUNT_PROVIDER=simulation
PAYOUT_PROVIDER=disabled
MONNIFY_ENV=sandbox
MONNIFY_BASE_URL=https://sandbox.monnify.com
MONNIFY_API_KEY=YOUR_SANDBOX_API_KEY
MONNIFY_SECRET_KEY=YOUR_SANDBOX_SECRET_KEY
MONNIFY_CONTRACT_CODE=YOUR_SANDBOX_CONTRACT_CODE
PAYOUT_LIVE_ENABLED=false
PAYOUT_FUNDING_CONFIRMED=false
```

Replace the database password and secret with values generated for your machine. Keep `.env` private; it is ignored by Git. Never commit credentials, real identity numbers, provider payloads or customer data.

The example configuration intentionally leaves provider credentials and optional encryption keys blank. Some workflows (for example, encrypted beneficiary/account data, admin MFA, email delivery and provider acceptance) require additional secrets and provider configuration. Consult the relevant setup/runbook before enabling them. Do not paste secrets into issues, commits or chat.

### 5. Apply database migrations

```bash
alembic upgrade head
alembic current
```

The first command applies all migrations to the configured database. The second reports the current database revision.

### 6. Start the API

```bash
uvicorn app.main:app --reload
```

The local API is available at:

- Root: http://127.0.0.1:8000/
- Interactive Swagger UI: http://127.0.0.1:8000/docs
- ReDoc: http://127.0.0.1:8000/redoc
- OpenAPI JSON: http://127.0.0.1:8000/openapi.json

FastAPI generates the OpenAPI document from the registered routes and Pydantic schemas at runtime. The generated document is available at `/openapi.json`. Export a versioned JSON copy with `python scripts/export_openapi.py` (default output: `docs/openapi.json`). An importable Postman collection is provided at `postman/PaySplit-Backend.postman_collection.json`; follow `docs/API_EXERCISE_GUIDE.md` for setup, authentication, request order and safety boundaries.

### 7. Run the automated tests

In a second terminal, activate the same virtual environment and run:

```bash
pytest -q
```

The test suite uses an isolated SQLite test database for most unit/API tests. PostgreSQL-specific concurrency tests require the dedicated environment variable and a disposable PostgreSQL database:

```bash
PAY_SPLIT_POSTGRES_TEST_URL='postgresql+psycopg://USER:PASSWORD@localhost:5432/paysplit_test' pytest -q tests/test_postgres_split_concurrency.py
```

Use a separate test database for that command; never point test execution at a database containing real or important data.

## API usage and exploration

All versioned API routes are under `/api/v1`. Start the application and use Swagger UI at `/docs` to inspect request schemas, authenticate and exercise available endpoints. The API requires valid authentication for protected operations. Do not treat a successful HTTP response from a simulated or test path as proof of a real bank transfer or provider settlement.

An importable Postman collection is provided at `postman/PaySplit-Backend.postman_collection.json`; follow `docs/API_EXERCISE_GUIDE.md` for setup, authentication, request order and safety boundaries. The generated OpenAPI JSON at `/openapi.json` is the current interactive contract source.

## Main backend capabilities

- Authentication, email verification, password reset and refresh-session lifecycle.
- User profile and onboarding status.
- Nigerian BVN identity verification through Dojah EasyOnboard, with a generated hosted verification URL, opaque reference correlation and signed webhook processing.
- Monnify Sandbox reserved-account provisioning; incoming-payment webhook verification is a subsequent integration milestone.
- Provider verification before qualifying incoming credits are posted.
- Configurable split rules, allocation calculations and split execution records.
- Double-entry ledger and ledger-derived wallet/Salary Account balances.
- Beneficiary bank directory, account resolution and payout lifecycle foundations.
- Reconciliation workflows and read-only admin operational views.
- User-scoped notifications, transaction receipts, PDF statements and CSV exports.
- Product analytics event capture and PRD success-metric reporting foundations.

These capabilities have different acceptance levels. Repository code and automated tests do not establish that a third-party provider account, live product, webhook delivery, funding arrangement or regulatory approval has been accepted.

## Asynchronous workers

Workers support bounded one-cycle execution with `--once` and controlled polling. Examples:

```bash
python -m app.workers.emails --once
python -m app.workers.monnify_salary_reconciliation --limit 20
python -m app.workers.monnify_collections --once --batch-size 20
python -m app.workers.payouts --once
```

Run a worker only after its dependencies and environment configuration have been reviewed. Do not run payout dispatch against live credentials or real funds as part of local setup. Continuous polling should be supervised as a separate process in an appropriately configured environment.

## Provider and financial safety boundaries

- **Monnify is the selected provider.** HePaid and Paystack are not supported providers for new PaySplit operations. Historical provider records remain available for audit and accounting.
- Monnify credentials must be Sandbox credentials and must use `https://sandbox.monnify.com`. Live API hosts and live credentials are rejected by application configuration.
- DVA creation and read-only reconciliation are Sandbox-only capabilities in the current migration stage. The reconciliation worker can resolve an uncertain DVA by its existing reference; it never creates a second account. Incoming collection webhooks are only queued for verification and do not post salary funds. Payout dispatch remains hard-disabled until the Monnify disbursement adapter and reconciliation controls pass acceptance.
- Incoming credits must be verified against the provider before salary credit. A virtual-account credit alone does not independently prove employer/payroll origin; the salary-identification policy remains a product/compliance decision.
- Payouts must be funded and reconciled. Unknown provider outcomes must be reconciled by their original reference, not blindly retried.
- Dojah live KYC requires account approval, live App ID/secret, published BVN/NIN widgets, funded wallet and a separate live webhook secret.
- Never use real BVN/NIN, bank account details or personal data in examples, tests, screenshots or demo recordings.

Keep these safety gates false unless the required provider evidence, approvals and controlled release process have been completed:

```dotenv
PAYOUT_LIVE_ENABLED=false
PAYOUT_FUNDING_CONFIRMED=false
```

A local or hosted demonstration must use isolated test data and clearly identify simulated/test outcomes. It must not imply that real funds moved.

## Documentation and operational runbooks

| Document | Contents |
|---|---|
| `docs/PRD_V1_IMPLEMENTATION_AUDIT.md` | FR-01 to FR-33 implementation traceability and phase status |
| `docs/PRD_SUCCESS_METRICS.md` | Metric definitions, event sources, formulas and limitations |
| `docs/API_EXERCISE_GUIDE.md` | OpenAPI export, Postman import, request sequence and API testing notes |
| `docs/DEMO_DEPLOYMENT_GUIDE.md` | Safe Render/Neon demo deployment, environment restrictions and verification |
| `docs/TOOL_SELECTION_AND_TECHNICAL_APPROACH.md` | Technology choices, architecture, provider sandboxes, testing and hosting rationale |
| `postman/PaySplit-Backend.postman_collection.json` | Importable Postman collection for core API workflows |
| `scripts/export_openapi.py` | Reproducible exporter for the FastAPI OpenAPI JSON document |
| `render.yaml` | Restricted Render demo service blueprint; automatic deploys disabled |
| `.python-version` | Python 3.12 version line used by local setup and CI |
| `.github/workflows/openapi-export.yml` | CI workflow that validates and uploads a downloadable OpenAPI artifact |
| `docs/PHASE_2_DOJAH_KYC_SETUP.md` | Dojah Sandbox/Live setup, hosted flows and webhook acceptance |
| `docs/PHASE_3_6_PROVIDER_ACCEPTANCE_RUNBOOK.md` | Superseded historical HePaid/Paystack acceptance record; not for current operations |
| `docs/PHASE_9_PRODUCTION_SECURITY_RUNBOOK.md` | Security controls, operational prerequisites and remaining gaps |
| `docs/PHASE_11_REGULATORY_PRODUCTION_READINESS.md` | Regulatory, partner, operational and production release gates |
| `docs/PHASE_11_READINESS_EXECUTION_PROGRAMME.md` | Executable Phase 11 workstreams, owners, pass criteria and gate sequence |
| `docs/PHASE_11_EVIDENCE_REGISTER.csv` | 32-row evidence register with accountable owners and release blockers |
| `docs/PHASE_11_OPERATIONAL_CONTROL_TEMPLATES.md` | Daily reconciliation, incident, risk acceptance and go/no-go templates |
| `docs/PHASE_11_COUNSEL_BRIEF.md` | Product/funds-flow facts and legal questions for Nigerian financial-services counsel |

The runbooks describe required work and evidence; they are not proof that provider-backed acceptance, legal review, regulatory compliance or production readiness has been achieved.

## Troubleshooting

- **Settings validation fails at startup:** check that `.env` exists and that `DATABASE_URL` and `SECRET_KEY` are set. Review provider URL/key pairing if provider credentials are configured.
- **Database connection fails:** confirm PostgreSQL is running, the database and role exist, and the username/password/host in `DATABASE_URL` are correct.
- **Missing tables or schema errors:** activate the virtual environment and run `alembic upgrade head` against the intended database.
- **Swagger UI is unavailable:** confirm Uvicorn started without import/configuration errors and visit `/docs` on the same host/port.
- **Dojah hosted-link creation requires configuration:** set the sandbox App ID, secret key, webhook signing secret, and published BVN/NIN widget IDs; use the documented sandbox host.
- **Provider or payout workflow is blocked:** this may be an intentional safety control. Do not bypass it by enabling live gates without documented provider evidence and approval.

## Project status and contribution

This repository is under active development. Work is tracked on feature branches and validated with GitHub Actions. Review the implementation audit and phase runbooks before treating a feature as complete. Do not merge to `main`, deploy a production service, or enable live financial operations without explicit release approval and the required evidence.
