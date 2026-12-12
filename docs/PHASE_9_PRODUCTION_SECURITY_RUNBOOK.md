# Phase 9 — Production Security Operations Runbook

**Purpose:** provide deployment owners with the operational work needed to turn repository controls into verified production controls. This document is a runbook/template, not evidence that production infrastructure has been configured.

## 1. Deployment identity and PostgreSQL privilege separation

Do not use the database owner, migration identity, or PostgreSQL superuser as the application's runtime credential.

Recommended identities:

- **Schema/migration owner:** used only by a controlled release job to run Alembic migrations. It owns schema objects and is not available to the API process.
- **Runtime role:** used by the API and workers. It receives only the table/sequence privileges required by application operations. It must not own tables or schemas.
- **Audit export role:** read-only access to approved audit data for a separately controlled export/retention process. It must not be used by the API.
- **Backup operator:** separate infrastructure identity with backup/restore permissions; credentials are held by the platform secret manager.

Illustrative PostgreSQL setup (adapt names, password delivery, schema, and grants to the target environment; do not paste passwords into shell history):

```sql
-- Execute as a database administrator in the target PaySplit database.
CREATE ROLE paysplit_migrator LOGIN;
CREATE ROLE paysplit_runtime LOGIN;
CREATE ROLE paysplit_audit_reader LOGIN;

REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT CONNECT ON DATABASE paysplit TO paysplit_migrator, paysplit_runtime, paysplit_audit_reader;

-- The migration identity owns the application schema.
ALTER SCHEMA public OWNER TO paysplit_migrator;
GRANT USAGE ON SCHEMA public TO paysplit_runtime, paysplit_audit_reader;

-- Run migrations as paysplit_migrator. After each migration, grant the
-- runtime role access to the application's non-audit tables and sequences.
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO paysplit_runtime;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO paysplit_runtime;

-- Audit rows are append-only from the runtime identity.
REVOKE UPDATE, DELETE, TRUNCATE ON TABLE admin_audit_logs FROM paysplit_runtime;
GRANT SELECT, INSERT ON TABLE admin_audit_logs TO paysplit_runtime;
GRANT SELECT ON TABLE admin_audit_logs TO paysplit_audit_reader;

-- Apply default privileges for future tables created by the migration owner.
ALTER DEFAULT PRIVILEGES FOR ROLE paysplit_migrator IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO paysplit_runtime;
ALTER DEFAULT PRIVILEGES FOR ROLE paysplit_migrator IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO paysplit_runtime;
```

**Important:** default privileges above apply to future tables and therefore require a post-migration privilege step that revokes UPDATE/DELETE/TRUNCATE on `admin_audit_logs` whenever the table is created or recreated. Review grants against every model/table before production; the broad illustrative runtime grant is not least-privilege by itself. The migration role must own objects for default privileges to apply. The audit reader must not receive write privileges. Confirm that the runtime identity cannot alter audit rows, create objects, change roles, or run migrations. PostgreSQL owners/superusers remain capable of overriding ordinary table protections; restrict and monitor those identities separately.

Before rollout, test grants using actual application operations and negative tests as the runtime role. Record the database name, role names, grant review, reviewer, date, and evidence location without recording credentials.

## 2. Secrets and key lifecycle

Store production secrets in a managed secret store. Restrict retrieval to the service identity that needs each secret. Keep distinct keys for JWT signing, database access, Monnify Sandbox API/secret and webhook, salary-account encryption, admin MFA encryption, and rate-limit HMAC derivation.

Required operational controls:

- Document an owner, purpose, rotation cadence, emergency rotation procedure, and recovery contact for each key.
- Preserve encryption keys across deployments; do not regenerate them during routine deploys.
- Test rotation and rollback in a non-production environment before production.
- Rotate exposed credentials immediately and invalidate/revoke affected sessions or provider credentials as applicable.
- Do not place secret values in CI logs, issue comments, support tickets, screenshots, or repository variables with broader access than required.
- Production admin MFA encryption must use a dedicated `ADMIN_MFA_ENCRYPTION_KEY`; the development fallback is not acceptable in production.

## 3. Administrator access and audit operations

Before enabling administrator access in production:

1. Configure `ADMIN_ALLOWED_CIDRS` with approved office/VPN egress ranges and verify the actual source IP seen by the application.
2. Configure `TRUSTED_PROXY_CIDRS` only for known reverse proxies. Ensure the edge proxy overwrites client-supplied `X-Forwarded-For`.
3. Verify that an unapproved network receives 403 and an approved network can reach the login endpoint.
4. Provision administrators out of band. Use individual accounts, least-privilege roles, TOTP enrollment, and a controlled credential handover.
5. Test lockout, token refresh rotation/reuse detection, logout revocation, and audit event creation.
6. Define an approved MFA recovery method before relying on admin access for business-critical operations. No self-service recovery should be enabled without one-time recovery credentials, atomic consumption, re-enrollment, and audit evidence.
7. Review administrator audit records daily during initial operation and at a formally approved cadence thereafter. Export them to a separately controlled, immutable retention destination.

Do not use shared administrator accounts. Remove access promptly when a staff member changes role or leaves.

## 4. Security monitoring and incident response

The application writes administrator security actions to its audit stream, but this alone is not centralized monitoring or alert delivery. The deployment must collect structured application, reverse-proxy, database, worker, and provider-webhook operational events in a restricted log platform.

Alert on at least:

- repeated customer or administrator authentication failures and lockouts;
- administrator access denied by the network allowlist;
- unexpected administrator role/session changes;
- repeated rate-limit backend failures or sustained 429/503 spikes;
- webhook signature failures, replay/deduplication anomalies, and provider reconciliation exceptions;
- payout state transitions that are inconsistent with provider evidence;
- worker backlog, repeated retries, dead-letter events, and cleanup worker inactivity;
- database connection saturation, backup failure, and restore failure.

Logs and alert payloads must exclude passwords, TOTP/recovery codes, access/refresh tokens, API keys, full bank account numbers, BVN/NIN, and unnecessary customer data. Use stable internal correlation IDs where needed. Restrict log access and define retention with the privacy/compliance owner.

Incident procedure: acknowledge and assign an incident commander; preserve relevant logs and audit evidence; contain compromised identities/keys; disable affected integrations or payout capability using approved controls; reconcile financial state against provider evidence before corrective entries; assess notification/reporting duties with counsel/compliance; restore from verified backups; document root cause and corrective actions. Never repair ledger state by editing historical journal entries.

## 5. Privacy and retention decisions

No fixed retention duration is prescribed here. Retention periods must be approved by the organization's Nigerian privacy/compliance counsel and any applicable financial-sector obligations before automated deletion is implemented.

Create and approve a data inventory covering at least:

- account identity and contact details;
- KYC/identity-verification references and provider responses;
- beneficiary and bank-account information;
- salary account, incoming payment and transaction records;
- wallet, split-rule, ledger and reconciliation records;
- notifications, email outbox events and delivery diagnostics;
- administrator identity, sessions and audit events;
- security, access, rate-limit and operational logs;
- backups, exports, support tickets and vendor-held copies.

For each category, document purpose, lawful basis, system of record, access roles, processors/vendors, data location, retention trigger, approved retention duration, deletion/anonymization method, legal-hold exception, subject-request workflow, and accountable owner.

Do not delete or anonymize financial ledger/audit evidence merely because a user closes an account. Establish a controlled subject-request process that identifies data that can be erased, data that must be retained, and data that can be minimized or pseudonymized. Verify deletion propagation to exports, vendors and backups according to the approved policy. Record approvals and test evidence.

## 6. Dependency and software supply-chain evidence

The dependency-security workflow resolves the declared dependency ranges into a pinned, hash-checked lock for that workflow run, audits the resolved set, generates a CycloneDX SBOM, and uploads both as a 90-day CI artifact. The artifact is evidence for that specific run, not a permanently committed lockfile.

For each release candidate:

- review the lock artifact and SBOM for unexpected packages, licenses and transitive dependencies;
- retain the evidence with the release record for the organization's approved period;
- remediate or formally risk-accept every vulnerability with an owner and expiry date;
- rebuild the lock and SBOM after dependency changes;
- use the same resolved lock to install the release candidate in a controlled build pipeline before claiming build reproducibility.

The test workflow currently installs from `requirements.txt`; the supply-chain workflow provides a resolved snapshot but is not yet a unified locked release build.

## 7. Performance and resilience evidence protocol

No throughput, latency or availability threshold is assumed by this repository. Product and operations owners must define service-level objectives before testing.

Run tests against an isolated PostgreSQL environment with production-like indexes, connection-pool settings, and representative anonymized data. Never use live customer or provider accounts for load tests.

Measure and retain:

- request throughput and p50/p95/p99 latency by endpoint;
- 4xx/5xx rates, timeouts, retries and saturation;
- database CPU, memory, active connections, lock waits, slow queries and query plans;
- queue depth, worker processing rate, retry counts and oldest-message age;
- split execution idempotency and ledger invariants under concurrent load;
- recovery after database/network interruption and worker restart.

Test normal, peak, burst, sustained, and failure/recovery profiles. Confirm that rate limiting, database pool sizing, worker concurrency and provider timeouts behave as expected. Review indexes using actual query plans; do not add indexes solely by guesswork. Record environment, dataset scale, scripts, run date, metrics, bottlenecks, corrective actions, and sign-off. A single concurrency regression is not a capacity test.

## 8. Mandatory external sign-offs before Phase 9 exit

- Independent application penetration test and remediation retest.
- Production infrastructure, proxy, secret-store, database-role and backup/restore review.
- Approved privacy/data-retention policy and vendor-processing review.
- Security monitoring and incident-response exercise.
- Representative PostgreSQL performance/load test against approved service objectives.
- Dependency lock/SBOM review attached to a release candidate.
- Payment-provider production and settlement evidence remains a separate provider-readiness gate; Phase 9 does not authorize live payment or payout activation.

Until these records exist, Phase 9 must remain marked **in progress / externally gated**, not passed or production-certified.
