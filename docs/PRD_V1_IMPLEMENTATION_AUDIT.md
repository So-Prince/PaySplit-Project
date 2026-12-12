# PaySplit v1.2 — 11-Phase Implementation Audit and Delivery Plan

**Scope:** This document is restricted to the eleven phases approved by the product owner. It does not introduce additional product initiatives.
**Baseline branch:** `feature/hepaid-provider-integration`
**Baseline commit inspected:** `3571c4835591cfafcce462811c69090461e6fc33`
**PRD:** PaySplit Product Requirements Document v1.2
**Evidence boundary:** This is a repository-based engineering audit. Existing tests and code establish implementation evidence, not production readiness. Any provider, compliance, operational or user-interface behaviour that cannot be demonstrated from this backend repository is marked partial, blocked or not present.

## Executive status

| Phase | Focus | Evidence-based status | Priority |
|---|---|---|---|
| 1 | Functional requirements audit: FR-01 to FR-33 | Audit baseline documented; individual acceptance tests still need completion | Critical |
| 2 | Onboarding, KYC and eligibility | Backend hosted Dojah BVN/NIN + selfie/liveness workflow implemented; provider-backed sandbox acceptance and compliance sign-off outstanding | Critical |
| 3 | Salary collection and payment identification | Provider integration implemented in code; real HePaid sandbox and salary classification/settlement validation blocked | Critical |
| 4 | Split engine edge-case and financial correctness | Substantial implementation and tests exist; full PRD scenario matrix and PostgreSQL concurrency proof remain | Critical |
| 5 | Ledger and end-to-end reconciliation | Double-entry ledger and provider-funding reconciliation foundation exist; end-to-end provider reconciliation incomplete | Critical |
| 6 | Beneficiary payout and transaction lifecycle | Substantial HePaid payout lifecycle implementation; sandbox transfer and funding/settlement validation blocked | Critical |
| 7 | Admin and operational controls (backend only) | Admin identity/MFA/RBAC/audit foundation, aggregate overview, payout queue and reconciliation exception APIs implemented; customer/admin UI explicitly out of scope | High |
| 8 | Notifications, receipts and statements | In-app notifications, transaction receipts, CSV/PDF statements and email outbox foundation exist; PRD transactional-email coverage incomplete/unverified | High |
| 9 | Security, privacy and performance audit | Security controls exist in code/tests; formal threat, access-control, privacy and performance audit not completed | Critical |
| 10 | Analytics dashboards, baselines and launch thresholds | Event instrumentation and CLI report exist; dashboard, support event integration, baselines and approved thresholds remain | High |
| 11 | Regulatory, operational and production-readiness review | Blocked pending external provider, legal/compliance, settlement, support and operational evidence | Critical |

## Phase 1 — Functional requirements audit (FR-01 to FR-33)

### Status definitions
- **Implemented foundation:** relevant backend models, routes/services or tests exist. This does not mean every PRD acceptance criterion has passed.
- **Partial:** some acceptance criteria are implemented; one or more material criteria or integrations are missing.
- **Not present in inspected backend:** no corresponding implementation was found in the inspected route/service/model tree. A separate frontend repository or external system may exist, but was not inspected.
- **Blocked:** implementation cannot be completed safely without a documented provider, product, compliance or operational decision.

### FR-by-FR baseline

| Requirement | PRD capability | Baseline status | Evidence / outstanding acceptance work |
|---|---|---|---|
| FR-01 | Registration and email verification | Partial | Auth endpoints and tests exist. Verify delivery, expiry, resend throttling, password/confirm-password UI and full email-provider operation. |
| FR-02 | Dashboard access and onboarding continuation | Partial | Backend onboarding and eligibility exist. Customer frontend/dashboard is not in this backend repository; verify resumable journey and incomplete-state messaging in the client. |
| FR-03 | Country and phone profile setup | Partial | Profile and phone-related services/tests exist. Verify required country persistence and country-specific phone validation end to end. |
| FR-04 | Regional identity verification and liveness | Implemented foundation / external acceptance pending | Dojah EasyOnboard BVN/NIN flows, selfie/liveness configuration contract, signed webhook and environment checks are implemented. Actual widget configuration, credentials, provider-backed acceptance, compliance sign-off and international jurisdiction flows remain outstanding. |
| FR-05 | Verification status lifecycle | Partial | User-scoped status and onboarding APIs, hosted-link creation, signed outcome mapping, duplicate-event handling and re-verification initiation are implemented. Manual review resolution, provider-backed transition tests and complete lifecycle acceptance remain outstanding. |
| FR-06 | Financial eligibility restrictions | Implemented foundation | Central eligibility service and tests exist. Complete endpoint-by-endpoint bypass review, provider-policy mapping and adversarial authorization tests. |
| FR-07 | Dedicated salary collection account | Partial / Blocked | HePaid provisioning, pending-account reconciliation, webhook and collection worker exist. No real sandbox provisioning/credit test; settlement model and production provider readiness unconfirmed. |
| FR-08 | Expected salary date | Implemented foundation; clear operation added in this follow-up | `SalarySettings.expected_salary_day`, authenticated GET/PUT settings endpoints, day 1–31 validation, and month-end-clamped next-date calculation already exist. This follow-up adds authenticated DELETE/clear support and regression tests. The preference remains informational and never triggers collection or a split. |
| FR-09 | Create/manage Wallets | Implemented foundation | Wallet model, endpoints, services and tests exist. Verify all categories, target validation, save-and-create-rule flow and deletion safeguards. |
| FR-10 | Wallet detail and activity | Partial | Wallet balances/activity are ledger-backed. Verify target progress, total allocated, return movements and pending/unavailable amounts. |
| FR-11 | Wallet-to-salary movement | Blocked | PRD marks this Should have and provider-dependent. HePaid documentation supplied so far does not establish a supported rail for this internal movement. Do not expose as available until supported. |
| FR-12 | Add/manage Beneficiaries | Implemented foundation | Beneficiary endpoints, HePaid bank lookup/account resolution and tests exist. Verify full create/edit/revalidation UX and masking in client. |
| FR-13 | Beneficiary detail/history | Partial | Beneficiary and transaction APIs exist. Verify complete detail page, linked rule reconfiguration and transfer history/receipt in client. |
| FR-14 | Create split rule | Implemented foundation | Split-rule service/API/tests exist. Verify preselected destination and review/confirmation flow in client. |
| FR-15 | Allocation and priority | Implemented foundation | Fixed/percentage allocation and deterministic priority ordering exist. Verify original salary base, equal-priority creation order, bounds and rounding in exhaustive tests. |
| FR-16 | Review/activate rule | Partial | Activation endpoint and eligibility checks exist. Client-side review and explicit confirmation are not evidenced in this backend repository. |
| FR-17 | View/manage split rules | Implemented foundation | List/filter/get/update/pause/resume/archive endpoints exist. Verify historical snapshots and destination detail reconfiguration. |
| FR-18 | Automatic and manual split execution | Partial | Manual execution API and automatic allocation/payout reservation foundation exist. Verify scheduler/event trigger, preview confirmation, pay-cycle idempotency and real provider settlement end to end. |
| FR-19 | Insufficient funds and salary remainder | Implemented foundation | Split service has fixed/percentage logic and ledger-backed availability. Complete table-driven edge cases and concurrent execution tests against PostgreSQL. |
| FR-20 | Split history/details | Implemented foundation | Split execution list/detail endpoints and tests exist. Verify every requested/actual amount, skipped reason and historical destination snapshot. |
| FR-21 | Customer dashboard | Not present in inspected backend | Financial summary APIs exist, but no customer UI/dashboard repository is present in the inspected tree. Verify frontend displays period labels, expected-vs-confirmed and ledger-consistent values. |
| FR-22 | Transaction history | Implemented foundation | Unified transaction APIs, filters, pagination and tests exist. Verify all types including failed, pending, retrying, fee, refund and reversal. |
| FR-23 | Transaction details/receipts/statements | Implemented foundation | Receipt/detail APIs, CSV export, PDF statements and tests exist. Verify share/download UX and each receipt's PRD-required fields. |
| FR-24 | Notification preferences and transactional email | Backend implementation added; external delivery/scheduling acceptance pending | Authenticated optional-email preferences, mandatory notice classification, transactional email outbox templates for all PRD email events, signed Dojah final-result notification, salary-receipt email, successful-disbursement receipt, definitive failed-transfer alert and monthly summary generator are implemented with tests. SMTP sandbox delivery and monthly scheduler deployment still require operational verification. |
| FR-25 | Profile, salary account and settings | Partial | User/profile and salary-account APIs exist. Verify expected salary date, sensitive-change confirmation, account closure and complete settings UI. |
| FR-26 | Data protection/access controls | Implemented foundation | User-scoped APIs, eligibility, encrypted salary-account details and webhook protections exist. Requires formal object-level authorization, secrets/logging, retention and threat-model audit. |
| FR-27 | Double-entry ledger | Implemented foundation | Journal/ledger models, posting, balances, reversals and PostgreSQL trigger integration tests exist. Complete independent accounting review and end-to-end statement/provider reconciliation. |
| FR-28 | Duplicate prevention/failure handling | Implemented foundation | Idempotency, event dedupe, payout attempts, outbox and reconciliation services/tests exist. HePaid sandbox, reversal and concurrent/replay scenarios remain unverified externally. |
| FR-29 | Admin authentication/access | Implemented foundation | Separate admin identity/session models, out-of-band provisioning, password + TOTP MFA, replay prevention, temporary lockout, rotating refresh tokens, session revocation and role dependencies. Final CI and production security review remain required. |
| FR-30 | Admin users/details/overview | Partial | Aggregate-only operational overview API exists. Individual customer search/detail and support case access are intentionally not exposed yet. |
| FR-31 | Admin salary transactions/destinations/rules | Partial | Read-only payout queue and provider reconciliation exception APIs exist with restricted roles and bounded pagination. Individual customer salary transactions, beneficiary/destination details and split-rule inspection remain unimplemented. |
| FR-32 | Admin salary pay-in/test runs | Blocked | No admin pay-in or synthetic-credit endpoint. Requires HePaid-confirmed isolated sandbox capability, provider verification and the ordinary incoming-payment processing path. |
| FR-33 | Admin profile/settings | Not present | Admin self-service profile/settings and access-review workflow remain unimplemented. |

### Phase 1 audit exit criteria
1. Confirm whether a separate frontend repository exists and inspect it before marking UI acceptance criteria.
2. Link every FR to exact source files, endpoint(s), model(s), and tests.
3. Add missing tests for every Must-have acceptance criterion.
4. Record owner, dependency, evidence and status for every unmet criterion.
5. Do not mark an FR complete based only on route existence or a passing unit test.

## Phase 2 — Onboarding, KYC and eligibility

**Already present:** registration/authentication, profile/phone foundation, verification records, Dojah EasyOnboard BVN/NIN hosted adapter, status model, centralized eligibility enforcement and tests.

**Remaining implementation:**
- Complete email verification delivery, expiry, resend limits and UX acceptance tests.
- Complete country-specific phone validation and profile completion.
- Confirm Dojah EasyOnboard BVN/NIN flow contract, required checks, provider references, webhook payload/status mapping and data-processing terms.
- Select and integrate an approved liveness provider; implement start, permission, capture/session, retry, pending-review and authoritative result handling.
- Keep overall KYC pending until every mandatory identity and liveness stage succeeds.
- Add re-verification-required and action-required flows.
- Define supported launch jurisdictions; do not present international onboarding as supported until configured.
- Add a permission matrix test for every restricted financial operation, including direct API calls and stale/revoked KYC.

**Exit evidence:** provider-backed sandbox tests, status-transition tests, liveness completion tests, and negative authorization tests for every restricted operation.

## Phase 3 — Salary collection and payment identification

**Already present:** HePaid provider adapter, virtual-account provisioning request, pending-account lookup/reconciliation worker, signed webhook intake, deduplication/outbox, transaction verification and salary receipt posting path.

**Remaining implementation/validation:**
- Obtain rotated, correctly separated HePaid test secret and webhook signing secret; never place them in tracked files.
- Complete authenticated sandbox bank-list, virtual-account create/retrieve and webhook-ping tests.
- Confirm the HePaid organization uses balance-held settlement; direct-split is incompatible with this collection/payout design.
- Define a documented salary-identification policy. The PRD says the collection account is intended for salary and excludes other incoming-payment types as a separate use case; provider source alone may not prove employer/payroll origin. Decide whether all verified credits to the dedicated account are treated as salary or whether an additional classification/controls process is required.
- Obtain the provider's exact settlement/finality and available-funds semantics.
- Add end-to-end duplicate, delayed, out-of-order, mismatched amount/currency/reference and unknown-outcome scenarios.
- Implement expected salary date (FR-08), including day 29–31 month-end handling; it must never trigger processing.

**Exit evidence:** verified provider sandbox account creation, confirmed incoming credit, verified transaction, one salary ledger posting, one split trigger, and duplicate/replay tests. Production remains blocked until provider funding/settlement and approval are evidenced.

## Phase 4 — Split engine edge cases and financial correctness

**Already present:** fixed and percentage calculations, original salary amount as percentage base, ascending priority with created-time/id tie-breakers, ledger-backed available funds, split preview/manual run, persisted execution/allocation records and payout reservations.

**Remaining implementation/validation:**
- Build a PRD traceable table-driven test matrix covering all fixed/percentage combinations, equal priority, rounding, zero/very small values, insufficient funds, skipped fixed allocations, partial completion, no successful allocation, and remaining salary.
- Prove the same salary receipt cannot be executed twice across automatic/manual paths.
- Prove pending payout reservations remain committed and are not reallocated.
- Prove provider timeouts/unknown outcomes are reconciled before retry.
- Add concurrent PostgreSQL tests for two simultaneous Run Now requests and salary receipt processing.
- Validate snapshots remain accurate after rules/destinations are edited or archived.
- Ensure Run Now preview is reviewed before confirmation in the customer client.

**Exit evidence:** deterministic unit and PostgreSQL concurrency tests, plus a documented mapping from every PRD split rule to test cases.

## Phase 5 — Ledger and end-to-end reconciliation

**Already present:** double-entry journals, posting, ledger-derived balances, reversals, provider funding statement models/reconciliation, payout accounting and statement generation.

**Remaining implementation/validation:**
- Define and document the complete accounting event matrix for salary receipt, internal Wallet allocation, beneficiary reservation, successful payout, fee, failed payout, reversal, refund and any supported return movement.
- Add invariant checks that every posted journal balances and every business transaction maps to the correct ledger accounts.
- Complete provider collection/funding/payout statement ingestion only when the provider exposes the necessary authenticated contract.
- Build a daily reconciliation report with matched, unmatched, duplicate, amount/currency mismatch, pending and unknown categories.
- Add controlled repair/manual-review workflow with immutable audit trail; no silent balance edits.
- Reconcile dashboard, Wallet, salary account, transaction history, receipts and CSV/PDF statement totals against ledger balances.
- Confirm transaction finality and reversal semantics with HePaid.

**Exit evidence:** independent accounting sign-off, zero unexplained differences in controlled test datasets, repeatable reconciliation reports and PostgreSQL integration tests.

## Phase 6 — Beneficiary payout and transaction lifecycle

**Already present:** bank directory, account resolution, verified account-name handling, payout reservations/outbox, HePaid transfer dispatch, idempotency, transfer lookup, provider-event worker, fee accounting, failure and reversal handling.

**Remaining implementation/validation:**
- Validate beneficiary creation/revalidation and account-name confirmation in client.
- Run sandbox transfers only after test credentials and test recipient details are available.
- Test Pending → Processing → Succeeded, Failed and Reversed states, including duplicate/out-of-order webhooks.
- Verify exact fee treatment: failed payout refunds amount and fee; reversal restores amount while fee remains an expense, as documented by HePaid.
- Verify user-visible transaction states never label unknown/pending outcomes as failed or successful.
- Confirm existing legacy Paystack beneficiaries are re-verified before HePaid payout use; preserve historical Paystack records.
- Obtain documented provider balance/funding and settlement confirmation before enabling payout dispatch.

**Exit evidence:** sandbox transfer lifecycle and ledger postings reconciled against provider lookup and events. Live payout flags remain false until provider/operations sign-off.

## Phase 7 — Admin dashboard and operational controls

**Baseline:** no admin endpoints/router/model/UI were found in the inspected repository tree. This phase is not implemented.

**Required implementation:**
- Separate admin identity/role and authentication/session policy; customer tokens must never authorize admin access.
- Admin forgot-password/reset and profile settings.
- RBAC/least-privilege permissions and audit log for every sensitive admin read/write.
- User overview counts: total, verified, unverified, and confirmed salary receipts.
- Searchable user list and protected user detail view.
- Platform-wide salary transaction search/filter/detail with provider reference.
- Masked Wallet, Beneficiary, salary account and split-rule inspection.
- Split execution outcome inspection, including skipped reasons and pending/failed states.
- Admin test-pay-in workflow only if provider supports isolated test-mode funding. It must only select verified users with active provisioned salary accounts, record initiating admin, amount, provider reference and outcome, and use the same incoming-payment verification and split path as customer activity.
- Admin test runs must not be represented as real customer salary receipts or mixed into production totals.
- Rate limits, step-up authentication where appropriate, immutable audit events and monitoring.

**Exit evidence:** admin authorization tests, role matrix, audit-log tests and isolated sandbox pay-in end-to-end test. Do not implement a fake/manual ledger credit to simulate a provider pay-in.

## Phase 8 — Notifications, receipts and statements

**Implemented in the backend:** authenticated optional-email preference APIs; in-app notification and email outbox event deduplication; mandatory security/compliance/service notice classification; welcome/email-verification and password-reset auth emails; final Dojah verification-result notice; salary-received email; successful-disbursement receipt; definitive failed-transfer and reversal alerts; and an idempotent monthly split-summary generator. See `docs/NOTIFICATION_OPERATIONS.md` for event mapping, preference behavior and monthly command.

**Remaining implementation/validation:**
- Run the configured SMTP sandbox against the new templates and confirm real inbox rendering/delivery. Mailtrap Sandbox configuration alone does not prove end-user delivery.
- Configure an approved monthly scheduler to invoke `python -m app.workers.monthly_split_summaries` after each month closes. This PR intentionally does not create a paid Render Cron service or alter deployment infrastructure.
- Verify delivery retries, dead-letter/manual review, provider outage and bounce handling; bounce webhooks and a customer-visible email-delivery status API are not implemented.
- Verify CSV/PDF fields, inclusive date boundaries, opening/running/closing balances and ledger reconciliation.
- Confirm sensitive identity/account data is masked in notifications, logs and downloadable files.

**Exit evidence:** template/content review, SMTP sandbox delivery evidence, notification dedupe tests, monthly scheduler run evidence, receipt/statement coverage matrix and ledger-reconciled statement tests.

## Phase 9 — Security, privacy and performance audit

**Already present:** user-scoped resource queries, eligibility dependencies, password/authentication foundation, encrypted salary account storage, secret settings, webhook HMAC validation, idempotency, outbox and audit-related financial references.

**Remaining implementation/validation:**
- Build a threat model covering account takeover, horizontal/vertical privilege escalation, IDOR, webhook spoof/replay, duplicate payment, payout replay, secrets leakage, PII leakage, insider/admin abuse and denial of service.
- Execute authorization tests for every user-owned resource and every financial/admin endpoint.
- Review authentication/session/token lifecycle, password reset, email verification and rate limits.
- Review encryption key management/rotation, PII minimization, masking, retention and deletion policy.
- Scan source/history/configuration for credentials and sensitive test data; rotate any exposed credentials.
- Review logs, errors, traces and analytics for PII/secrets/provider payload leakage.
- Review dependency vulnerabilities and supply-chain controls.
- Load-test read-heavy endpoints and critical worker queues; measure p95/p99 latency, throughput, DB pool saturation and queue lag.
- Test backup/restore, database migration rollback strategy, worker restart/replay and disaster recovery.
- Document incident response, payment exception handling and access revocation.

**Exit evidence:** signed security review, resolved critical/high findings, repeatable performance results against agreed workload and tested recovery procedures.

## Phase 10 — Analytics dashboards, baselines and launch thresholds

**Already present:** server-side allowlisted product events, event capture in source transactions, a CLI report for all 14 PRD metrics, numerators/denominators and documented measurement limitations.

**Current limitations recorded in code/docs:**
- Transaction reconciliation metric currently measures provider funding statement lines only, not full collection-to-payout reconciliation.
- Receipt/statement availability measures successful delivery requests, not universal availability for all eligible transactions.
- Pending/unknown transfers are excluded from final transfer-failure denominator.
- Support contact event helper exists, but no support/CRM ingestion integration is evidenced.
- CLI reporting exists; a dashboard and scheduled reporting/alerting are not evidenced.
- PRD does not set numeric targets; baselines and operating constraints must inform thresholds.

**Remaining implementation:**
- Correct stale provider references in metric documentation to reflect HePaid as sole payment gateway and Dojah as KYC provider.
- Complete event coverage for all signup, KYC, account, destination, split, payout, receipt/statement and support events.
- Validate event deduplication and cohort/period definitions.
- Build an admin/operations analytics dashboard with role-restricted access and drill-down to aggregate-safe records.
- Schedule period reports and reliability alerts.
- Establish baseline windows after controlled sandbox/pilot activity.
- Agree numerical targets and launch thresholds with product/operations after baseline data exists; do not invent targets in code.

**Exit evidence:** metric dictionary, tested event coverage, reproducible reports, role-protected dashboard, baseline report, named metric owners and approved thresholds.

## Phase 11 — Regulatory, operational and production-readiness review

**Baseline:** not complete; several external dependencies remain explicitly unconfirmed.

**Required reviews and evidence:**
- Nigerian regulatory perimeter and licensing/partner model reviewed by qualified counsel/compliance professionals.
- Approved funds custody, collection, holding, allocation, payout and settlement operating model.
- HePaid production API availability, account approval, settlement model, fees, limits, support SLA and authenticated reconciliation statements confirmed in writing.
- Dojah KYC/KYB, BVN/NIN processing, liveness, data protection and retention terms approved.
- Data-protection impact assessment and applicable privacy notices/consents reviewed.
- Customer terms, privacy notice, complaints/refunds/error-resolution and fee disclosures approved.
- AML/CFT, sanctions screening, fraud monitoring, transaction limits and suspicious-activity escalation defined with the responsible regulated partner/compliance owner.
- Incident response, support escalation, reconciliation ownership, daily close, exception queue and provider outage runbooks approved.
- Production secrets stored in managed secret storage and rotated; webhook endpoints registered and verified.
- Monitoring, alerting, backups, restore drills, deployment rollback and on-call ownership ready.
- All Must-have FR acceptance criteria pass functional, integration and end-to-end testing.

**Exit evidence:** documented sign-offs from product, engineering, security, provider operations and qualified legal/compliance reviewers. Engineering must not independently declare legal compliance.

## Success metrics — PRD v1.2

The PRD defines 14 proposed metrics and explicitly says numerical targets must be agreed after baselines and operating constraints are understood.

| Metric | Current instrumentation | Outstanding work |
|---|---|---|
| Signup completion | signup attempt/completion events | Verify denominator, bot/test exclusion and funnel report |
| Email verification | email_verified event and registered cohort | Verify resend/expiry funnel and cohort definition |
| KYC completion | provider-backed kyc_started/kyc_completed | Complete liveness and supported-country event coverage |
| Virtual account provisioning | provider-backed virtual_account_provisioned | Include real HePaid outcomes only; keep simulation excluded |
| Wallet creation | wallet_created | Verify event coverage and period/cohort definitions |
| Beneficiary setup | beneficiary_created | Verify successful creation only |
| Split-rule activation | split_rule_activated | Confirm activation is distinct from draft creation |
| Successful split execution | final split_execution_outcome | Include automatic/manual and final statuses consistently |
| Duplicate execution | duplicate split/payout groups | Extend to provider payment/event idempotency and report absolute counts |
| Transaction reconciliation | funding statement line statuses (partial) | Extend to full collection, ledger, payout and reversal reconciliation |
| Transfer failure | final external_transfer_outcome | Report pending/unknown separately; segment by provider/reason |
| Receipt and statement availability | successful delivery requests | Measure eligible-record availability, not just downloads |
| Active user retention | successful login, D-day cohort | Add 7/30/90-day standard cohort views and matured-cohort handling |
| Support contact rate | support_contact_received helper | Integrate accepted contacts from selected support channel/CRM |

No numeric target is approved by the PRD. Suggested operational definitions must be documented with the metric owner before targets are set. Duplicate execution target remains zero per the PRD.

## Delivery order and dependencies

1. Complete Phase 1 traceability and resolve frontend-repository visibility.
2. Phase 2 KYC/liveness and eligibility; this gates all restricted money movement.
3. Phase 3 salary collection and payment identification; provider and settlement decisions gate real collection.
4. Phases 4 and 5 split correctness and ledger/reconciliation; these are the financial integrity gates.
5. Phase 6 payout lifecycle; depends on confirmed funding/settlement and provider sandbox.
6. Phase 7 admin controls; test-pay-in depends on isolated provider test mode.
7. Phase 8 notification/receipt/statement acceptance.
8. Phase 9 formal security/privacy/performance audit (security work must also run continuously during earlier phases).
9. Phase 10 metrics dashboard, baselines and thresholds.
10. Phase 11 external approvals and release gate.

## Explicit safety boundaries

- HePaid is the sole payment gateway; Paystack is not an active fallback. Preserve historical Paystack financial/audit records.
- Dojah EasyOnboard is the selected KYC provider; replacing the payment gateway does not remove KYC.
- Never use a provider wallet as a substitute for PaySplit's internal double-entry ledger.
- Do not treat an expected salary date as evidence of payment.
- Do not post salary based only on an unverified webhook.
- Do not retry an uncertain transfer until its original reference has been reconciled.
- Keep `HEPAID_LIVE_API_AVAILABLE=false`, `HEPAID_BALANCE_HELD_SETTLEMENT_CONFIRMED=false`, `PAYOUT_LIVE_ENABLED=false` and `PAYOUT_FUNDING_CONFIRMED=false` until documented provider/operational approvals.
- Do not fabricate provider balance, pay-in, liveness or regulatory functionality.
- A passing unit test suite is not proof of external integration, financial reconciliation or production readiness.

## Implementation batch 1 — engineering work and verification status (2026-12-10)

This section records repository changes made after the initial audit. It does not represent a production sign-off.

### Completed in this batch

- **Phase 1 — traceability baseline:** retained the FR-01–FR-33 audit above and aligned the success-metric definitions with the current PRD v1.2 and HePaid/Dojah provider architecture. The audit remains a preliminary backend-only traceability baseline; frontend acceptance evidence is not available in this repository.
- **Phase 4 — split correctness:** removed a redundant second salary-account SELECT FOR UPDATE read in the split execution context loader. The first locked read remains the serialization point. Added regression tests for exact minor-unit conversion, percentage calculations against original salary, round-down behaviour, and the sub-minor-unit zero case.
- **Phase 5 — ledger/reconciliation:** retained the existing double-entry posting and provider-funding statement reconciliation controls. Existing tests cover balanced/unbalanced journals, ownership/currency/status checks, statement idempotency, duplicate statement entries, unmatched lines and mismatches. No external statement evidence was available in this batch, so real provider reconciliation remains unverified.
- **Phase 9 — analytics privacy hardening:** product-event properties now accept only primitive scalar values, truncate strings to 120 characters, reject non-finite floats, and drop arbitrary objects rather than stringifying their representations. This avoids accidentally persisting sensitive data embedded in provider/object representations.
- **Phase 10 — metric data quality:** added regression coverage for the analytics property allowlist and privacy boundaries, in addition to financial rounding regressions.

### Not implemented in this batch

- **Phase 7 — administrator dashboard and operational controls:** no admin router, admin identity/role model, dedicated admin session lifecycle, administrative audit log, dashboard UI, or admin pay-in action was added. These controls require a dedicated admin authorization and audit design. Admin-initiated pay-ins must be isolated to a provider-confirmed test environment and must traverse the verified incoming-payment flow; they must not create synthetic customer salary receipts. Until those conditions are met, implementing a privileged money-moving endpoint would be unsafe.
- **Phase 8 — notification/receipt/statement acceptance:** existing in-app notifications, transactional email outbox/worker, receipt and statement APIs remain in place. The batch did not claim delivery acceptance because SMTP delivery, end-user rendering, download integrity and provider status notification require configured external services and end-to-end checks.
- **Formal Phase 9 security/performance sign-off:** code-level privacy hardening is not a substitute for threat modelling, dependency scanning, penetration testing, load testing, backup/restore drills or independent review.
- **Phase 10 dashboard and launch thresholds:** the CLI report and event instrumentation remain. No admin dashboard, scheduled report/alerting, approved baseline or numeric launch threshold was fabricated.

### Verification status

The new regression tests and split-service cleanup were committed to the feature branch. They have **not yet been executed in the user's local environment or confirmed by a CI run**. Run the complete test suite after pulling the branch. Existing user-reported baseline before this batch was 388 passed, 9 skipped, 5 warnings; that baseline does not validate the new commits.

### Remaining release gates

- Run all tests and resolve regressions.
- Review the final PRD v1.2 acceptance criteria against the frontend and backend together.
- Complete admin authentication, audit logging and read-only operations views before admin pay-in.
- Complete provider-backed HePaid sandbox collection, transfer and reconciliation tests.
- Complete the formal security, privacy, performance and operational reviews.
- Keep all HePaid production and payout gates disabled until written provider and settlement evidence is approved.

## Implementation batch 1 — follow-up hardening (2026-12-10)

Additional changes after the initial batch:
- Expanded Phase 4 regression coverage for split terminal-state derivation, percentage allocation monotonicity and the 100% ceiling across small and large salary amounts.
- Expanded Phase 5 statement validation coverage: duplicate entry references within one statement are rejected before persistence, and zero, negative, boolean, fractional and string amounts are rejected as invalid minor-unit values.
- Expanded Phase 8 email-worker diagnostics coverage: SMTP error responses must redact email addresses and token values and are bounded to 300 characters.
- Added `docs/ADMIN_OPERATIONS_SECURITY_DESIGN.md` to define the required administrator identity boundary, deny-by-default role model, PII masking, append-only audit evidence and safe provider-test pay-in sequence. This is a design artifact, not an implemented admin feature.
- Added Phase 10 regression coverage for UTC reporting period bounds, invalid date ranges and undefined rates when the denominator is zero.

These changes have been committed, but their CI run is separate from the earlier successful run for commit `7c91e62`. Do not treat them as passing until the latest workflow completes successfully.

### Additional reconciliation validation — 2026-12-10

- Phase 5 now rejects provider funding statements with zero lines and rejects non-iterable line collections with a domain-specific reconciliation error.
- Added regression tests proving that empty and malformed statements create no statement or statement-line records.
- This is input-integrity hardening only. It does not authenticate provider statements, reconcile HePaid's live settlement account, or post/adjust financial journals.
- The latest CI run must be checked against the final branch head because a workflow triggered by the service commit may not include a later test-only commit.


### Phase 7 backend implementation — 2026-12-10

The following administrator backend foundation has now been added:
- Dedicated administrator identity, session and audit-log models with an Alembic migration.
- Out-of-band administrator provisioning command; no public administrator signup or customer-to-admin promotion endpoint.
- Dedicated admin token type and session validation, independent of customer authentication.
- Password plus TOTP MFA, encrypted TOTP secrets, replay protection and per-account temporary lockout.
- Ten-minute admin access tokens, server-side session expiry and immediate logout revocation.
- Deny-by-default role dependency with a limited role allowlist.
- Aggregate-only operations overview and restricted, paginated audit-log read API.
- Append-only audit log protection in ORM operations and PostgreSQL trigger.

This is a backend-only implementation. No frontend/dashboard UI was built.

Not yet complete:
- External edge/IP rate limiting, bot protection, MFA recovery, alerting and formal access-review process.
- Database-role separation, audit retention/export, independent security review and production migration rehearsal.
- Support case detail, compliance review, finance settlement close, maker/checker approvals and any privileged financial operations.
- No admin pay-in, payout retry, account mutation or customer impersonation endpoint has been implemented.

The migration and new tests must pass the final branch CI before this work is considered verified. The implementation is not production-approved.


### Phase 1 follow-up — administrator FR evidence update

The FR-29 to FR-33 statuses above were updated after implementation of the backend-only administrator foundation. The current route evidence is:
- `POST /api/v1/admin/auth/login`: password + TOTP.
- `POST /api/v1/admin/auth/refresh`: rotating refresh token; replay revokes its session family.
- `POST /api/v1/admin/auth/logout`: immediate server-side session revocation.
- `GET /api/v1/admin/operations/overview`: aggregate-only operations metrics.
- `GET /api/v1/admin/operations/payouts`: read-only payout queue; operations/finance/super-admin roles; bounded pagination and optional status filter.
- `GET /api/v1/admin/operations/reconciliation-exceptions`: read-only unmatched/mismatch/duplicate provider statement lines; operations/finance/compliance/super-admin roles.
- `GET /api/v1/admin/audit-logs`: compliance/super-admin only, bounded pagination.

The source-to-test traceability remains incomplete for all 33 FRs. This update is limited to the administrator requirements evidenced by the new backend implementation. Frontend acceptance criteria remain out of scope for this implementation.


## Backend source-to-test traceability map (Phase 1 follow-up)

This map identifies the primary backend source areas and existing test modules associated with each FR. It is a navigation/coverage map, not proof that every acceptance criterion has passed. A test module may cover only a subset of the requirement. Items marked "gap" require additional tests or product/provider evidence.

| FR | Primary backend source | Existing test evidence | Remaining evidence gap |
|---|---|---|---|
| FR-01 | `endpoints/auth.py`, `models/auth.py`, `services/email_outbox.py` | `test_auth.py`, `test_email_worker.py` | Email provider delivery, resend throttling and end-to-end email acceptance |
| FR-02 | `endpoints/onboarding.py`, `services/eligibility.py` | `test_onboarding.py`, `test_eligibility.py` | Resumable client journey is frontend acceptance and excluded here |
| FR-03 | `endpoints/users.py`, `services/phone.py`, `models/user.py` | `test_profile.py` | Supported-country matrix and full regional phone acceptance |
| FR-04 | `endpoints/verification.py`, `models/verification.py`, Dojah EasyOnboard provider adapter | `test_verification.py` | Liveness provider integration and jurisdiction coverage |
| FR-05 | `endpoints/verification.py`, `models/verification.py` | `test_verification.py` | Complete state-transition matrix, retries and re-verification |
| FR-06 | `services/eligibility.py`, financial-operation dependencies | `test_eligibility.py` | Endpoint-by-endpoint bypass and adversarial authorization matrix |
| FR-07 | `endpoints/salary_accounts.py`, `services/salary_accounts.py`, `services/salary_provisioning.py`, HePaid provider | `test_salary_accounts.py`, `test_salary_provisioning.py`, `test_hepaid_salary_provider.py`, `test_salary_account_worker.py` | Real HePaid sandbox collection and balance-held settlement evidence |
| FR-08 | `models/salary_account.py`, `endpoints/salary_accounts.py`, `services/salary_accounts.py` | `test_salary_accounts.py` | GET/PUT/DELETE settings, day validation, month-end/leap-year clamping, user isolation and no-financial-side-effect semantics are covered; provider-confirmed salary-date accuracy remains external/product dependent |
| FR-09 | `endpoints/wallets.py`, `models/destinations.py`, `services/destinations.py` | `test_wallets.py` | Full category and destination validation matrix |
| FR-10 | `endpoints/wallets.py`, `services/financial_visibility.py`, ledger balance service | `test_financial_visibility.py`, `test_wallets.py` | Complete pending/returned/unavailable balance acceptance |
| FR-11 | No supported internal wallet-to-salary rail evidenced | No test evidenced | Blocked pending provider-supported movement contract |
| FR-12 | `endpoints/beneficiaries.py`, `models/destinations.py`, HePaid directory provider | `test_beneficiaries.py`, `test_beneficiary_recipient_provisioning.py`, `test_hepaid_directory_provider.py` | Full beneficiary edit/revalidation acceptance |
| FR-13 | `endpoints/beneficiaries.py`, `endpoints/transactions.py` | `test_beneficiaries.py`, `test_transactions.py` | Complete linked payout history and detail acceptance |
| FR-14 | `endpoints/split_rules.py`, `models/split_rule.py`, `services/split_rules.py` | `test_split_rules.py` | Review/confirmation workflow is frontend acceptance and excluded |
| FR-15 | `services/split_rules.py`, `services/split_execution.py` | `test_split_rules.py`, `test_split_preview_processed_rules.py`, `test_financial_correctness_regressions.py` | Exhaustive priority, allocation and rounding matrix |
| FR-16 | `endpoints/split_rules.py`, `services/eligibility.py` | `test_split_rules.py`, `test_eligibility.py` | Backend activation invariants and client confirmation acceptance |
| FR-17 | `endpoints/split_rules.py`, `services/split_rules.py` | `test_split_rules.py` | Historical snapshot and destination-change acceptance |
| FR-18 | `endpoints/split_executions.py`, `services/split_execution.py`, payout workers | `test_split_execution_history.py`, `test_payout_dispatch_worker.py`, `test_payout_worker_runtime.py` | Scheduled cycle trigger and provider-backed pay-cycle idempotency |
| FR-19 | `services/split_execution.py`, ledger balance service | `test_financial_correctness_regressions.py`, `test_split_preview_processed_rules.py` | PostgreSQL concurrent execution and insufficient-funds matrix |
| FR-20 | `endpoints/split_executions.py`, `models/split_execution.py` | `test_split_execution_history.py` | Full skipped-reason and immutable destination snapshot matrix |
| FR-21 | No customer dashboard UI in this backend repository | Backend financial summary endpoints only | UI acceptance excluded; ensure APIs remain ledger-consistent |
| FR-22 | `endpoints/transactions.py`, `services/financial_visibility.py` | `test_transactions.py`, `test_financial_visibility.py` | All provider lifecycle states and pagination boundary matrix |
| FR-23 | `services/statements.py`, `endpoints/transactions.py` | `test_statements.py`, `test_transactions.py` | External PDF rendering/download and full receipt content acceptance |
| FR-24 | `endpoints/notifications.py`, `services/notifications.py`, email outbox/worker | `test_notifications.py`, `test_email_worker.py` | Configured SMTP delivery and all PRD email trigger acceptance |
| FR-25 | `endpoints/users.py`, `endpoints/salary_accounts.py`, profile/salary models | `test_profile.py`, `test_salary_accounts.py` | Expected salary date, account closure and sensitive-change acceptance |
| FR-26 | `core/dependencies.py`, auth, encryption, webhook and data services | `test_auth.py`, `test_eligibility.py`, webhook tests, privacy regressions | Formal object-level authorization, retention and threat-model review |
| FR-27 | `models/ledger.py`, `models/journal.py`, ledger posting/balance/reversal services | `test_journal_models.py`, `test_ledger_posting.py`, `test_ledger_balances.py`, `test_ledger_reversals.py` | Independent accounting review and provider-statement end-to-end proof |
| FR-28 | Incoming payment, webhook, payout outbox/attempt/reconciliation services | `test_incoming_payments.py`, `test_hepaid_webhooks.py`, payout outbox/attempt/reconciliation tests | Live HePaid duplicate, timeout, reversal and settlement proof |
| FR-29 | `endpoints/admin.py`, `models/admin.py`, admin security/audit services | `test_admin_security.py` | Edge/IP rate limiting, MFA recovery, production monitoring and access review |
| FR-30 | `endpoints/admin.py` aggregate overview | `test_admin_security.py` | Individual customer/support case access intentionally not implemented |
| FR-31 | No admin transaction/destination/rule inspection routes | No test evidenced | Role-scoped masked operational views remain unimplemented |
| FR-32 | No admin pay-in route | No test evidenced | Blocked pending isolated HePaid sandbox and verified incoming-payment flow |
| FR-33 | No admin profile/settings routes | No test evidenced | Admin self-service profile and role review remain unimplemented |

### Traceability exit status

The primary source/test map now exists for all 33 backend FRs. The full Phase 1 exit criteria are **not yet met**: every Must-have acceptance criterion still needs an explicit pass/fail test mapping, the expected-salary-date requirement is missing, and external/provider-dependent acceptance remains blocked. Frontend-only acceptance is excluded from this backend delivery and must not be represented as implemented.


### Phase 7 operational API scope

Two read-only operational endpoints have been added:
- Payout queue listing returns transfer reference, provider, minor-unit amount, currency, status, failure code and creation time. It deliberately excludes customer identifiers and beneficiary/bank-account data.
- Reconciliation exception listing returns statement and provider-entry references, direction, amount, currency, discrepancy status and code. It does not expose customer data.

Both endpoints are role-restricted, paginated with a maximum page size of 100, and generate an administrator audit record. They do not retry, mutate, settle or reverse payments.


### Phase 7 verification evidence

GitHub Actions run `48588755033` on commit `a769ec44` completed successfully:
- Python application and migration compilation passed.
- Alembic migration-head validation passed.
- PostgreSQL migration application passed.
- Full unit/integration suite: **420 passed, 9 skipped, 6 warnings**.

The subsequent change that maps a missing production MFA encryption key to a safe HTTP 503 response is a small fail-closed error-handling adjustment and has its own workflow run pending. The result above verifies the preceding administrator implementation, including login/MFA, refresh rotation/replay revocation, role restrictions, audit immutability, payout queue and reconciliation exception APIs.


### Phase 2 — Retired Ninja KYC implementation (2026-12-10; superseded 2026-12-11)

Ninja was the initial KYC integration. It has been retired and removed from active application code, configuration, API routing, provider tests and setup instructions. Dojah EasyOnboard is the sole active KYC provider for the Nigerian BVN/NIN journey.

The historical Alembic revisions `a7d9e2c4f610` and `b8e2c6d4a901` retain their original identifiers and descriptions because applied migration history must remain immutable. They preserve upgrade compatibility for existing databases; they do not activate Ninja, require Ninja credentials or make legacy Ninja verification records authoritative.

## Implementation follow-up — Phase 3, Phase 6 and Phase 11 (2026-12-10)

This follow-up supersedes earlier baseline statements only where it explicitly records newer evidence. It does not claim external acceptance or production approval.

### Phase 3 — Salary collection

- The repository includes HePaid virtual-account provisioning, encrypted account-number persistence, pending-account reconciliation by original provider reference, signed webhook intake, deduplicated outbox processing, fresh-idempotency transaction verification and a salary-receipt posting path.
- The collection worker checks that HePaid balance-held settlement is confirmed before claiming collection events.
- The expected salary day model, GET/PUT salary settings API and month-end-clamped next-date calculation are implemented. This value is informational and never initiates a provider request or split.
- Provider-backed virtual-account creation, credit, transaction verification, settlement/finality and funding statement reconciliation have not been demonstrated against the user's HePaid account.
- A material product/compliance decision remains: whether every verified credit to the dedicated salary account may be treated as salary, or whether an additional payroll/payer classification or review control is required. HePaid's `VirtualAccount` source alone is not evidence of employer/payroll origin. Automatic salary posting for ambiguous credits must remain subject to an approved policy.

### Phase 6 — Beneficiary payouts

- The repository includes HePaid bank lookup/account resolution, beneficiary verification, encrypted account-number storage, immutable payout destination snapshots, durable outbox dispatch, persisted payout attempts, provider lookup/event reconciliation and ledger accounting for success, failure and reversal.
- HePaid payout dispatch is fail-closed unless the HePaid credentials/webhook secret, live dispatch flag, funding confirmation and balance-held settlement confirmation are all present.
- Unknown transfer outcomes are preserved for reconciliation; a second transfer request is not issued merely because the original request timed out or the worker stopped.
- Provider-backed sandbox transfers, fee/failure/reversal semantics and settlement evidence remain unverified. Historical Paystack records are retained, but Paystack is not an active gateway.

### Phase 11 — Regulatory and production readiness

- Added `docs/PHASE_11_REGULATORY_PRODUCTION_READINESS.md` as an evidence register for Nigerian regulatory perimeter, regulated partner/custody model, AML/CFT, privacy, provider approvals, operational controls and production release gates.
- Added `docs/PHASE_3_6_PROVIDER_ACCEPTANCE_RUNBOOK.md` with salary collection and payout test matrices, provider prerequisites, evidence handling and the unresolved salary-identification policy.
- These documents define required work and evidence. They are not proof of legal compliance, provider approval, funding, settlement, penetration testing, restore drills or production readiness.
- Production and payout safety gates remain disabled. No live provider request, deployment, PR or merge was performed by this documentation batch.

### Next acceptance dependencies

1. Decide and document the salary-identification policy before automatic treatment of ambiguous incoming credits.
2. Complete HePaid sandbox provisioning, verified credit, duplicate/replay and ledger reconciliation tests using the user's isolated test account.
3. Complete HePaid sandbox beneficiary resolution, transfer lifecycle, fee and reversal tests using approved test recipient details.
4. Obtain written provider confirmation of balance-held settlement, funds availability and authenticated reconciliation evidence.
5. Obtain qualified legal/compliance and regulated-partner sign-off for the Nigerian operating model, AML/CFT, privacy, custody and customer disclosures.
6. Complete formal Phase 9 security/performance/operational evidence and all Must-have PRD acceptance criteria.


### Phase 2 — Dojah KYC provider migration (2026-12-11; supersedes Ninja)

The product owner selected Dojah because the Ninja sandbox KYC could not be tested and validated. Dojah EasyOnboard is now the selected KYC provider for Nigeria BVN/NIN with selfie/liveness.

- Sandbox API: `https://sandbox.dojah.io`; production API: `https://api.dojah.io`. Credentials and webhook secrets are environment-specific.
- Separate published BVN and NIN widget IDs are required. Each flow must require the matching government-data check and selfie/liveness.
- API authentication sends raw `Authorization` secret key plus `AppId` (no Bearer prefix).
- Hosted sessions use `POST /api/v1/kyc/verification/initiate` and `https://identity.dojah.io/verify/{ucode}`.
- Signed `kyc_widget` webhook HMAC-SHA256 over the exact raw body is authoritative; browser callbacks/redirects are not.
- Approval requires Completed, top-level success, matching widget/type/customer correlation, successful expected government-data step and successful selfie/liveness step.
- Persist only provider reference, internal correlation, normalized status and safe decision metadata. Never store raw identity numbers, registry payloads, selfies, documents, temporary file links or raw webhook bodies.
- Existing verification-record columns support the migration; no schema migration is required.
- Dojah sandbox test values: BVN `22222222222`; NIN `70123456789`. No real identity data in sandbox.
- FR-04/FR-05 remain partial until both sandbox journeys, negative/status cases, signed webhook delivery and KYC eligibility tests pass. Production support in code is not live approval.

See `docs/PHASE_2_DOJAH_KYC_SETUP.md` for setup, test matrix and production gates.


### FR-08 expected salary preference — clear operation follow-up

The expected salary day and month-end calculation were already present in the salary settings model, service and authenticated GET/PUT API. This follow-up closes the missing clear operation with authenticated `DELETE /api/v1/salary-account/settings`. Clearing deletes only the user's `salary_settings` preference row; it does not mutate salary accounts, incoming payment events, ledger journals, split rules or split executions. The route is user-scoped and requires an active account and verified email, consistent with the existing salary-settings access policy.

Automated regression coverage includes clearing and subsequent retrieval, cross-user isolation, unauthenticated rejection, and the existing day 1–31, current-day, next-month, February and leap-year date calculations. No database migration is required because `salary_settings.expected_salary_day` and its 1–31 database constraint were introduced by the existing salary-account migration.


### FR-24 transactional notification implementation — 2026-12-12

Branch: `feat/transactional-notification-coverage`

Backend changes:
- Added `notification_preferences` with three customer-controlled optional email settings: salary received, successful disbursement receipts and monthly split summaries. Defaults are enabled for customers with no saved preference row.
- Added authenticated `GET` and `PUT /api/v1/notifications/preferences`. Mandatory email categories are returned as read-only metadata and cannot be disabled through these settings.
- Extended the existing transactional email outbox and application-lifespan worker to consume notification email events as well as auth verification/password-reset events. Existing authenticated SMTP, staging/production STARTTLS, retry/backoff and payload-clearing behavior is retained.
- Final mapped Dojah verification states create an in-app notification and mandatory email in the same database transaction as the verified webhook state transition. Raw identity identifiers and provider payloads are not included.
- Confirmed salary receipts queue optional salary-received email.
- Corrected an existing payout accounting notification defect: successful payout settlement had been emitting a “transfer reversed” notification. It now emits a successful-disbursement notification and receipt; definitive failed payouts and provider-confirmed reversals emit distinct mandatory service notices.
- Successful disbursement receipts include internal transaction reference, amount/currency, beneficiary display name, bank, masked account last four digits, provider reference where available, recorded provider fee and confirmation timestamp. Full account numbers and raw provider failure messages are excluded.
- Added an idempotent monthly summary generator using posted salary-receipt ledger credits, persisted split execution totals and payouts whose current status is successful. It creates an in-app summary and optional email outbox event once per user/currency/month.
- Added `docs/NOTIFICATION_OPERATIONS.md` with endpoint contract, event mapping, preference policy, worker behavior and monthly command.

Remaining deployment/acceptance requirements:
- SMTP sandbox delivery and rendering for each new template have not yet been externally verified.
- An approved monthly scheduler must invoke `python -m app.workers.monthly_split_summaries` after month close. No new paid Render Cron service or deployment setting was created.
- Push/SMS channels, bounce webhooks and customer-visible email delivery status are not implemented; only email and in-app notifications are currently supported.
- CI must pass before this branch is considered ready for merge. Passing automated tests does not establish external email delivery acceptance.


Verification evidence for branch `feat/transactional-notification-coverage`, commit `2db978b5cdb48a316057af39a61298feabc5313f`:
- GitHub Actions backend suite: **515 passed, 10 skipped, 6 warnings**.
- Python application and migration compilation passed.
- Alembic has one upgrade head; PostgreSQL migrations applied successfully.
- PostgreSQL concurrency regression tests passed.
- Dependency vulnerability audit and CycloneDX SBOM generation passed.
- SMTP sandbox delivery and monthly scheduler activation remain external operational acceptance items; neither is claimed complete.


### Administrator account recovery and profile follow-up — 2026-12-12

The backend-only administrator account management routes now include:

- `GET /api/v1/admin/profile`: returns the authenticated administrator's own ID, email, assigned role, active status and account timestamps. It does not expose password hashes, MFA secrets, recovery tokens or session tokens.
- `POST /api/v1/admin/password/change`: requires the current password and a fresh, non-replayed TOTP code. A successful change revokes every active administrator session and refresh token and invalidates outstanding recovery tokens.
- `POST /api/v1/admin/password/forgot`: returns the same response whether or not an active administrator email exists. It is IP- and account-rate-limited, stores only a hash of a random one-time token, and queues the encrypted token through the existing authenticated SMTP outbox.
- `POST /api/v1/admin/password/reset`: requires the one-time emailed token, a new password of at least 12 characters and a fresh TOTP code. Tokens expire, are single-use, and are invalidated after reset. Successful reset revokes all active sessions and refresh tokens.

Administrator recovery email is delivered through the same transactional email worker and SMTP sandbox configuration as the other authentication emails. The worker clears the encrypted token payload after successful or terminal delivery handling. The reset flow deliberately requires the administrator's existing authenticator-app MFA factor; loss of both password and MFA requires a separately authorized, audited out-of-band recovery by the platform security owner. No MFA bypass or self-service role escalation is provided.

The administrator's email address and role remain provisioned identity attributes and are intentionally not editable through self-service. Changes to either require controlled out-of-band administration and an audit trail. This closes the backend profile-read and password-settings/recovery paths without introducing an unverified email-change workflow.

These changes complete the backend implementation foundation for FR-29 recovery and FR-33 profile/password settings. Final acceptance still requires CI, Mailtrap Sandbox receipt verification for the admin recovery template, and an operational review of the out-of-band MFA recovery process. Frontend work remains out of scope.
