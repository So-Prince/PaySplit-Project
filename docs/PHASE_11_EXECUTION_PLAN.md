# Phase 11 — Regulatory and Production Readiness Execution Plan

**Status:** Internal readiness implementation in progress  
**Production decision:** NOT APPROVED  
**Scope:** Turn the existing readiness checklist into owned work, controlled evidence and explicit release gates.

> This is an engineering and governance work product, not legal advice, a Nigerian regulatory opinion, a licence, provider confirmation, audit certificate or production approval. External conclusions must come from qualified and authorised parties.

## 1. Completion model

Track each item as NOT_STARTED, IN_PROGRESS, INTERNAL_READY, EXTERNAL_PENDING, APPROVED, BLOCKED or NOT_APPLICABLE. NOT_APPLICABLE requires a written rationale and approval. A document describing a control is not proof that it operates.

## 2. Workstreams and exit evidence

| ID | Workstream | Internal implementation | Required independent evidence | Release impact |
|---|---|---|---|---|
| R11-01 | Legal and regulatory perimeter | Accurate product/funds-flow pack; entity and service inventory | Written Nigerian counsel opinion; regulated-partner position and applicable authorisation evidence | Hard blocker |
| R11-02 | HePaid contract and settlement | Provider acceptance matrix; collection/payout evidence templates | Executed agreement; written balance-held confirmation; production capability, fees, limits, finality and statement evidence | Hard blocker |
| R11-03 | Ninja KYC | Data-flow and KYC state mapping; sandbox acceptance record | KYB, live flow configuration, liveness semantics, DPA and support terms | Hard blocker |
| R11-04 | AML/CFT, fraud and sanctions | Draft control framework, escalation workflow and responsibility matrix | Approved policy, named compliance owner and partner allocation | Hard blocker |
| R11-05 | Privacy and data protection | Data inventory, processing map, retention schedule proposal, rights/breach workflows | Counsel/privacy review, controller/processor allocation, vendor terms and required assessments | Hard blocker |
| R11-06 | Accounting and reconciliation | Daily-close procedure, ledger-to-provider mapping, exception register | Independent accounting review; verified provider statements and signed reconciliation samples | Hard blocker |
| R11-07 | Security and infrastructure | Runtime/migration role plan, secret inventory, monitoring, incident and recovery procedures | Independent penetration test/retest; production infrastructure review; witnessed backup restore | Hard blocker |
| R11-08 | Resilience and capacity | SLO proposal, load/recovery test plan, operational alerts | Representative test results and approved thresholds | Hard blocker |
| R11-09 | Customer terms and support | Draft disclosure inventory, complaint and error-resolution workflow | Approved terms, privacy notice, fee schedule, support SLA and complaint process | Hard blocker |
| R11-10 | Governance and release | Decision register, RACI, change/release checklist | Named accountable approver and signed go/no-go record | Hard blocker |

## 3. Responsibility assignment

Names must be entered before production. Do not assign a person to a regulated or professional role merely because they are available.

| Activity | Accountable | Responsible | Consulted | Evidence approver |
|---|---|---|---|---|
| Product scope and Must-have acceptance | Product owner | Product/engineering | Operations, counsel, partner | Product owner |
| Regulatory perimeter and partner model | Entity executive/board | Qualified Nigerian counsel | Regulated partner, compliance, product | Counsel + executive |
| AML/CFT and sanctions | Regulated entity/partner as contractually allocated | Designated compliance officer | Counsel, operations, HePaid | Compliance owner |
| HePaid technical and settlement acceptance | Executive/provider owner | Engineering + HePaid | Finance, operations, counsel | Finance/operations + provider owner |
| Ninja KYC and data processing | Entity executive | KYC owner + Ninja | Compliance, privacy counsel, engineering | Compliance/privacy owner |
| Ledger and daily close | Finance owner | Finance operations + engineering | HePaid, independent accountant | Finance owner |
| Security and incident response | Security owner/executive | Engineering/security operator | Privacy, operations, external tester | Independent security reviewer |
| Privacy and data-subject requests | Entity/controller representative | Privacy lead | Counsel, vendors, engineering | Privacy counsel/lead |
| Customer support and complaints | Operations owner | Support lead | Product, counsel, regulated partner | Operations owner |
| Final production go/no-go | Accountable executive/board | Release coordinator | All control owners | Required approvers recorded |

## 4. Hard production gates

All gates must be approved for the exact production entity, provider account, environment and release candidate.

1. **Legal perimeter:** written opinion covers entity, contracts, funds flow, custody, payment execution, wallet functionality, partner model and jurisdictions.
2. **Regulated partner:** executed agreement identifies safeguarding/custody, settlement, payment execution, support, reporting and incident responsibilities.
3. **HePaid:** production approval and balance-held model confirmed in writing; available-funds semantics, finality, fees, limits, reversals, statements and support SLA verified.
4. **Ninja:** KYB and live KYC/liveness configuration approved; data-processing and retention terms accepted.
5. **AML/CFT and fraud:** policy, screening/monitoring ownership, escalation, case management and recordkeeping approved and operational.
6. **Privacy:** data inventory, lawful bases, notices/consents, processor terms, cross-border transfer analysis, retention and rights workflows approved.
7. **Accounting:** chart of accounts, customer-funds treatment, provider reconciliation, daily close and exception ownership independently reviewed.
8. **Security:** production secrets, least-privilege database roles, MFA recovery, monitoring, penetration test and remediation retest approved.
9. **Resilience:** backups, restore, incident drills, provider outage handling, queue recovery and representative load test passed against approved SLOs.
10. **Customer operations:** terms, fees, disclosures, complaints, refunds/errors, support channels and escalation arrangements approved.
11. **PRD acceptance:** every Must-have criterion has reproducible pass evidence or an explicitly approved scope exclusion.
12. **Release decision:** all approvers sign the same release candidate and production configuration snapshot.

A missing gate means NO-GO. Engineering cannot waive legal, provider, finance, compliance or independent security approval.

## 5. Evidence register

Store evidence in an access-controlled location. Do not commit confidential contracts, identity data, provider statements, secrets or penetration-test reports to a public repository.

| ID | Required evidence | Owner | Reviewer | Status |
|---|---|---|---|---|
| E11-001 | Counsel regulatory-perimeter opinion | Executive/counsel | Executive + compliance | EXTERNAL_PENDING |
| E11-002 | Executed regulated-partner agreement and responsibility matrix | Executive/partner | Counsel | EXTERNAL_PENDING |
| E11-003 | HePaid production approval and balance-held settlement confirmation | Provider owner | Finance + counsel | EXTERNAL_PENDING |
| E11-004 | HePaid fee, limits, finality, reversal and statement specification | Provider owner | Finance + engineering | EXTERNAL_PENDING |
| E11-005 | HePaid provider-backed collection and payout acceptance pack | Engineering | Finance + operations | BLOCKED pending provider test access |
| E11-006 | Ninja KYB, live flows, liveness and data terms | KYC owner | Compliance + privacy | EXTERNAL_PENDING |
| E11-007 | Approved AML/CFT, sanctions and fraud framework | Compliance | Counsel/regulated partner | EXTERNAL_PENDING |
| E11-008 | Data inventory, processing map and retention schedule | Privacy lead | Privacy counsel | IN_PROGRESS |
| E11-009 | Required privacy assessment and vendor DPAs | Privacy lead | Privacy counsel | EXTERNAL_PENDING |
| E11-010 | Accounting policy and independently reviewed chart of accounts | Finance | Independent accountant | EXTERNAL_PENDING |
| E11-011 | Redacted provider-to-ledger reconciliation sample | Finance | Independent reviewer | BLOCKED pending provider evidence |
| E11-012 | Production database privilege review | Engineering | Security reviewer | IN_PROGRESS |
| E11-013 | Secret inventory and rotation/recovery evidence | Security owner | Independent reviewer | IN_PROGRESS |
| E11-014 | Penetration test and remediation retest | Security owner | Independent tester | EXTERNAL_PENDING |
| E11-015 | Backup/restore and incident-exercise reports | Operations | Security + finance | NOT_STARTED |
| E11-016 | Representative load and resilience test | Engineering | Operations | NOT_STARTED |
| E11-017 | Approved terms, privacy notice, fee schedule and complaints procedure | Product/counsel | Executive + compliance | EXTERNAL_PENDING |
| E11-018 | Named operational owners and support escalation rota | Operations | Executive | NOT_STARTED |
| E11-019 | Must-have PRD acceptance report | Product owner | Engineering + product | IN_PROGRESS |
| E11-020 | Signed production go/no-go for release candidate | Executive | All gate owners | NOT_STARTED |

Each evidence record must include evidence ID, scope, entity/provider/environment, release commit, date, method, expected/observed result, exceptions, remediation owner, restricted evidence reference, preparer, independent reviewer, approval date and expiry/revalidation trigger.

## 6. Open product and governance decisions

| ID | Decision | Safe default until approved | Decision owner |
|---|---|---|---|
| D11-01 | Nigerian regulatory perimeter and partner model | No claim of licence/compliance; no customer funds | Counsel + executive |
| D11-02 | HePaid balance-held settlement for PaySplit organisation | Treat as unconfirmed; collection/payout disabled | HePaid + finance |
| D11-03 | Classification of verified virtual-account credits as salary | Hold/unclassified until approved classification rule | Product + compliance + partner |
| D11-04 | Customer-funds safeguarding and accounting treatment | No production custody or movement | Counsel + finance + partner |
| D11-05 | Data retention and deletion schedule | No automated retention policy inferred | Privacy counsel |
| D11-06 | RPO/RTO, SLO and operational coverage | No availability/capacity claims | Engineering + operations |

A verified VirtualAccount credit proves the incoming rail; it does not independently prove employer/payroll origin. Do not silently classify ambiguous credits as salary.

## 7. Demo and pre-production safety invariants

Preserve the following configuration in demo/pre-production:

    APP_ENV=demo
    DEBUG=false
    SALARY_ACCOUNT_PROVIDER=disabled
    PAYMENT_WEBHOOK_PROVIDER=disabled
    PAYOUT_PROVIDER=disabled
    HEPAID_LIVE_API_AVAILABLE=false
    HEPAID_BALANCE_HELD_SETTLEMENT_CONFIRMED=false
    PAYOUT_LIVE_ENABLED=false
    PAYOUT_FUNDING_CONFIRMED=false

These values are not to be changed to satisfy a checklist. Production configuration requires a separate review against approved evidence.

## 8. Phase 11 exit criteria

Phase 11 remains NOT APPROVED until every applicable hard gate is approved and no unresolved blocker remains. Internal documentation, unit tests, demo health checks and mocked provider tests cannot substitute for external approvals or real provider evidence.

**Current decision: NO-GO for production funds and customer onboarding. Safe demo use only.**
