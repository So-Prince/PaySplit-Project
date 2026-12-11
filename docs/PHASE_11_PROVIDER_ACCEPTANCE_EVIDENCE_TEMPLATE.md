# PaySplit — Provider Acceptance Evidence Template

**Scope:** evidence for HePaid collection/payout and Ninja identity verification. Complete separately for each provider, environment, capability and test case.

Never include API keys, webhook secrets, private credentials, full BVN/NIN, selfie/video, full bank-account numbers, customer PII or unredacted provider payloads.

## 1. Test identity

| Field | Value |
|---|---|
| Provider | HePaid / Ninja |
| Capability | Virtual account / incoming credit / transfer / bank resolution / NIN / BVN / liveness |
| Environment | Sandbox / production |
| PaySplit release commit | |
| Test date/time and timezone | |
| Test owner | |
| Independent reviewer | |
| Provider support case/reference | |
| Provider account reference (non-secret) | |
| Approved preconditions | |

## 2. Contract and configuration evidence

| Requirement | Evidence reference | Provider-confirmed? | Reviewer/date |
|---|---|---|---|
| Product enabled for PaySplit organisation | | No | |
| Environment and base URL confirmed | | No | |
| API authentication method and key scope | Restricted secret-manager reference only | No | |
| Webhook registration and delivery semantics | | No | |
| Signature algorithm and verification test | | No | |
| Idempotency and replay semantics | | No | |
| Transaction finality/status definitions | | No | |
| Limits, fees and currency coverage | | No | |
| Settlement/available-funds semantics (HePaid) | | No | |
| Balance-held model confirmation (HePaid) | | No | |
| Statements and reconciliation data (HePaid) | | No | |
| Liveness and verification outcome semantics (Ninja) | | No | |
| Data processing, retention and subprocessors | | No | |
| Support SLA and incident escalation | | No | |

## 3. Test-case result

| Field | Value |
|---|---|
| Test-case ID | |
| Scenario | |
| Preconditions | |
| Synthetic test data reference | |
| Expected result | |
| Observed result | |
| PaySplit correlation ID | |
| Provider reference/event ID (non-secret) | |
| Ledger journal reference, if applicable | |
| Duplicate/replay outcome | |
| Defect/exception ID | |
| Result | NOT_RUN / PASS / FAIL / BLOCKED |
| Restricted evidence reference | |
| Reviewer and date | |

## 4. HePaid collection checks

For each incoming-credit test, verify:
- Signed webhook accepted only after timestamp/signature checks.
- Exact provider transaction fetched and independently verified.
- Reference, amount, currency, source and final status match.
- Duplicate event IDs and duplicate payment references cannot create a second receipt.
- Pending, unknown, malformed, mismatched and unsupported outcomes do not post salary funds or trigger a split.
- Resulting journal balances and matches provider evidence.
- Salary classification policy is approved before automatic splitting of ambiguous credits.

A verified VirtualAccount source confirms the incoming rail; it does not independently prove employer/payroll origin.

## 5. HePaid payout checks

For each payout test, verify:
- Bank and account details resolved by HePaid; exact provider-resolved name retained.
- Beneficiary details immutable in the payout reservation snapshot.
- Durable attempt exists before dispatch.
- Idempotency and original-reference reconciliation prevent blind retries after unknown outcomes.
- Pending/processing is not treated as success.
- Succeeded, failed and reversed outcomes produce documented ledger and fee treatment exactly once.
- Funding and settlement evidence supports the transfer.
- No real customer funds used without a separately authorised production procedure.

## 6. Ninja KYC checks

For each KYC/liveness test, verify:
- Correct provider environment and approved flow ID used.
- NIN and BVN flows are distinct where required.
- Hosted-link creation is authenticated and linked to the correct user and verification attempt.
- Webhook signature and event correlation are validated.
- Browser redirects are not treated as authoritative verification results.
- Pending, review, mismatch, not-found, underage, face-mismatch and liveness-failure outcomes map safely.
- Financial eligibility remains restricted until all mandatory identity and liveness stages are approved.
- No raw identity number, selfie/video or one-time hosted URL is retained in ordinary logs or evidence.

## 7. Sign-off

| Role | Name | Decision | Date | Evidence reference |
|---|---|---|---|---|
| Provider representative | | | | |
| PaySplit engineering | | | | |
| Finance/operations | | | | |
| Compliance/privacy | | | | |
| Independent reviewer | | | | |

**Acceptance rule:** mocked HTTP tests, dashboard screenshots, API pings or webhook receipts alone do not prove provider-backed financial acceptance or settlement finality. Retain complete test outcomes and independent evidence.
