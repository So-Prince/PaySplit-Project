# PaySplit v1 administrator and operations security design

**Status:** Design baseline only. No administrator endpoints or privileges are enabled by this document.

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