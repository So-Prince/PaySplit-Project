# PaySplit v1 administrator and operations security design

**Status:** Backend foundation implemented on the feature branch; not production-approved. No frontend is in scope.

## Security boundary

Customer authentication and administrator authentication must be separate security domains. An administrator must never be created by setting a public customer profile field or by trusting a client-supplied role claim.

## Required identity controls

- Provision administrator identities through an out-of-band, audited process.
- Require verified corporate email and MFA before access is granted.
- Use short-lived administrator access tokens and revocable sessions.
- Apply step-up authentication for sensitive operations.
- Deny access by default; customer tokens must never satisfy administrator dependencies.
- Do not expose administrator registration publicly.

## Role model

Start with narrowly scoped roles, subject to product/security approval:

| Role | Permitted access |
|---|---|
| Support read-only | Masked customer profile, onboarding state, transaction status and support timeline |
| Operations | Reconciliation exceptions, provider transfer states, payout queue and operational retry/review controls |
| Compliance | KYC review state, restricted transaction flags and audit evidence |
| Finance | Aggregate financial reports, ledger/reconciliation views and settlement close evidence |
| Super administrator | User/role provisioning and emergency access administration; no routine payment execution |

No role should be able to read full bank account numbers, authentication tokens, secrets, or raw KYC document payloads by default.

## Authorization rules

- Enforce role and action authorization on the server for every route and object.
- Scope all customer detail access to an explicit operational purpose and record the purpose code.
- Mask PII in list and detail responses.
- Require pagination, bounded date ranges and export limits.
- Prevent mass enumeration and bulk export unless a separately approved permission is present.
- Do not use customer endpoints as administrator endpoints.
- Do not allow an administrator to impersonate a customer for payment execution.

## Audit trail

Every privileged read or write must record:
- administrator identity and active role;
- action and target resource;
- purpose/reason code;
- timestamp and request/correlation ID;
- outcome and relevant before/after state for writes.

Never record passwords, access tokens, full account numbers, secrets or raw KYC payloads in the audit record. Audit records must be append-only to ordinary application roles and have a documented retention policy.

## Salary pay-in test controls

- No admin pay-in endpoint until HePaid confirms a dedicated test/sandbox capability and the test account boundary in writing.
- Test pay-ins must use a dedicated provider test account and explicit environment guard.
- The flow must call the same provider verification and incoming-payment processing path as ordinary pay-ins.
- Never create a posted salary journal entry directly from an admin request.
- Never allow a test pay-in to credit a real customer's production salary ledger.
- Require idempotency, provider reference uniqueness, immutable audit evidence and a visible TEST designation.
- Keep all live collection and payout feature flags disabled unless separately approved.

## Implementation sequence

1. Confirm administrator identity source, MFA method, roles and access approval owner.
2. Add dedicated admin identity/session tables and migration; do not extend customer self-registration.
3. Add server-side administrator dependencies and deny-by-default RBAC tests.
4. Add append-only admin audit model/service and tests.
5. Implement read-only operational views with masked data and pagination.
6. Add reviewed exception workflows with explicit maker/checker separation.
7. Add provider test pay-in only after HePaid sandbox confirmation and isolated-account testing.
8. Build the admin frontend against these restricted APIs.
9. Complete threat modelling and independent security review before production enablement.

## Release blockers

This design does not establish legal authority, provider capability, or production readiness. Role ownership, MFA, data retention, admin UI repository, and HePaid sandbox pay-in capability remain to be confirmed.

## Backend implementation status — 2026-12-10

Implemented in the backend:
- Separate `admin_users`, `admin_sessions` and `admin_audit_logs` persistence models and Alembic migration.
- No public administrator registration endpoint. Provisioning is performed through `python -m scripts.create_admin` after migration.
- Password plus TOTP MFA login; TOTP secrets are encrypted at rest. Production requires a dedicated `ADMIN_MFA_ENCRYPTION_KEY`.
- Rotating, hashed refresh tokens; reuse of a rotated token revokes its administrator session family.
- TOTP counter replay prevention, five-failure/15-minute per-account lockout, ten-minute access JWTs and revocable eight-hour server-side sessions.
- Customer access tokens cannot satisfy administrator authentication.
- Server-side role checks for aggregate operational overview, restricted paginated audit-log reads, a read-only payout queue, and read-only provider reconciliation exceptions.
- Audit ORM update/delete prevention and PostgreSQL trigger protection against UPDATE/DELETE using the application's normal DB role.

## Limitations and production gates

- The per-account lockout is not a substitute for edge/API rate limiting, bot protection, alerting or distributed abuse controls.
- The PostgreSQL trigger does not protect against a database owner/superuser. Production DB roles and audit export/retention must be separately configured.
- Failed attempts for unknown email addresses are not persisted; upstream IP/device rate limiting is still required.
- The payout queue exposes only transfer reference, provider, amount, currency, status, failure code and timestamp; it does not expose customer IDs, beneficiary names, bank details or account numbers. Reconciliation exceptions expose statement/entry references, amount, currency and discrepancy status only.
- No individual customer profile, KYC document, beneficiary/destination detail, split-rule mutation, payment action, payout retry, or pay-in control is exposed by the current admin API.
- Operational overview is aggregate-only; payout and reconciliation views are read-only. Customer support case access, individual salary transaction detail, beneficiary/destination and split-rule inspection, compliance case management, finance close and maker/checker workflows are not yet implemented.
- No live admin identities should be provisioned until deployment secrets, database migration, access ownership, security monitoring and incident procedures are approved.
- No administrator UI or frontend code is being built as part of this roadmap.


### Administrator MFA key management

Generate a Fernet key in a trusted environment:

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Store the resulting value as `ADMIN_MFA_ENCRYPTION_KEY` in the deployment secret manager. Do not commit it, place it in `.env.example`, or send it in chat. Preserve the key across deployments and backups. Rotating it requires a controlled re-encryption procedure for every stored administrator MFA secret; replacing it without re-encryption will prevent existing administrators from authenticating.

In production, the administrator MFA encryption service fails closed if this dedicated key is absent. Development may derive a domain-separated key from `SECRET_KEY`; that fallback is not the production key-management strategy.


## Automated verification

GitHub Actions run `48588755033` completed successfully on commit `a769ec44`: PostgreSQL migration application succeeded and the complete test suite reported 420 passed, 9 skipped and 6 warnings. A subsequent fail-closed response adjustment for missing production MFA encryption configuration is being verified separately. This CI result is not a penetration test, external security audit, production deployment approval or provider certification.
