# Phase 9 — Security, Privacy and Performance Audit

**Status:** In progress — source review and baseline controls only  
**Review date:** 2026-12-10  
**Scope:** PaySplit backend on `feature/hepaid-provider-integration`  
**Not performed:** penetration testing, external vulnerability scanning, production configuration review, load testing, or provider production validation.

## Controls reviewed

| Area | Evidence in repository | Assessment |
|---|---|---|
| Authentication tokens | Signed access JWTs with required claims and explicit access-token type; shared database-backed limits on customer auth and recovery routes | Implemented foundation; production key lifecycle and revocation strategy still require operational review. |
| Password storage | Recommended pwdlib password hasher | Implementation present; no independent password-policy or credential-stuffing assessment completed. |
| Admin authentication | Separate admin identity/session/RBAC, TOTP, refresh rotation/reuse detection, lockout, audit logging | Implemented foundation; production operational controls remain incomplete. |
| Financial data ownership | User-scoped transaction, receipt, wallet, statement and notification queries | Automated ownership regression tests exist; requires broader authorization review. |
| Statements | Posted-ledger-only calculation, bounded 366-day period and 10,000-row cap, private/no-store PDF responses | Automated correctness and ownership tests exist. |
| CSV exports | Formula-prefix sanitization and user-scoped transaction selection | Regression coverage exists for formula injection and ownership. |
| Notifications | Per-user records, deduplication key and bounded inbox pagination | Idempotency and cross-user access tests exist. |
| Email outbox | Encrypted one-time tokens, retry handling, token removal after successful delivery, redacted/bounded SMTP diagnostics | Code and unit tests exist; no real SMTP delivery evidence supplied. |
| Reconciliation | Statement matching and discrepancy detection; tests prove identical replay is safe and no journal/ledger mutation occurs | Controlled test fixtures only; no genuine HePaid settlement statement reconciled. |
| Provider safety | Live API, balance-held settlement and payout gates default false and validate required conditions | Must remain disabled until independently evidenced and approved. |

## Shared database-backed rate limiting added

Customer auth endpoints use fixed-window quotas stored in `rate_limit_buckets`. Atomic PostgreSQL/SQLite UPSERTs make the counter shared across application workers. The current IP policy is 5 registrations/hour, 10 login attempts/minute, 10 email verifications/minute, 30 refreshes/minute, 5 password-recovery requests/hour, and 10 password-reset attempts/minute per observed client IP and route policy. Login additionally enforces account-scoped limits independent of source IP. The IP comes from the direct ASGI client connection; deployments behind a reverse proxy must configure `TRUSTED_PROXY_CIDRS` and verify edge-header sanitization before relying on end-user IP attribution. Forwarded headers are ignored unless the direct peer is explicitly trusted. Expired buckets are removed by the bounded rate-limit cleanup worker (default 500 rows per pass, five-minute polling); deployment must run and monitor this worker.

## Rate-limit bucket cleanup worker added

The cleanup worker deletes only rows whose expires_at is less than or equal to the current Unix timestamp. Each pass is bounded to at most 10,000 rows (default 500), ordered by expiry and key hash, and committed as one transaction. Multiple instances can safely run; the operation is idempotent. Run once with `python -m app.workers.rate_limit_cleanup --once`, or supervise the default polling mode with `python -m app.workers.rate_limit_cleanup --poll-interval 300 --batch-size 500`. The deployment must provide process supervision, alerting and evidence that cleanup is running; no scheduler is provisioned by this repository change.

## Baseline response security headers added

The API now applies these headers to successful and error responses:

- `X-Content-Type-Options: nosniff`
- `X-Frame-Options: DENY`
- `Referrer-Policy: no-referrer`
- `Permissions-Policy: camera=(), microphone=(), geolocation=()`
- `Cross-Origin-Resource-Policy: same-origin`

HSTS is added only when `APP_ENV` is `production` or `prod`. The API currently serves JSON/PDF/CSV rather than an HTML application; a Content Security Policy should be designed with the eventual frontend's actual origin and asset requirements rather than guessed here.

## Outstanding security and privacy work

1. **Rate limiting and abuse controls:** a shared database-backed fixed-window limiter now protects customer registration, login, refresh, email verification and password recovery. PostgreSQL and SQLite use atomic UPSERT/RETURNING; keys are HMAC-SHA256 digests and the limiter fails closed if its database is unavailable. Initial tests cover threshold behavior, window reset and policy/client isolation. Customer and administrator login/refresh routes are covered. All administrator API routes, including read-only operational and audit endpoints, also have a shared 120-request/minute IP quota. Customer login also has a 10-attempt/15-minute per-account quota, and administrator login has a 5-attempt/5-minute per-account quota; these use HMAC-digested normalized account identifiers and apply across source IPs. Sensitive customer reads, broader abuse telemetry and deployment monitoring of the cleanup worker remain outstanding. Failed administrator logins are now audited even when the submitted account does not exist; the event deliberately excludes the submitted email. Trusted-proxy IP resolution is now implemented with an explicit TRUSTED_PROXY_CIDRS allowlist (comma-separated CIDRs in deployment configuration; empty by default); production deployment still needs its actual proxy CIDRs and edge-header sanitization verified. The forwarded client IP is ignored unless the direct ASGI peer belongs to an explicitly configured TRUSTED_PROXY_CIDRS network. When trusted, the forwarded chain is parsed as IP addresses and walked right-to-left; malformed input falls back to the direct peer. The edge proxy must overwrite client-supplied X-Forwarded-For.
2. **Production secrets:** use a managed secret store, rotation procedures and least-privilege access for JWT, database, HePaid, SMTP, encryption and admin MFA keys. Do not commit secrets or place production values in example files.
3. **Database access:** separate runtime, migration and audit-retention/export database roles. ORM protections and triggers do not prevent a database owner/superuser from modifying audit records.
4. **Admin controls:** complete MFA recovery, security alerts, maker/checker controls, and operational audit retention/export before production use. An optional ADMIN_ALLOWED_CIDRS allowlist now protects every administrator route, including login; production must configure and verify its approved office/VPN egress CIDRs before relying on it.
5. **Authorization review:** expand cross-user tests to every resource family and inspect object-level authorization on all mutation and export endpoints.
6. **Privacy review:** define retention/deletion schedules, data-subject request handling, log redaction standards, and vendor data-processing controls.
7. **Dependency and supply-chain review:** the dependency-security workflow now resolves a pinned, hash-checked lock from `requirements.txt`, runs `pip-audit --strict` against that resolved set, generates a CycloneDX SBOM, and uploads the lock/SBOM as a 90-day CI artifact. This is run-specific supply-chain evidence, not a committed lockfile or a unified locked release build. Review and retain the artifact with each release candidate, establish a patch cadence, and remediate or formally risk-accept findings before production.
8. **Operational security:** a production security operations runbook now defines PostgreSQL role separation, secret lifecycle, administrator network controls, audit operations, monitoring/incident-response expectations, backup/restore evidence, privacy approvals, and performance-test protocol. These are deployment procedures, not completed production configuration. Centralized security monitoring, alert delivery, backup/restore drills, incident-response exercise and production configuration verification remain external tasks.
9. **Performance:** the runbook defines a representative PostgreSQL load-test protocol and required latency/error/database/worker metrics. No representative load test, query-plan/index review, or latency/error-rate baseline has yet been supplied. Unit tests and a single concurrency regression do not establish production capacity.

## Additional repository controls added during Phase 9

- Every administrator route now has a shared database-backed IP quota of 120 requests per minute, including read-only operations and audit-log access. Forwarded client IPs are honored only from configured trusted proxy CIDRs; malformed or untrusted forwarding headers fall back to the direct ASGI peer. The stricter login/refresh and account-scoped quotas remain in place. A regression test verifies that the router-wide limit applies to unauthenticated probing as well as authenticated reads.
- `.github/workflows/dependency-security.yml` runs `pip-audit --strict -r requirements.txt` on every push and pull request, weekly, and by manual dispatch. The initial scan identified vulnerable `cryptography` 46.0.7; the minimum requirement was raised to 50.0.0, and CI run 48607952989 reported no known vulnerabilities. This is automated vulnerability scanning of the declared dependency ranges; it is not a pinned lockfile, SBOM, or a substitute for reviewing and remediating future findings.
- Unknown-account administrator login failures are recorded in the append-only admin audit stream with a null admin identity and a non-identifying `account_match=false` marker; the attempted email is not persisted.
- The optional `ADMIN_ALLOWED_CIDRS` network allowlist is applied at the administrator router boundary, including authentication routes. Empty configuration preserves current network accessibility; production operators must explicitly configure approved CIDRs and verify proxy handling.

## Performance and concurrency evidence

The PostgreSQL concurrency regression synchronizes two independent sessions after both initial split-execution lookups find no existing row, then exercises the salary-account row lock. It validates the tested same-receipt/same-idempotency-key case. It is not a stress test and does not cover every race combination or establish throughput/latency capacity.

## Exit criteria

Phase 9 must remain **in progress** until the outstanding controls above are implemented or explicitly risk-accepted, security tests pass, production configuration is reviewed, and performance/load evidence is recorded. No penetration-test or production-security certification claim is made by this document.


## Production operations runbook

See [PHASE_9_PRODUCTION_SECURITY_RUNBOOK.md](PHASE_9_PRODUCTION_SECURITY_RUNBOOK.md) for the deployment procedure and evidence checklist. It deliberately distinguishes SQL role templates and operating procedures from infrastructure changes that cannot safely be made through repository commits alone.

## Final Phase 9 status

Repository-level controls implemented during this phase include API security headers; shared database-backed rate limiting and bounded cleanup; trusted-proxy resolution and optional administrator CIDR restriction; administrator login telemetry; admin API-wide throttling; automated dependency vulnerability scanning; run-specific pinned/hash-checked dependency lock and CycloneDX SBOM generation; and a production security operations runbook.

**Phase 9 is not certified complete.** MFA recovery, centralized alert delivery, maker/checker controls, comprehensive authorization review, approved privacy/retention policy, production database role separation, managed-secret rotation evidence, backup/restore and incident-response exercises, independent penetration testing, and representative performance testing still require implementation decisions, infrastructure access, policy approval, or independent evidence. The repository runbook assigns those outstanding activities. Do not enable live payment/payout gates as part of Phase 9.
