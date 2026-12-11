# PaySplit — Counsel and Regulated-Partner Review Brief

**Purpose:** give qualified Nigerian counsel and prospective/appointed regulated partners a consistent factual product description and the questions requiring professional determination.

**Important:** This is not legal advice or a conclusion about which licence, approval or regulatory category applies. Do not use it as a customer disclosure or public compliance claim.

## 1. Proposed product and funds flow

PaySplit proposes to let a customer configure rules allocating incoming salary funds among savings destinations and payments to named beneficiaries:

1. Customer registration, email verification, profile completion and identity verification.
2. Creation of a dedicated NGN virtual account through HePaid.
3. Receipt of an incoming-credit notification.
4. Independent verification of the payment with HePaid.
5. Posting of a verified receipt to PaySplit's double-entry ledger.
6. Execution of customer-authorised allocation rules.
7. Reservation of beneficiary payout amounts and wallet allocations.
8. Initiation and reconciliation of beneficiary transfers through HePaid.
9. Customer access to balances, transactions, receipts and statements.

The design currently assumes balance-held settlement. A direct-split model is not compatible with the existing reservation and ledger design without a separately approved redesign. No production funds movement is enabled.

## 2. Questions requiring written professional determination

### A. Entity, activity and regulatory perimeter
- Which legal entity contracts with customers, and in which jurisdictions?
- Which activities are performed by PaySplit versus HePaid and any regulated bank/payment partner?
- Does the actual flow involve receiving, holding, controlling, safeguarding, transmitting, initiating or directing customer funds?
- Does wallet/savings-destination functionality create stored-value, deposit-taking, payment-service or other regulated considerations?
- Which licences, approvals, registrations, exemptions or regulated-partner arrangements are required, and which entity must hold them?
- Are there restrictions on marketing, onboarding, customer eligibility or geographic availability before approval?

### B. Funds flow, custody and safeguarding
- At every step, which legal entity owns or controls funds?
- In whose name is the collection/settlement account held?
- Are customer funds segregated from operating funds? How are insolvency and safeguarding addressed?
- Who can instruct a transfer, reject a transfer, freeze funds or return funds?
- What is the legal effect of the ledger balance versus the provider/settlement account balance?
- What disclosures and reconciliation controls are required for pending, failed, reversed or disputed payments?

### C. AML/CFT, sanctions and fraud
- Which entity is responsible for customer due diligence, beneficial ownership where applicable, PEP/sanctions screening and ongoing monitoring?
- Who monitors unusual salary credits, rapid pass-through, mule-account patterns, structuring, beneficiary changes and account takeover?
- Which party files reports or escalates suspicions to relevant authorities?
- What recordkeeping, training, independent testing and compliance-officer requirements apply?
- What restrictions and escalation procedures apply to alerts, holds and rejected transactions?

### D. Consumer protection and customer contracts
- Which entity is the contracting service provider and who is responsible for complaints?
- What must be disclosed about fees, timing, reversals, failed transfers, provider outages, limits and unavailable balances?
- What authorisation and cancellation rights apply to recurring split rules?
- How must customer consent, rule changes, beneficiary changes and disputed transfers be evidenced?
- What error-resolution, refund, complaint and escalation timeframes apply?

### E. Privacy and data protection
- Identify controller, joint-controller and processor roles for PaySplit, HePaid, Ninja, hosting, email and support vendors.
- Identify lawful bases, notices, consent requirements, data-subject rights and security obligations.
- Determine whether a DPIA or other formal assessment is required.
- Determine cross-border transfer requirements, data residency constraints and vendor/subprocessor disclosure.
- Approve retention periods for identity references, transaction/ledger records, support records, security logs and backups.
- Define breach assessment, notification, deletion, legal-hold and vendor-return/destruction obligations.

### F. Accounting, tax and audit
- Approve the chart of accounts and treatment of customer funds, wallet allocations, payout reservations, fees, failed transfers and reversals.
- Determine revenue recognition, tax and reporting obligations.
- Define independent daily reconciliation and financial close requirements.
- Confirm audit trail, record retention and independent assurance expectations.

## 3. Documents to provide reviewers

- Product requirements and implementation audit.
- This brief and current funds-flow diagram.
- Proposed entity structure, ownership and operating jurisdictions.
- Draft HePaid and regulated-partner contracts, product schedules and account structure.
- Ninja KYC flow and data-processing documentation.
- Data inventory, vendor list and cross-border processing map.
- Ledger/accounting design and redacted reconciliation examples when provider evidence exists.
- Customer journey, proposed terms, privacy notice, fee schedule and complaints workflow.
- Security architecture, incident response and business continuity plans.

Never send API keys, webhook secrets, production credentials, real customer identity records or full bank-account data as part of this pack.

## 4. Required written outputs

Request the reviewer to provide:
1. Scope, assumptions, documents reviewed and date.
2. Applicable legal/regulatory requirements and reasoning, with primary legal sources where possible.
3. Required licence/approval/partner structure and responsible legal entity for each activity.
4. Required customer disclosures, policies, controls, reporting and recordkeeping.
5. Conditions before pilot, limited launch and general availability.
6. Open issues, remediation owners and deadlines.
7. Explicit conclusion on whether the described funds flow may proceed, and under what conditions.

A verbal conversation, generic fintech checklist or another company's licence is not sufficient evidence for PaySplit's operating model.

## 5. Review record

| Field | Entry |
|---|---|
| Legal entity reviewed | To be completed |
| Reviewer / firm | To be completed |
| Professional role / authority | To be completed |
| Scope and jurisdictions | To be completed |
| Documents reviewed | To be completed |
| Opinion date / version | To be completed |
| Conditions / open issues | To be completed |
| Restricted evidence reference | To be completed |
| Accepted by accountable executive | Pending |
