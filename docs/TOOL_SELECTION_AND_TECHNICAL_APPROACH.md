# PaySplit — Tool Selection and Technical Approach

## 1. Purpose and scope

This document records the technologies, development platforms, external sandboxes and architectural decisions used to build the PaySplit backend. It explains why each choice was made, the trade-offs involved and the controls required for a financial application.

PaySplit is a backend-only salary-allocation platform. A customer configures rules that allocate qualifying incoming salary credits across savings and beneficiary destinations. The backend supports onboarding, payment-provider integration, allocation, ledger accounting, payout orchestration, reconciliation, notifications and operational controls.

**Current status:** development and technical demonstration. This document is an engineering rationale, not evidence of provider acceptance, legal approval, regulatory compliance or production readiness. Live-money safety gates remain disabled.

## 2. Languages, frameworks and core infrastructure

| Tool / technology | Role | Why selected | Trade-offs / considerations |
|---|---|---|---|
| Python 3.12 | Primary backend language | Readable syntax and mature ecosystem for APIs, validation, automation and financial workflow testing | Dynamic typing requires disciplined schemas, type checking and tests; performance-sensitive work should be profiled |
| FastAPI | HTTP API framework | Typed request/response contracts, dependency injection, async support and automatic OpenAPI generation | Async code must be used consistently; blocking work must not be placed carelessly on the event loop |
| Pydantic and pydantic-settings | Validation and configuration | Explicit API schemas and typed environment configuration reduce malformed input and configuration errors | Validation is not authorization; business invariants belong in domain/service logic |
| PostgreSQL | Primary relational database | ACID transactions, constraints, indexes and locking suit financial records and concurrent workflows | Requires migrations, backups, monitoring, connection management and operational expertise |
| SQLAlchemy | ORM and database access | Mature Python ORM with transaction/session management and explicit SQL support | ORM abstractions do not remove the need to understand transaction boundaries and query performance |
| Alembic | Database schema migrations | Versioned, reviewable schema changes tied to application releases | Migrations must be tested against realistic database versions and deployed in a controlled order |
| pytest and HTTPX | Automated tests and API testing | Fixtures, parameterization and ASGI testing support repeatable regression coverage | Passing tests prove only covered scenarios; provider and production behavior need separate evidence |
| Git and GitHub | Version control and collaboration | Branch-based work, reviewable commits and traceability | A commit is not a deployment; release controls still matter |
| GitHub Actions | Continuous integration | Repeatable test, dependency-audit and OpenAPI-export workflows | CI does not prove live provider connectivity, settlement or production readiness |

### Why a modular monolith

The implementation uses a modular monolith: one FastAPI application with domain capabilities separated into modules and services, backed by PostgreSQL.

This is the preferred starting point because the product is evolving and its financial workflows require strong transactional consistency. One deployable application is simpler to test, operate and debug than distributed microservices. Internal module boundaries still allow future extraction if measured scaling, team ownership or independent deployment needs justify it.

Microservices, event streaming infrastructure and Kubernetes were not selected for the initial build because they would add operational complexity before there is evidence they are necessary.

## 3. Development environment and engineering tools

| Tool | Use | Rationale |
|---|---|---|
| Ubuntu Linux | Primary development operating system | Consistent Unix-like environment for Python, PostgreSQL, shell tooling and deployment workflows |
| Visual Studio Code | Code editor and debugging environment | Lightweight and extensible for Python, Git, terminal and test workflows |
| Linux terminal / Bash | Setup, migrations, workers and Git operations | Makes development and operational commands explicit and reproducible |
| Python virtual environment (venv) | Dependency isolation | Separates project dependencies from system Python packages |
| pip and requirements files | Dependency installation | Straightforward contributor and CI installation path; versions should be reviewed and locked |
| Postman | Manual API exploration | Allows import of the collection, environment variables and authenticated request sequences |
| OpenAPI / Swagger UI | API contract discovery | Machine-readable contract generated from actual FastAPI routes and schemas |

Local setup is documented in the repository README. The running API exposes interactive documentation at /docs and its OpenAPI document at /openapi.json. The repository also includes an OpenAPI export script, a Postman collection and an API exercise guide.

## 4. External providers and sandbox environments

### 4.1 HePaid — payment gateway

HePaid is the selected payment gateway for salary-account and beneficiary-payout integration. It is the sole active payment gateway in the current product design. Historical Paystack records may remain for audit or ledger history; Paystack is not an active fallback.

Provider-specific modules isolate HTTP details, authentication, request signing, response parsing and provider references from business logic.

The integration is designed around these controls:

- Every write operation uses an idempotency key.
- Incoming payment events are authenticated and deduplicated.
- An incoming payment is verified with the provider before a salary credit is posted to the ledger.
- Provider references are retained for reconciliation.
- Payouts follow a persisted lifecycle and are not blindly retried when the provider outcome is unknown.
- Amounts use integer minor units (kobo), not floating-point currency values.
- The collection worker fails closed unless balance-held settlement has been confirmed.

**Sandbox versus production:** HePaid's test environment is for contract and integration testing. Test credentials and test API hosts must not be mixed with production credentials or hosts. A test response is not proof that a real transfer settled. Provider-backed sandbox collection/payout acceptance, real funding evidence and production settlement validation are not claimed here.

Balance-held settlement, available-funds semantics, payout funding, transaction finality, fees, reversals and provider statements require written confirmation and controlled acceptance evidence before live operations.

### 4.2 Dojah — identity verification

Dojah EasyOnboard is the active identity-verification integration for Nigerian BVN/NIN hosted verification workflows. The backend creates hosted verification sessions using the configured Dojah BVN or NIN widget and correlates each session to the PaySplit customer.

The integration uses Dojah's hosted widget flow and a signed `kyc_widget` webhook. The backend verifies the HMAC-SHA256 signature against the exact raw request body before processing an event. The webhook correlation checks include the provider reference, customer reference, identity type and configured widget. A browser redirect is not treated as authoritative proof of approval.

Approval is deliberately gated: provider completion, the selected identity step, required selfie/liveness and configured verification steps must report successful statuses. An AML result is considered when supplied. Duplicate events and stale/out-of-order deliveries are guarded against so an old event cannot silently regress or reopen a final decision.

The design minimizes sensitive-data exposure: raw identity numbers, registry responses, selfie/video material and one-time hosted verification URLs should not be persisted in application records or logs. Verification state is correlated to the customer and provider event, and financial eligibility remains restricted until required outcomes are approved.

Dojah sandbox and production credentials, widget IDs and webhook secrets must remain separate. A sandbox result is not a live identity-verification approval. Live onboarding requires provider KYB, approved live widgets, consent and data-processing arrangements, and verified production webhook configuration.

## 5. Backend architecture and request lifecycle

1. **API layer:** FastAPI receives a request, validates its schema and applies authentication and authorization dependencies.
2. **Domain/service layer:** business services enforce onboarding, eligibility, allocation, payout and transaction rules.
3. **Persistence layer:** SQLAlchemy manages database access; PostgreSQL constraints and transactions protect durable state.
4. **Provider adapters:** HePaid and Ninja integrations isolate external API contracts and signature verification.
5. **Asynchronous processing:** durable outbox records allow bounded workers to process provider events, verify incoming payments, dispatch eligible payouts and send email.
6. **Ledger and reconciliation:** financial movements are recorded as balanced ledger entries; balances are derived from posted entries and provider outcomes are reconciled against durable references.
7. **Operational visibility:** audit records, read-only admin views, notifications and statements support controlled operations and customer transparency.

### Why a ledger instead of mutable wallet balances

A financial balance should be explainable from an auditable sequence of postings. PaySplit therefore uses double-entry ledger foundations and derives balances from posted ledger entries rather than treating a mutable balance field as the source of truth.

This supports reconciliation, traceability and detection of inconsistencies. Corrections should be represented by explicit compensating entries or reversal workflows, not silent edits to historical postings.

### Why an outbox and idempotency

External provider calls and local database transactions cannot be assumed to succeed atomically together. Durable outbox records preserve the intent to process work, while idempotency keys and provider references reduce duplicate effects when requests or workers are retried.

An unknown provider outcome must be reconciled using the original reference. Creating a new transfer because a response timed out can create duplicate financial movement.

## 6. Security, privacy and reliability choices

The implementation and runbooks emphasize:

- Authentication and role-based authorization for protected API and admin operations.
- Separate admin sessions, MFA and short-lived access tokens.
- Password and session lifecycle controls, rate limits and lockout behavior.
- Signed webhook verification over the raw request body, timestamp checks and event deduplication.
- Encryption for sensitive beneficiary/account data and strict avoidance of raw identity data in logs.
- Database-backed audit records and restricted administrative access.
- Dependency auditing and software bill of materials generation in CI.
- Explicit provider safety gates that default to disabled.
- Reconciliation and fail-closed behavior for uncertain financial states.

These are implementation foundations, not a security certification. Production still requires independent penetration testing, a full authorization review, secret-management and rotation procedures, database role separation, backup/restore exercises, monitoring and alert delivery, incident-response exercises and named operational ownership.

## 7. Testing and quality strategy

Testing is layered:

1. **Unit tests:** deterministic domain behavior such as allocation calculations, date handling, eligibility and state transitions.
2. **API tests:** authentication, authorization, schemas, endpoint behavior and error handling through the FastAPI application.
3. **Database-specific tests:** PostgreSQL behavior such as concurrency and locking against a dedicated disposable PostgreSQL test database.
4. **Provider contract tests:** request/response mapping, signatures, idempotency and error handling using controlled fixtures or provider sandbox evidence.
5. **Operational acceptance:** reconciliation, monitoring, backups, restore, incident procedures and controlled release behavior.

GitHub Actions runs automated tests and dependency checks. A separate workflow exports and validates the generated OpenAPI document. The Postman collection supports manual API exploration, but it has not been represented as a completed end-to-end test against a deployed live API.

A passing automated suite is evidence about scenarios covered by those tests. It does not establish that HePaid or Ninja enabled the required products, that external webhooks were delivered, that money settled, or that the system is production-ready.

## 8. Hosting approach under consideration

For a low-cost technical demonstration, the candidate architecture is:

- **Render** for hosting the FastAPI web service.
- **Neon PostgreSQL** for a managed PostgreSQL database.

This is a proposed demo hosting combination, not a deployed environment or production recommendation. A free web service may sleep when idle, causing cold starts; free-tier limits and service behavior can change. A managed database avoids relying on an ephemeral application filesystem for durable records.

Before demo deployment, the environment must be isolated from production, use synthetic test data only, keep all live financial gates disabled, and use sandbox or simulated provider behavior. CORS, trusted-proxy configuration, migrations, worker execution and secret handling must be reviewed for the target host.

No live deployment URL is claimed here. Production hosting requires a separate capacity, security, backup, monitoring, data-residency and operational review.

## 9. Alternatives considered

| Alternative | Why it was not selected for the initial implementation |
|---|---|
| Django / Django REST Framework | Strong option, especially where built-in admin and batteries-included structure are priorities. FastAPI was preferred for the typed API-first design and automatic OpenAPI contract. |
| Node.js / Express or NestJS | Capable backend choices. Python was retained to align the current codebase and implementation skills; a second backend language would add maintenance overhead. |
| Go | Strong concurrency and deployment characteristics. It was not selected because the existing implementation and delivery path are Python-based; a rewrite is not currently justified. |
| MongoDB | A document database can suit flexible document-centric workloads. PostgreSQL's relational constraints and transaction capabilities better fit the financial records, relationships and ledger workflows. |
| Microservices | Deferred until measured scaling, deployment or ownership requirements justify distributed-systems complexity. |
| Kubernetes | Not justified for the current development/demo stage; a simpler managed application host is easier to operate. |
| Redis as financial source of truth | Not appropriate for durable financial accounting. Caches or queues may be added for measured needs, but PostgreSQL and the ledger remain authoritative. |

## 10. Known limitations and decisions still requiring evidence

- A verified incoming virtual-account credit does not, by itself, prove that the payer is the customer's employer or that the credit is payroll. The initial salary-classification policy must be approved. Until then, unclassified credits should not automatically trigger salary splitting.
- Provider-backed sandbox acceptance for collection and payouts remains outstanding.
- Balance-held settlement and payout funding semantics require written HePaid confirmation.
- Dojah production KYB, production widget approval and production webhook configuration remain outstanding.
- Real email delivery, deployed API behavior and a recorded end-to-end demonstration require separate acceptance.
- Nigerian regulatory perimeter, custody/funds-flow responsibilities, AML/CFT, consumer disclosures, privacy and data-protection obligations require qualified legal/compliance review based on the actual operating model.
- Production security, performance, disaster recovery and operational readiness have not been certified.

## 11. Repository references

- README.md — setup and project overview.
- docs/PRD_V1_IMPLEMENTATION_AUDIT.md — requirements traceability and phase status.
- docs/API_EXERCISE_GUIDE.md — OpenAPI export and Postman usage.
- docs/PHASE_2_DOJAH_KYC_SETUP.md — Dojah setup and hosted verification.
- docs/PHASE_3_6_PROVIDER_ACCEPTANCE_RUNBOOK.md — HePaid collection and payout acceptance.
- docs/PHASE_9_PRODUCTION_SECURITY_RUNBOOK.md — security controls and outstanding prerequisites.
- docs/PHASE_11_REGULATORY_PRODUCTION_READINESS.md — regulatory and production release gates.

## 12. Summary

The selected stack prioritizes delivery speed without abandoning the properties required by a financial backend: explicit validation, transactional persistence, auditable accounting, idempotent provider workflows, reconciliation and controlled operations. Python, FastAPI and PostgreSQL provide a maintainable foundation; HePaid and Dojah are isolated as external provider integrations; GitHub Actions, pytest, OpenAPI and Postman support repeatable development and API verification.

The architecture is suitable for continued development and a carefully isolated technical demonstration. It must not be described as ready to process real customer funds until provider acceptance, legal/compliance review, independent security validation and production operational controls have been completed.
