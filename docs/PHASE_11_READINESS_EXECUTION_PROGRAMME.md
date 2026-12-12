> **Provider migration notice (December 2026):** This document contains historical provider assumptions and is not an operational guide for the current integration. PaySplit has selected Monnify. The implemented Monnify scope is Sandbox DVA provisioning, read-only DVA reconciliation, and bank name enquiry. Incoming payment notifications are queued for server-side verification; they do not post salary funds. Disbursement dispatch remains disabled. Do not use any HePaid/Paystack credentials, endpoints, environment variables or instructions below for current deployments. Revalidate legal, settlement, safeguarding, fee and regulatory assumptions against the actual Monnify contract and bank/custody arrangements before production.

# PaySplit Phase 11 — Readiness Execution Programme

**Reviewed:** 2026-12-11  
**Environment:** Restricted demo only  
**Production decision:** **NO-GO — NOT APPROVED**

This programme converts the existing Phase 11 checklist into an executable evidence and approval process. It is not legal advice, a regulatory opinion, a licence, provider approval, independent audit or production sign-off.

## 1. Non-negotiable release policy

PaySplit remains a development/demo system until every blocking row in PHASE_11_EVIDENCE_REGISTER.csv has a uniquely identified evidence artefact, accountable owner, independent reviewer, dated decision, scope, expiry/review date and evidence location.

A project-authored document is not external approval. Sandbox success is not production approval. Passing automated tests is not legal, compliance, financial or security sign-off.

No production funds, live KYC, live collection, live payout, production provider credentials or real-customer financial use are authorised by this programme.

Keep all financial gates false:
- HEPAID_LIVE_API_AVAILABLE=false
- HEPAID_BALANCE_HELD_SETTLEMENT_CONFIRMED=false
- PAYOUT_LIVE_ENABLED=false
- PAYOUT_FUNDING_CONFIRMED=false

The hosted Render service remains a restricted demo: providers disabled, synthetic data only, automatic deployment off.

## 2. Critical decision principles

1. Classify the actual activity, not the product label. Counsel must assess the legal entity, contracts, customer journey, control of funds, wallet balances, payment initiation and transfer activity.
2. Do not assume a provider's licence authorises PaySplit to perform regulated activities outside the approved partner/outsourcing model.
3. A virtual-account credit proves the payment rail/account destination, not necessarily employer-originated salary. Default to unclassified/held until a lawful, approved classification policy and evidence exist.
4. Ledger balances are not proof of safeguarded or available funds. Reconcile to provider statements and legally designated settlement/custody accounts.
5. Enforce separation of duties: maker, checker, reconciler and close approver must not be one unchecked actor.
6. Minimise identity and financial data. Document controller/processor roles and cross-border transfers. Do not retain raw NIN/BVN/selfie artefacts without approved legal basis and contractual need.
7. Reopen gates after material changes to entity, product, funds flow, provider, data location, KYC, terms, ledger or settlement model.

## 3. Workstreams and acceptance criteria

### WS-01 — Corporate identity and regulatory perimeter
**Accountable:** Legal counsel and accountable executive.

Required: CAC/entity and ownership records; frozen product/funds-flow fact sheet; written Nigerian legal opinion addressing each entity and activity; decision on licence, regulated partner, agency or outsourced technology route; CBN/partner clarification where counsel considers it necessary; board-approved permitted/prohibited activities.

**Pass:** counsel identifies applicable instruments and the exact regulatory perimeter, names the entity responsible for each regulated function, and documents every required licence, approval, partner or variation. Unresolved custody/control of funds is a hard stop.

### WS-02 — Regulated partner, custody and settlement
**Accountable:** Finance/Operations and Legal.

Required: executed agreements; current licence evidence for the exact contracting entity; funds-flow diagram; responsibility matrix; account ownership and control; custody/safeguarding/segregation; settlement timing/finality; fees, reserves, refunds, reversals, insolvency treatment and statement access; daily reconciliation SOP.

**Pass:** counsel and partner confirm the model in writing; actual account/provider configuration matches the agreement; Finance independently reconciles customer liabilities to external funds.

### WS-03 — HePaid
**Accountable:** Provider owner and Finance.

Obtain written PaySplit entity KYB and production approval; production virtual-account and transfer product availability; balance-held settlement and available-funds/finality semantics; direct-split incompatibility resolution; transaction limits, fees, cut-offs, reserves, lifecycle, idempotency, reversal and failure rules; statement exports; webhook retry/signature/replay guarantees; SLA, escalation, continuity, executed contract and DPA.

Sandbox acceptance must cover successful/duplicate/invalid/stale/unknown credits, payout success/failure/reversal, fee treatment, timeout and unknown-outcome reconciliation. Independently reconcile the test ledger to provider statements.

**Pass:** provider authorises the actual production use case in writing, tests match contract semantics, and Finance signs reconciliation. Sandbox results alone do not pass production approval.

### WS-04 — Dojah KYC
**Accountable:** Compliance owner.

Obtain Dojah KYB and production approval; separate live NIN/BVN EasyOnboard widget configuration evidence; selfie/liveness settings; result semantics; test verified, review, mismatch, not-found, underage, face mismatch, liveness failure, timeout, duplicate and invalid webhook cases; DPA, subprocessors, data location, retention/deletion and support terms; approved notices/consent and manual-review process.

**Pass:** Compliance and Privacy approve the data flow and customer experience; Dojah approves production use; negative tests deny financial operations for incomplete or failed verification.

### WS-05 — AML/CFT and fraud
**Accountable:** Appointed Compliance Officer / regulated partner.

Required: business-wide ML/TF/PF risk assessment for salary inflows, third-party credits, beneficiary payouts, mule activity, account takeover, structuring and sanctions evasion; counsel-approved applicability matrix for Money Laundering (Prevention and Prohibition) Act 2022, Terrorism (Prevention and Prohibition) Act 2022, NFIU requirements and applicable CBN rules; customer risk rating and EDD; PEP/sanctions screening; transaction monitoring; alert triage; suspicious-activity escalation/reporting allocation; recordkeeping; freeze/restrict process; staff training and independent testing.

**Pass:** regulated reporting entity and escalation lines are clear; synthetic scenarios are tested; alerts have owners/SLAs; Compliance approves the operating procedure.

### WS-06 — Data protection and privacy
**Accountable:** DPO / Privacy Lead.

Required: data inventory and processing register; controller/processor/joint-controller analysis for PaySplit, HePaid, Dojah, Render, Neon, email and monitoring; lawful basis per purpose; public privacy notice; rights and complaint workflows; DPIA decision and DPIA where required/warranted; cross-border data map and transfer safeguards; vendor DPAs/subprocessors/breach terms; retention/deletion schedule; data breach response; NDPC applicability decision under the NDP Act and GAID 2025, including major-importance registration, DPO and audit-return obligations where applicable.

**Pass:** Privacy/Legal approve lawful bases, notices, vendor terms, transfer mechanism, retention and NDPC applicability; required registration and filings are evidenced. Do not invent retention periods or assume a threshold without checking current NDPC rules.

### WS-07 — Finance and accounting
**Accountable:** Finance Controller.

Required: approved chart of accounts and accounting policy for customer funds, PaySplit revenue, fees, reserves, refunds, reversals and unclaimed funds; professional opinion on customer balance treatment; daily provider-to-ledger-to-settlement reconciliation; maker/checker journal adjustment and payout funding controls; independent close review.

**Pass:** representative test-period reconciliation has no unexplained material difference; residual items have owners and actions; Finance signs off. Never edit posted historical journals; correct through approved reversing/adjusting entries.

### WS-08 — Security and infrastructure
**Accountable:** Security Lead and Engineering Lead.

Required: production architecture/data-flow and threat model; independent penetration test and retest covering auth, recovery, IDOR, tenant isolation, webhooks, replay, idempotency, payout lifecycle, admin/MFA, rate limits, secrets and data leakage; remediation register; managed secret store and rotation; least-privilege runtime DB role separate from migration owner; encrypted backups and RPO/RTO; witnessed restore test; monitoring and alert routes; representative load/resilience test against approved SLOs; incident/DR exercises; reviewed SBOM and release provenance.

**Pass:** independent reviewers sign off; no unresolved critical/high vulnerabilities absent an authorised independent risk decision; runtime DB privilege tests, restore drill, monitoring and SLO evidence pass.

### WS-09 — Customer protection and support
**Accountable:** Product Owner, Legal and Support Lead.

Required: approved terms, privacy notice, fee schedule and plain-language product limitations; salary-source classification and unclassified-credit treatment; split timing, insufficient funds, residual balances, payout fees, failure, reversal and downtime disclosures; complaint/dispute process and escalation; support scripts and training; cancellation, closure and data-rights procedures.

**Pass:** Legal and Product approve customer-facing material; support workflow is tested. No unsupported promise of payroll origin or guaranteed execution timing.

### WS-10 — Operational ownership and incident readiness
**Accountable:** Operations Lead.

Assign named primary and deputy for provider escalation, collection exceptions, payout exceptions, reconciliation, finance close, AML alerts, complaints, privacy/security incidents, deployment, backup and on-call. Establish RACI, control calendar, restricted contact sheet and tabletop exercises for provider outage, unknown payout, missing settlement, compromised key, database outage, account takeover and data breach.

**Pass:** no critical control is unassigned or dependent on one person without deputy; exercises and remediation actions are recorded.

### WS-11 — PRD acceptance and metrics
**Accountable:** Product Owner.

Required: traceability matrix for every Must-have requirement with test/evidence/environment/date/reviewer; synthetic end-to-end acceptance from signup through verification, salary account, incoming credit classification, split, ledger, payout, reconciliation and receipt; metric dictionary with numerator/denominator/exclusions/source/cohort/window/owner; sandbox baselines clearly distinguished from production outcomes; launch/stop thresholds and kill-switch criteria.

**Pass:** every Must-have has pass evidence or approved deferred scope; thresholds have owners; no unclassified credit is automatically split.

## 4. Gate sequence

| Gate | Exit condition | Dependencies |
|---|---|---|
| G0 — Scope | Entity, product and funds flow frozen for counsel | Product owner |
| G1 — Legal perimeter | Written opinion and regulatory/partner route | G0 |
| G2 — Custody/partner | Executed partner and custody/settlement model | G1 |
| G3 — Provider | HePaid and Dojah approvals and acceptance | G1, G2 |
| G4 — Control framework | AML, privacy, terms, accounting and operations approved | G1–G3 |
| G5 — Technical assurance | Pen test, DB roles, backup/restore, monitoring and load evidence | G0–G4 |
| G6 — Product acceptance | Must-have traceability and end-to-end acceptance | G3–G5 |
| G7 — Final go/no-go | All gates approved; executive decision recorded | G0–G6 |

Implementers cannot approve their own controls. Conditional approvals must identify conditions, owner, expiry and whether they block funds movement. Conditions touching licensing, custody, safeguarding, AML, privacy legality, provider approval or settlement are hard stops.

## 5. Immediate execution order

1. Assign legal counsel, regulated-partner contact, compliance owner, finance controller, privacy lead, independent security reviewer and operations lead. Record unstaffed roles as UNASSIGNED.
2. Freeze a one-page product/funds-flow fact sheet for counsel.
3. Obtain a written preliminary regulatory-perimeter opinion before committing to a custody or wallet model.
4. Obtain HePaid written settlement/product capability and contract evidence.
5. Obtain Dojah EasyOnboard enablement, KYB, production and privacy documentation.
6. Complete data inventory and NDPC applicability review before real-person onboarding.
7. Build reconciliation and incident evidence using synthetic transactions.
8. Run independent technical assurance in an isolated environment.
9. Complete PRD traceability and final release decision pack.

## 6. External primary-source reference register

Starting points only. Counsel must verify current consolidated instruments, amendments, applicability and effective dates at review time.

- CBN Payments System Supervision: https://www.cbn.gov.ng/PaymentsSystem/
- CBN Payment Service Providers register: https://www.cbn.gov.ng/PaymentsSystem/PSPs.html
- CBN 2020 New Licence Categorisations circular: https://www.cbn.gov.ng/out/2020/ccd/categorization%20of%20psps.pdf
- NFIU Laws and Regulations: https://www.nfiu.gov.ng/LawsAndRegulations
- Nigeria Data Protection Act 2023: https://ndpc.gov.ng/wp-content/uploads/2024/03/Nigeria_Data_Protection_Act_2023.pdf
- NDPC NDP Act GAID 2025: https://ndpc.gov.ng/wp-content/uploads/2025/03/NDP-ACT-GAID-2025-MARCH-20TH.pdf
- NDPC Guidance Notice on registration of controllers/processors of major importance: https://ndpc.gov.ng/wp-content/uploads/2026/01/NDP-ACT-GAID-2025-MARCH-20-1.pdf

## 7. Review cadence and completion

Review the register weekly while gates are open. Reopen relevant gates after material product, entity, funds-flow, provider, data-location, KYC, terms, ledger or regulatory changes. Preserve superseded evidence and decisions. Never put secrets, full identity numbers, bank account numbers or customer records in the repository.

Phase 11 is complete only when every release-blocking evidence row is independently approved and the final go/no-go decision is recorded. Until then the status remains **NOT APPROVED FOR PRODUCTION**.
