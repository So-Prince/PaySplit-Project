# PaySplit Backend

PaySplit is a backend platform for automated salary allocation.

The backend exposes APIs consumed by separate web and mobile applications.

## Technology Stack

- Python
- FastAPI
- PostgreSQL
- SQLAlchemy
- Alembic
- Pytest

## Architecture

PaySplit uses a modular monolith architecture.

Business capabilities are organised into separate modules while sharing
one application deployment and PostgreSQL database.

## Project Setup

### 1. Clone the repository

```bash
git clone https://github.com/So-Prince/PaySplit-Project.git
cd PaySplit-Project
```
## Phase 7 — Incoming salary payments

PaySplit uses HePaid virtual accounts for salary collection. HePaid webhook
notifications are verified using the exact raw request body and the
`HePaid-Signature` timestamped HMAC-SHA256 header. The webhook endpoint
persists a deduplicated event and outbox message; it does not post a ledger
entry in the HTTP request.

The collection worker calls HePaid's transaction verification endpoint with a
fresh `Idempotency-Key` for each verification call. A salary receipt is
eligible for posting only when the verified transaction matches the signed
event's reference and amount, has the expected NGN currency, reports
`Succeeded`, and has source `VirtualAccount`. PaySplit then uses the existing
incoming-payment service and Model A ledger posting path.

Run one bounded collection-verification cycle:

```bash
python -m app.workers.hepaid_events --once
```

The worker can also poll continuously:

```bash
python -m app.workers.hepaid_events --poll-interval 5 --batch-size 20
```

HePaid virtual-account provisioning requires explicit BVN/NIN consent. Raw
identity numbers are forwarded to HePaid for provisioning and are not
persisted by PaySplit. An account is activated only after HePaid returns an
`Active` account with valid bank details; the account number is encrypted
before it is stored.


Pending HePaid virtual accounts are reconciled using the original provider
reference. Run one bounded reconciliation cycle:

```bash
python -m app.workers.hepaid_virtual_accounts --once
```

A continuously supervised worker can poll at a controlled interval:

```bash
python -m app.workers.hepaid_virtual_accounts --poll-interval 60 --batch-size 20
```

The worker activates only an `Active` account with validated NGN bank
details, encrypts the account number before persistence, leaves `Pending`
accounts unresolved, and records `Failed`/`Deallocated` outcomes as failed.
It uses the read-only `GET /v1/virtual-accounts/{reference}` endpoint and
never repeats account creation. The worker remains gated by confirmed
balance-held settlement.

## Phase 9 — Financial visibility and statements

Financial balances are derived from posted double-entry ledger entries. The
application does not maintain separate cached Wallet or Salary Account
balances.

### Financial visibility endpoints

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/api/v1/wallets` | List the authenticated user's active Wallets and ledger-backed balances |
| GET | `/api/v1/wallets/{wallet_id}/transactions` | List activity for one owned Wallet |
| GET | `/api/v1/salary-account/financial-summary` | Salary balance and confirmed salary-receipt totals |
| GET | `/api/v1/salary-account/receipts` | Salary receipt history |
| GET | `/api/v1/split-executions` | Split execution history, with status and date filters |
| GET | `/api/v1/transactions` | Unified transaction history with filters and pagination |
| GET | `/api/v1/transactions/{transaction_id}` | User-scoped transaction details |
| GET | `/api/v1/transactions/{transaction_id}/receipt` | Receipt details and salary split snapshots |
| GET | `/api/v1/transactions/export.csv` | CSV export of filtered transaction history |

### PDF account statements

Statements are account-specific so each statement has a meaningful opening,
running, and closing balance. A Salary Account statement is never combined
with a Wallet statement.

- `GET /api/v1/salary-account/statement.pdf?start_date=YYYY-MM-DD&end_date=YYYY-MM-DD`
- `GET /api/v1/salary-account/statement.pdf?salary_account_id=123&start_date=YYYY-MM-DD&end_date=YYYY-MM-DD`
- `GET /api/v1/wallets/{wallet_id}/statement.pdf?start_date=YYYY-MM-DD&end_date=YYYY-MM-DD`

Statement date boundaries are inclusive and interpreted in UTC. The maximum
period is 366 calendar days and each PDF is limited to 10,000 posted
transactions. Opening balance includes posted ledger activity before the
period; period rows include only posted transactions with a posting timestamp.
Pending and failed transactions are excluded. PDFs are returned as downloads
with private, no-store cache headers.

Install the PDF rendering dependency with the rest of the backend requirements:

```bash
pip install -r requirements.txt
```


### In-app notifications

PaySplit stores financial activity notifications in the database and exposes
a user-scoped inbox. Notifications are written in the same database
transaction as the financial event that creates them, so a rolled-back salary
receipt or split execution cannot leave behind a success notification.

Current notification events:

- `salary_received`: a qualifying, settled salary payment was posted to the
  user's Salary Account.
- `split_execution_completed`: an automatic or manual split execution
  completed, including its status, allocated amount, and remaining amount.

Inbox endpoints:

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/api/v1/notifications` | List notifications; supports `unread_only`, `limit`, and `offset` |
| GET | `/api/v1/notifications/unread-count` | Return unread notification count |
| PATCH | `/api/v1/notifications/{notification_id}/read` | Mark one notification as read |
| POST | `/api/v1/notifications/read-all` | Mark all current user's notifications as read |

Notifications are private to the authenticated user. Event deduplication keys
prevent duplicate notification records. This release implements the in-app
inbox; email, SMS, and push delivery require separately configured providers
and are not represented as delivered by this feature.



## Nigeria identity-provider integration (Ninja hosted KYC)

PaySplit supports Nigerian BVN and NIN verification through Ninja's hosted
KYC flows. The backend creates a one-time hosted link; the customer completes
identity matching, selfie comparison and active liveness on Ninja's page.
PaySplit accepts only the signed Ninja webhook as the authoritative result.
A browser redirect is never treated as proof of verification.

Configure two separate Ninja Sandbox flows, one for NIN and one for BVN. Both
must enable `selfie_required=true` and `liveness_required=true`. Set the
matching flow IDs and each flow's own webhook signing secret in the local
untracked `.env` file:

```env
NINJA_API_KEY=sk_sandbox_your_sandbox_secret
NINJA_BASE_URL=https://api.sandbox.ninja.boucloud.io
NINJA_NIN_FLOW_ID=vf_your_nin_flow
NINJA_NIN_WEBHOOK_SECRET=your_nin_flow_signing_secret
NINJA_BVN_FLOW_ID=vf_your_bvn_flow
NINJA_BVN_WEBHOOK_SECRET=your_bvn_flow_signing_secret
KYC_LIVENESS_REQUIRED=true
```

Sandbox credentials must use the Ninja sandbox host. Live credentials use
`https://api.ninja.boucloud.io` and require Ninja KYB approval. Never commit
Ninja credentials or flow secrets.

Authenticated Nigerian users with verified email and completed profiles can
start a hosted NIN or BVN journey:

- `POST /api/v1/verification/hosted-link?identity_type=nin`
- `POST /api/v1/verification/hosted-link?identity_type=bvn`
- `GET /api/v1/verification/me` — retrieve the latest verification status.
- `GET /api/v1/onboarding/status` — retrieve consolidated onboarding,
  KYC/liveness, financial eligibility and salary-account readiness.
- Ninja webhook: `POST /api/v1/webhooks/ninja`.

The backend stores provider/session references and verification outcomes, not
raw BVN/NIN values, registry records, selfies, video or one-time hosted URLs.
Restricted financial operations remain blocked until the authoritative KYC
result and mandatory liveness result are approved. Review outcomes remain
pending and do not grant financial access.

See `docs/PHASE_2_NINJA_KYC_SETUP.md` for the flow configuration, webhook
contract, migration and sandbox acceptance checklist. Actual Ninja Sandbox
credentials, flow creation and provider-backed webhook delivery must be
tested with the Ninja account before considering this integration accepted.
International identity verification is not enabled by this Nigeria-specific
BVN/NIN flow.

## HePaid payment gateway integration

HePaid is PaySplit's sole payment gateway. Configure its test credentials
locally; never commit secrets:

```env
SALARY_ACCOUNT_PROVIDER=hepaid
PAYOUT_PROVIDER=hepaid
HEPAID_SECRET_KEY=hp_test_sk_your_test_secret
HEPAID_WEBHOOK_SECRET=whsec_your_test_webhook_secret
HEPAID_BASE_URL=https://hepaid-be-dev-14573850302.europe-west1.run.app/v1
HEPAID_LIVE_API_AVAILABLE=false
HEPAID_BALANCE_HELD_SETTLEMENT_CONFIRMED=false
```

Salary-account provisioning is available at
`POST /api/v1/salary-account/provisioning-requests`. Include an
`Idempotency-Key` header and explicit consent:

```json
{
  "consent_to_identity_validation": true,
  "identity_type": "NIN",
  "identity_number": "12345678901"
}
```

The number above is a schema example only. Never use real identity data in
documentation, logs, tests or source control.

HePaid webhook intake is `POST /api/v1/webhooks/hepaid`. It verifies the
timestamped HMAC-SHA256 signature over `{timestamp}.{raw request body}` using
the full `whsec_` secret and rejects timestamps outside five minutes. The
event ID is deduplicated, and unrelated documented events are acknowledged
without financial side effects.

### Beneficiary bank verification and payouts

- `GET /api/v1/beneficiaries/banks` returns HePaid's NGN bank directory.
- `POST /api/v1/beneficiaries/resolve-account` returns the bank-confirmed
  account name.
- HePaid does not require reusable recipient records. The payout worker sends
  verified bank details directly to `POST /v1/transfers`.
- Every transfer uses the persisted payout-attempt idempotency key.
- Transfer webhook events are notifications only; the worker fetches
  `GET /v1/transfers/{reference}` before changing financial state.
- Successful transfer fees are recorded in a separate provider-fee expense
  journal. Failed transfers do not retain a fee expense. Reversals restore the
  transfer amount but retain the fee expense.

Run one bounded worker cycle or poll continuously:

```bash
python -m app.workers.payouts --once
python -m app.workers.payouts --poll-interval 5 --batch-size 20
```

Dispatch remains disabled unless `PAYOUT_LIVE_ENABLED=true` and
`PAYOUT_FUNDING_CONFIRMED=true`. Keep both false until HePaid production
access, balance-held settlement, funding evidence and operational controls
have been independently confirmed.

### HePaid operational constraints

- HePaid's production API is not deployed according to the supplied docs.
- The balance-held settlement model must be explicitly confirmed by HePaid
  before salary-account provisioning or payout dispatch is enabled.
- Virtual accounts and transfers are unavailable to direct-split organizations.
  PaySplit must use a balance-held settlement organization.
- The HePaid documentation index lists a transfer Get balances endpoint, but
  its full contract has not yet been reviewed or integrated. Do not infer
  provider balance or mark funding confirmed from the PaySplit ledger alone.
- Use HePaid statements or authenticated operational evidence to reconcile
  the Model A pooled-funding movement.
- Existing Paystack salary accounts are not automatically deactivated.
  Retire them with the provider before provisioning HePaid accounts; re-verify
  existing beneficiaries through HePaid before initiating their payouts.
- Keep `HEPAID_LIVE_API_AVAILABLE=false`, `PAYOUT_LIVE_ENABLED=false` and
  `PAYOUT_FUNDING_CONFIRMED=false` until all production prerequisites pass.

## Transactional authentication email worker

Registration verification and password-reset requests are written to the
transactional outbox in the same database transaction as their auth-token
records. Raw one-time tokens are encrypted at rest in the outbox; the auth
token table continues to store only token hashes.

Configure SMTP without committing credentials:

```env
SMTP_HOST=
SMTP_PORT=587
SMTP_USERNAME=
SMTP_PASSWORD=
SMTP_FROM_EMAIL=
SMTP_USE_STARTTLS=true
SMTP_TIMEOUT_SECONDS=10
FRONTEND_BASE_URL=https://your-application-domain
```

Run one bounded delivery cycle or a continuously supervised worker:

```bash
python -m app.workers.emails --once
python -m app.workers.emails --poll-interval 5 --batch-size 20
```

Delivery is at-least-once: a worker crash after SMTP accepts a message but
before the outbox completion commit can cause a duplicate email. The worker
uses a stable Message-ID to aid downstream deduplication. Configure SMTP
credentials through the deployment secret manager; never place them in Git.


## PRD success-metric reporting

Product lifecycle events are captured server-side in the same database
transaction as the underlying action. The event store excludes raw identity
numbers, account numbers, email addresses, authentication tokens and provider
payloads.

Apply the migration and generate a reporting-period baseline:

```bash
alembic upgrade head
python -m app.analytics.report \
  --start-date 2026-12-01 \
  --end-date 2026-12-31 \
  --retention-day 30
```

The report follows PRD v1.2 metric definitions and reports observed
numerators/denominators without inventing launch targets. Metrics that lack
authoritative source data are explicitly marked as partial or unavailable.
See `docs/PRD_SUCCESS_METRICS.md` for event sources, formulas and limitations.

## HePaid funding preflight

The HePaid API documentation supplied for this integration does not include
an organization balance endpoint. PaySplit cannot independently preflight
available provider balance through the documented API.

Before enabling live payouts, obtain authenticated HePaid balance/statement
evidence, reconcile the provider funding movement against the Model A clearing
accounts, and confirm balance-held settlement. Do not set
`PAYOUT_FUNDING_CONFIRMED=true` until that evidence has been reviewed and
recorded.


## Phase 3 and Phase 6 — Provider acceptance

The backend implementation and safety boundaries for HePaid salary collection and beneficiary payouts are documented in:

- `docs/PHASE_3_6_PROVIDER_ACCEPTANCE_RUNBOOK.md` — sandbox prerequisites, salary collection and payout acceptance matrices, reconciliation evidence and the salary-identification policy decision.
- `docs/PRD_V1_IMPLEMENTATION_AUDIT.md` — FR-01 to FR-33 traceability and current phase evidence.

## Phase 11 — Regulatory and production readiness

See `docs/PHASE_11_REGULATORY_PRODUCTION_READINESS.md` for the Nigerian regulatory-perimeter review, provider/partner evidence, custody and settlement controls, AML/CFT, privacy, operational ownership and production release gates.

These documents are readiness requirements, not a declaration of regulatory compliance or production approval. HePaid live API, balance-held settlement, payout dispatch and payout funding gates remain disabled until the required written approvals and evidence exist.
