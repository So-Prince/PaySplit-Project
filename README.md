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

Phase 7 adds a provider-neutral incoming-payment webhook boundary. It accepts
only the configured provider name and verifies an HMAC-SHA256 signature over
the exact raw request body using `PAYMENT_WEBHOOK_SECRET` and the
`X-PaySplit-Signature: sha256=<hex>` header.

The normalized event contract contains:
- `event_reference`: unique provider notification ID;
- `payment_reference`: stable provider payment ID (used to prevent double posting);
- `account_reference`: provider-issued PaySplit salary-account reference;
- `amount_minor` and `currency_code`;
- provider-confirmed settlement status and payment category.

Only a settled event explicitly categorized by the configured provider as
`salary`, matched to an active salary account, with matching currency and an
eligible account owner, can post a salary receipt. The journal debits the
provider-clearing platform account and credits the customer's salary ledger
account. Amounts are integer minor units (for NGN, kobo). Expected salary day
is not consulted and never triggers posting.

The API stores normalized metadata and a SHA-256 payload digest only. It does
not store raw webhook bodies, signatures, payer bank details, or secrets.
Duplicate event IDs and repeated payment references cannot create a second
journal receipt. Unsettled, non-salary, mismatched, and ineligible events do
not credit the customer's ledger; ambiguous cases are marked for review.

### Local webhook configuration

Set a long random secret in your local `.env` (never commit it):

```env
PAYMENT_WEBHOOK_PROVIDER=simulation
PAYMENT_WEBHOOK_SECRET=your-long-random-secret
```

The endpoint is:

```text
POST /api/v1/webhooks/payments/{provider_name}
X-PaySplit-Signature: sha256=<HMAC-SHA256 hex digest>
```

This is a generic development integration contract, not a production bank
integration. Before production, implement and test the selected provider's
official signature algorithm, event schema, account-reference semantics,
settlement finality, status lookup/reconciliation API, and operational
procedures. The simulation provider must not be used in production. Phase 7
posts confirmed salary receipts only; it does not execute split rules or
external transfers.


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



## Nigeria identity-provider integration (work in progress)

The integration branch includes a server-side Ninja verify-mode adapter for
BVN/NIN matching. Configure:

```env
NINJA_API_KEY=your_ninja_secret_key
NINJA_BASE_URL=https://api.sandbox.ninja.boucloud.io
KYC_LIVENESS_REQUIRED=true
```

The API accepts one selected identifier (BVN or NIN), sends it to Ninja over
HTTPS, and stores only the provider verdict and correlation reference. It
does not persist the raw identifier or registry data. An `accept` verdict
does not by itself unlock financial functionality while
`KYC_LIVENESS_REQUIRED=true`; the user remains at the liveness-required
stage. The liveness provider and completion workflow are not integrated yet.
The current matching request uses first and last name; date-of-birth matching
is not configured because the current PaySplit profile does not collect DOB.

Ninja sandbox mode is the default. Do not use a live key until the Ninja
business account, KYB, pricing and data-processing requirements are approved.

## Paystack salary-account integration (not production-ready)

PaySplit's approved Paystack business category is Financial Services. Paystack currently limits DVA availability to registered Nigerian or Ghanaian businesses that have completed its go-live process; this integration has not been approved for live DVA issuance.
Paystack therefore requires customer validation using a BVN and a bank
account linked to that BVN before DVA assignment. The provisioning endpoint
accepts these values only in the request body and requires explicit consent.
They are forwarded to Paystack and are not written to PaySplit database
records or application logs. The current adapter creates the Paystack customer
and submits the bank-account/BVN validation request. A verified
`customeridentification.success` event is then handled asynchronously and
triggers the separate DVA assignment request.

The customer-identification webhook intake is now implemented at
`POST /api/v1/webhooks/paystack/salary-account-identification`. It verifies the timestamped `paystack-signature` using the shared
HMAC-SHA512 verifier (with the legacy `x-paystack-signature` fallback),
accepts only the two customer-identification event types, correlates the
Paystack customer code to a provisioning request, and stores only a semantic event-identity digest plus minimal event metadata. Duplicate deliveries are idempotent. The event metadata and a PII-minimized
outbox message are committed atomically. Unmatched events are retained for
reconciliation.

The asynchronous assignment worker is implemented in
`app/workers/salary_accounts.py`. Run one bounded cycle with
`python -m app.workers.salary_accounts --once`, or poll with
`python -m app.workers.salary_accounts --poll-interval 5 --batch-size 20`.
It marks a provisioning request as requiring reconciliation before the
provider assignment POST. If the outcome is ambiguous or the process is
interrupted, the worker will not blindly repeat the assignment request.

The authenticated assignment webhook is implemented at
`POST /api/v1/webhooks/paystack/salary-account-assignment`. It handles
`dedicatedaccount.assign.success/failed`, validates the signed event and
assignment fields, encrypts the 10-digit account number with
`SALARY_ACCOUNT_ENCRYPTION_KEY` (Fernet), stores only the encrypted value and
last four digits, and activates the local salary account only after a valid
success event. Failed assignments mark the provisioning request failed.
Duplicate deliveries are idempotent.

Generate a Fernet key for the environment with:

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Set the resulting value as `SALARY_ACCOUNT_ENCRYPTION_KEY`. Keep it in the
deployment secret manager; do not commit it or share it in chat. Losing this
key makes previously encrypted account numbers unrecoverable.

The Paystack `charge.success` intake endpoint is implemented at
`POST /api/v1/webhooks/paystack/salary-account-charge`. It verifies the
webhook signature and queues only the transaction reference. The
`app/workers/paystack_salary_payments.py` worker then retrieves the
transaction from Paystack, validates its reference, NGN currency, dedicated
NUBAN channel, customer code, and receiver account number against the locally
encrypted DVA number.

Run one bounded verification cycle with
`python -m app.workers.paystack_salary_payments --once`, or poll with
`python -m app.workers.paystack_salary_payments --poll-interval 5 --batch-size 20`.

Verified credits are currently recorded as `pending` and `unknown`
classification. This is deliberate: a Paystack `charge.success` notification
does not prove that PaySplit's separate Model A merchant-funding movement has
settled, and Paystack does not classify the credit as salary. These events do
not post a salary ledger receipt and do not trigger split execution. A
settlement-reconciliation process and a compliant salary-classification
workflow must be completed before any credit can be allocated.

Do not set `SALARY_ACCOUNT_PROVIDER=paystack` in a shared or production
environment yet.

## Paystack payout outbox worker

The backend includes an executable worker for the durable payout outbox. It processes verified Paystack transfer notifications first, then attempts to dispatch eligible reserved payouts. Provider webhook payloads are not treated as settlement evidence: the worker retrieves the transfer from Paystack before applying a settlement, failure, or review outcome.

Configure the worker with the Paystack provider and secret key:

```env
PAYOUT_PROVIDER=paystack
PAYSTACK_SECRET_KEY=your_paystack_secret_key
PAYSTACK_WEBHOOK_SECRET=your_paystack_webhook_secret

# Keep live transfer dispatch disabled until the funding and settlement
# arrangement, fees, clearing and reconciliation have been operationally
# verified.
PAYOUT_LIVE_ENABLED=false
PAYOUT_FUNDING_CONFIRMED=false
```

Run one bounded processing cycle:

```bash
python -m app.workers.payouts --once
```

Run continuously, polling every five seconds with batches of up to 20 events per pipeline:

```bash
python -m app.workers.payouts --poll-interval 5 --batch-size 20
```

The worker accepts batch sizes from 1 to 100 and a poll interval of at least one second. It uses separate database sessions for provider-event reconciliation and transfer dispatch. SIGINT and SIGTERM request a graceful stop after the current cycle.

Important operational controls:

- The worker fails closed unless `PAYOUT_PROVIDER=paystack` and `PAYSTACK_SECRET_KEY` are configured.
- Provider-event reconciliation is read-only at the provider boundary and can run while live payout dispatch is disabled.
- Transfer dispatch independently requires `PAYOUT_LIVE_ENABLED=true`, `PAYOUT_FUNDING_CONFIRMED=true`, and both Paystack secrets. Starting the worker does not bypass these gates.
- An ambiguous transfer outcome remains subject to reconciliation; the worker does not blindly repeat a transfer POST.
- The worker does not schedule salary receipts or infer salary dates. Automatic split execution remains triggered by a confirmed salary receipt, as required by the PRD.
- Run the worker as a separately supervised backend process, not inside the FastAPI request lifecycle.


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

## Read-only Paystack payout preflight

Before any payout sandbox exercise, verify provider connectivity without
moving funds:

```bash
python -m app.workers.payout_preflight
```

This checks the Paystack bank directory and NGN balance endpoint only. It does
not initiate a transfer or prove settlement, fees, funding or reconciliation.
Existing live-dispatch gates remain unchanged.
