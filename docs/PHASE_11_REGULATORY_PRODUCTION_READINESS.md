> **Provider migration notice (December 2026):** This document contains historical provider assumptions and is not an operational guide for the current integration. PaySplit has selected Monnify. The implemented Monnify scope is Sandbox DVA provisioning, read-only DVA reconciliation, and bank name enquiry. Incoming payment notifications are queued for server-side verification; they do not post salary funds. Disbursement dispatch remains disabled. Do not use any HePaid/Paystack credentials, endpoints, environment variables or instructions below for current deployments. Revalidate legal, settlement, safeguarding, fee and regulatory assumptions against the actual Monnify contract and bank/custody arrangements before production.

# PaySplit v1.2 — Phase 11 Regulatory and Production Readiness

**Status: NOT APPROVED FOR PRODUCTION**

This document is the Phase 11 evidence register and operational readiness checklist for the approved PaySplit v1.2 PRD. It is an engineering preparation artifact. It is not legal advice, a regulatory opinion, a licence, a provider approval or a production sign-off.

PaySplit must not represent itself as licensed or compliant based only on this document or repository tests. A qualified Nigerian financial-services lawyer, the relevant regulated partner and the designated compliance owner must determine the applicable regulatory perimeter and approve the operating model.

## 1. Product and funds-flow description for review

The proposed PaySplit v1 product:

1. Onboards a customer and verifies email, profile and identity/KYC eligibility.
2. Requests a dedicated NGN virtual salary collection account from HePaid.
3. Receives a HePaid webhook notification for an incoming virtual-account credit.
4. Verifies the transaction against HePaid before any salary receipt is posted.
5. Records the receipt in PaySplit's double-entry ledger.
6. Executes the customer's approved split rules against the verified receipt.
7. Reserves amounts for Wallet allocations and beneficiary payouts.
8. Initiates beneficiary transfers through HePaid and reconciles provider-confirmed outcomes.
9. Presents balances and statements derived from posted ledger entries.

The intended design depends on **balance-held settlement**. HePaid direct-split settlement is not compatible with the current PaySplit ledger and payout-reservation model. A provider webhook, a virtual-account number, a provider API key or a ledger balance is not by itself proof that PaySplit has legal custody of funds or that funds are available for payout.

## 2. Regulatory perimeter and legal sign-off

| Review area | Questions for qualified Nigerian counsel / compliance owner | Required evidence | Status |
|---|---|---|---|
| Entity and business model | Which entity contracts with customers? What regulated activities does the proposed flow constitute? | Written regulatory-perimeter opinion | BLOCKED |
| CBN perimeter | Does collection, holding, payment initiation, wallet-like stored value, transfer or payment service activity require a licence or regulated partner? Which party performs each regulated function? | Counsel opinion and applicable licence/partner evidence | BLOCKED |
| Partner model | Which regulated institution is responsible for safeguarding/custody, settlement, payment execution, customer funds and regulatory reporting? | Executed partner agreement and responsibility matrix | BLOCKED |
| Funds custody and safeguarding | Where are customer funds held legally and operationally? Are funds segregated? Who controls withdrawals, reconciliation and insolvency treatment? | Funds-flow diagram, account structure and legal sign-off | BLOCKED |
| Consumer protection | Are customer disclosures, fees, terms, complaints, error resolution, refunds, reversals and service limitations accurate and approved? | Approved terms, privacy notice, fee schedule and complaint procedure | BLOCKED |
| AML/CFT and sanctions | Who performs customer due diligence, sanctions/PEP screening, transaction monitoring, suspicious-activity escalation and recordkeeping? | Approved AML/CFT policy, partner allocation and escalation SOP | BLOCKED |
| Data protection | What are the controller/processor roles, lawful bases, consent requirements, data-subject rights, breach process and retention periods? | Data inventory, DPIA where required, DPA and privacy review | BLOCKED |
| Cross-border processing | Where are HePaid, Dojah, email, monitoring and hosting data processed? What transfer safeguards and notices apply? | Data-flow map and approved transfer assessment | BLOCKED |
| Tax and accounting | What tax, fee, revenue recognition and customer-funds accounting treatment applies? | Professional tax/accounting opinion and chart-of-accounts approval | BLOCKED |
| Age and eligibility | What minimum age, supported jurisdictions and identity requirements apply? | Approved customer eligibility policy | BLOCKED |

Do not infer a licensing category from the product name or from another fintech's business model. Counsel must assess the actual entity, contracts, funds flow, services and partner responsibilities.

## 3. Provider approval and contractual evidence

### HePaid

Required before production:

- Written confirmation that PaySplit's organisation is approved for production virtual accounts and beneficiary transfers.
- Written confirmation of the supported balance-held settlement model and evidence that the organisation is not configured for incompatible direct-split settlement.
- Production API availability, account limits, NGN coverage, bank coverage, fees and transaction limits.
- Exact settlement finality and available-funds semantics.
- Virtual-account credit and payout status lifecycle definitions.
- Failed-transfer, reversal, refund and fee treatment.
- Authenticated funding, collection and payout statements sufficient for independent reconciliation.
- Webhook signing, timestamp tolerance, event replay, retry and delivery guarantees.
- Support contacts, incident escalation, operational SLA and business continuity arrangements.
- Executed contract, data-processing terms and approved production credentials.

### Dojah

Required before production:

- Approved Dojah KYB and live Hosted KYC flow configuration.
- Separate published live NIN and BVN widget IDs, plus the live `kyc_widget` webhook subscription secret. Do not assume a separate webhook secret per widget; use the secret issued for the relevant Dojah webhook subscription and keep Sandbox and Live credentials separate.
- Written confirmation of selfie/liveness configuration and result semantics.
- Data-processing agreement, subprocessors, data residency/transfer details and retention/deletion policy.
- Approved customer notices/consent and handling of manual-review, mismatch and re-verification cases.
- Provider support and incident escalation contacts.

Sandbox acceptance is not production approval. Dojah Sandbox must not be used with real people's identity details.

## 4. Security, privacy and technical controls

| Control | Minimum release evidence | Status |
|---|---|---|
| Authentication and account recovery | Tested registration, email verification, password reset, session expiry/revocation and rate limits | PARTIAL |
| KYC and financial eligibility | Provider-backed KYC/liveness test and negative authorization matrix for every restricted route | BLOCKED |
| Object-level authorization | Cross-user IDOR tests for every account, beneficiary, wallet, split, receipt and statement resource | PARTIAL |
| Secrets | Managed secret store, service-scoped access, rotation/revocation procedure and no repository leakage | BLOCKED |
| Encryption | Production encryption keys, key ownership, backup and rotation/recovery test | BLOCKED |
| Webhooks | Raw-body signature verification, timestamp tolerance, event dedupe, replay and malformed-input tests | IMPLEMENTED FOUNDATION; provider acceptance pending |
| Ledger integrity | Balanced journal invariants, immutable financial references and independent accounting review | PARTIAL |
| Payout safety | Durable attempts, idempotency, unknown-outcome reconciliation, no blind retries and disabled-by-default dispatch | IMPLEMENTED FOUNDATION; provider acceptance pending |
| Admin security | MFA, least privilege, immutable audit evidence, production network restrictions and recovery procedure | PARTIAL |
| Database privilege separation | Runtime role cannot own schema, alter migrations or mutate append-only audit records | BLOCKED |
| Dependency and build integrity | Audited locked dependency set, SBOM, repeatable build and artifact retention | PARTIAL |
| Penetration testing | Independent test covering auth, IDOR, webhook, payout, admin, secrets and data leakage | BLOCKED |
| Performance and resilience | Representative load, provider timeout, queue backlog, database failover and recovery tests | BLOCKED |
| Backup and restore | Encrypted backups, defined RPO/RTO and witnessed restore drill | BLOCKED |

The Phase 9 security runbook provides implementation guidance. Its existence is not proof that production infrastructure has been configured.

## 5. Operational ownership and daily controls

Before any customer funds are accepted, assign named accountable owners (not just teams) for:

- Provider relationship and HePaid operational escalation.
- Incoming collection exception queue.
- Payout exception and unknown-outcome queue.
- Daily provider-to-ledger and ledger-to-bank/settlement reconciliation.
- Finance close and approval of reconciling items.
- AML/CFT alerts and suspicious-activity escalation.
- Customer support, complaints and error resolution.
- Security incidents, privacy incidents and breach notifications.
- Production deployment, rollback, backups and on-call response.

### Daily financial close

The approved daily close procedure must reconcile, by currency and provider:

1. HePaid virtual-account credits and verified transactions.
2. PaySplit incoming-payment events and salary receipt journals.
3. Customer Salary Account and Wallet ledger balances.
4. Split allocations and payout reservations.
5. HePaid initiated transfers and final transfer lookup results.
6. Provider fees, failed-transfer returns and reversals.
7. Provider funding/settlement statements and actual settlement-account balances.

Every unmatched, duplicate, amount/currency mismatch, delayed, unknown or reversed item must have an owner, age, reason, next action and immutable audit trail. No silent balance edits or unapproved journal adjustments are permitted.

### Incident scenarios to rehearse

- HePaid API or webhook outage.
- Invalid or replayed webhook.
- Provider timeout after a transfer POST.
- Provider reports success but settlement evidence is absent or inconsistent.
- Duplicate salary credit or payout instruction.
- Delayed, failed or reversed payout.
- Database outage, queue backlog or worker crash.
- Compromised provider key or webhook signing secret.
- Customer account takeover or administrator compromise.
- Personal-data breach or unauthorised disclosure.

Each exercise must record detection, containment, customer impact, provider escalation, ledger reconciliation, recovery and post-incident actions.

## 6. Production configuration gate

The following flags must remain disabled until every prerequisite is evidenced, reviewed and approved:

```dotenv
HEPAID_LIVE_API_AVAILABLE=false
HEPAID_BALANCE_HELD_SETTLEMENT_CONFIRMED=false
PAYOUT_LIVE_ENABLED=false
PAYOUT_FUNDING_CONFIRMED=false
```

Do not set these values to true merely to pass a test or start a worker. The balance-held confirmation must reflect written provider evidence and the actual organisation configuration. The payout funding flag must be approved by the designated finance/operations owner after confirming the funding source and settlement path.

Production must also use:

- HePaid production credentials and production base URL only after provider approval.
- Dojah live credentials and live flows only after Dojah KYB and PaySplit approvals.
- Managed secret storage; no production secrets in `.env`, source control, CI output or chat.
- Production-grade database backups, least-privilege runtime credentials and reviewed migrations.
- Registered HTTPS webhooks with verified signatures and monitored delivery.
- Monitored workers, dead-letter/review queues, alerting and documented on-call ownership.

## 7. Release decision register

A production release requires all rows below to be marked APPROVED with an evidence reference, reviewer, approval date and accountable owner.

| Gate | Required approver | Current state |
|---|---|---|
| Product requirements and Must-have acceptance | Product owner | OPEN |
| HePaid production account and contract | HePaid + provider owner | BLOCKED |
| Balance-held funds flow and settlement | HePaid + Finance/Operations | BLOCKED |
| Nigerian regulatory perimeter and partner model | Qualified counsel + regulated partner | BLOCKED |
| AML/CFT and sanctions controls | Compliance owner / regulated partner | BLOCKED |
| Data protection and privacy | Privacy lead / qualified counsel | BLOCKED |
| Dojah live KYC/KYB and data terms | Dojah + Compliance | BLOCKED |
| Accounting and daily reconciliation | Finance owner / independent reviewer | BLOCKED |
| Security and penetration testing | Security reviewer | BLOCKED |
| Performance, backup and incident drills | Engineering/Operations | BLOCKED |
| Customer terms, disclosures and support | Product + Legal + Support | BLOCKED |
| Final production go/no-go | Accountable executive and required control owners | NOT APPROVED |

## 8. Definition of done

Phase 11 is not complete until:

- The legal and regulatory perimeter is documented by qualified counsel.
- The regulated partner, custody and settlement responsibilities are contractually clear.
- HePaid and Dojah production capabilities are approved and independently tested.
- The funds-flow, accounting and reconciliation model is signed off.
- AML/CFT, fraud, privacy, customer support and incident-response procedures are approved and staffed.
- Production security, access controls, secrets, monitoring, backups and recovery have passed review.
- Every Must-have PRD acceptance criterion has traceable pass evidence.
- Product, engineering, security, finance/operations, provider and legal/compliance approvers have recorded their sign-offs.

Until then, PaySplit remains a development/sandbox system. No production money movement is authorised by this readiness document.


---

## 9. Regulatory source review addendum — 11 December 2026

This addendum records primary-source issues identified during Phase 11 execution planning. It is a research aid for qualified Nigerian counsel, not an interpretation or legal opinion.

### CBN licensing and customer-funds perimeter

The CBN's published 9 December 2020 circular on New Licence Categorisations for the Nigerian Payments System states that only Mobile Money Operators are permitted to hold customer funds; the listed PSSP and switching/processing categories do not themselves carry that permission. The circular and Appendix 1 should be reviewed against all subsequent instruments and the actual PaySplit operating model.

This is directly material because PaySplit's proposed customer-facing wallets, ledger balances, balance-held settlement and beneficiary transfers may raise questions about who legally holds or controls customer funds. Counsel must determine whether PaySplit can operate the proposed model through an appropriately authorised partner, whether PaySplit's own activities require authorisation, and how customer funds must be legally held and safeguarded. Do not assume that HePaid's authorisation or contract alone resolves PaySplit's own regulatory perimeter.

Primary source: https://www.cbn.gov.ng/out/2020/ccd/categorization%20of%20psps.pdf

CBN's current Payments System Supervision page and Payment Service Providers register should also be checked during counsel review:
- https://www.cbn.gov.ng/PaymentsSystem/
- https://www.cbn.gov.ng/PaymentsSystem/PSPs.html

### AML/CFT applicability

The NFIU publishes the Money Laundering (Prevention and Prohibition) Act 2022, Proceeds of Crime (Recovery and Management) Act 2022, Terrorism (Prevention and Prohibition) Act 2022 and related laws/regulations. Counsel and the regulated partner must map the obligations to each legal entity and role in the funds flow, including customer due diligence, monitoring, suspicious transaction escalation/reporting, recordkeeping and sanctions.

Primary source: https://www.nfiu.gov.ng/LawsAndRegulations

### Data protection and cross-border processing

The Nigeria Data Protection Act 2023 includes requirements concerning cross-border transfers and registration of data controllers/processors of major importance. NDPC's NDP Act General Application and Implementation Directive (GAID) 2025 provides further implementation measures, including compliance audits, registration, DPO and reporting obligations where applicable. NDPC has also issued a guidance notice on registration of data controllers/processors of major importance.

PaySplit must document its own role and assess each provider and infrastructure vendor's role, data location, onward transfers, transfer mechanism, lawful basis, retention and deletion. Do not assume that using an international cloud or identity provider is automatically prohibited or automatically compliant; obtain a documented assessment under the Act and current NDPC guidance.

Primary sources:
- https://ndpc.gov.ng/wp-content/uploads/2024/03/Nigeria_Data_Protection_Act_2023.pdf
- https://ndpc.gov.ng/wp-content/uploads/2025/03/NDP-ACT-GAID-2025-MARCH-20TH.pdf
- https://ndpc.gov.ng/wp-content/uploads/2026/01/NDP-ACT-GAID-2025-MARCH-20-1.pdf

### Execution artefacts

The following documents operationalise the Phase 11 checklist:
- `docs/PHASE_11_READINESS_EXECUTION_PROGRAMME.md`
- `docs/PHASE_11_EVIDENCE_REGISTER.csv`
- `docs/PHASE_11_OPERATIONAL_CONTROL_TEMPLATES.md`

All evidence rows remain OPEN until actual evidence is received and independently approved. This addendum does not change the production decision: **NOT APPROVED FOR PRODUCTION**.
