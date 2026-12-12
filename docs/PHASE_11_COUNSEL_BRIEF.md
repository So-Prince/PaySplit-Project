> **Provider migration notice (December 2026):** This document contains historical provider assumptions and is not an operational guide for the current integration. PaySplit has selected Monnify. The implemented Monnify scope is Sandbox DVA provisioning, read-only DVA reconciliation, and bank name enquiry. Incoming payment notifications are queued for server-side verification; they do not post salary funds. Disbursement dispatch remains disabled. Do not use any HePaid/Paystack credentials, endpoints, environment variables or instructions below for current deployments. Revalidate legal, settlement, safeguarding, fee and regulatory assumptions against the actual Monnify contract and bank/custody arrangements before production.

# PaySplit — Counsel Brief: Product, Funds Flow and Regulatory Questions

**Version:** 0.1 — discussion draft  
**Prepared:** 2026-12-11  
**Purpose:** provide Nigerian financial-services counsel with a factual starting point for a written regulatory-perimeter opinion.  
**Status:** NOT APPROVED FOR PRODUCTION. This document is not a legal opinion or a representation that any entity is authorised.

## 1. Information that must be completed by the founders

| Item | Current information |
|---|---|
| Proposed contracting/legal entity | **TO BE CONFIRMED** |
| CAC registration number and status | **TO BE PROVIDED** |
| Registered office and operating address | **TO BE PROVIDED** |
| Directors, shareholders and beneficial owners | **TO BE PROVIDED SECURELY TO COUNSEL** |
| Intended launch jurisdiction | Nigeria initially |
| Product name | PaySplit |
| Intended customer | Individuals receiving periodic salary/income |
| Intended currency | NGN |
| Proposed regulated partner(s) | HePaid payment gateway; underlying bank/custody/settlement entity must be confirmed |
| Identity/KYC provider | Dojah (provider onboarding and live approval pending) |
| Technology hosting | Render application hosting and Neon PostgreSQL; demo only at present |
| Current environment | Restricted demonstration; no live provider money movement |

Do not place confidential incorporation documents, personal identity records, credentials or account details in the public repository.

## 2. Product description

PaySplit is intended to let a customer define rules for allocating incoming salary/income to savings and beneficiary destinations. Example: a customer receives NGN 600,000 and configures fixed and percentage allocations to savings and named beneficiaries.

The product is intended to:
- onboard a customer and establish eligibility;
- provision a dedicated NGN virtual account through a payment provider;
- identify and verify incoming credits;
- record verified receipts in a double-entry ledger;
- calculate and record customer-approved split allocations;
- reserve amounts for wallet/savings allocations and beneficiary payouts;
- initiate approved beneficiary transfers through a payment provider;
- reconcile provider outcomes and settlement evidence;
- present transaction history, balances, receipts and statements.

The term "salary" is a product description, not proof of the source of a payment. A credit to a dedicated virtual account does not alone prove that the payer is the customer's employer or that the funds are payroll. The safe implementation default is to keep unclassified credits held and not automatically split them until an approved policy and evidence standard exist.

## 3. Proposed funds flow — to be verified

1. Customer registers with PaySplit and completes the required onboarding/KYC.
2. PaySplit requests a dedicated NGN virtual account from HePaid or its underlying banking partner.
3. A third party sends funds to that virtual account.
4. HePaid sends a signed webhook event to PaySplit.
5. PaySplit verifies the event/transaction against HePaid before treating the credit as verified.
6. PaySplit posts the verified receipt to its internal double-entry ledger.
7. PaySplit calculates the customer's active split rules.
8. PaySplit records wallet/savings allocations and reserves beneficiary payout amounts.
9. PaySplit instructs HePaid to transfer amounts to customer-designated beneficiary bank accounts.
10. PaySplit reconciles provider status, fees, failed transfers, reversals and settlement statements.
11. Customer sees balances and transaction records derived from ledger entries.

**Important unresolved point:** the proposed engineering design expects balance-held settlement. HePaid direct-split settlement is understood to be incompatible with the current ledger and payout-reservation model. No written confirmation that the required balance-held model is approved for PaySplit has been obtained. The actual legal account holder, custodian, safeguarding structure, availability/finality of funds and settlement path are not yet evidenced.

## 4. Questions requiring written legal advice

### A. Regulatory perimeter and licensing
1. Which Nigerian regulated activities are implicated by each step in the proposed flow: virtual-account provisioning, collection, receipt verification, internal wallet/savings balances, split calculation, payment initiation, beneficiary transfer, customer funds control and reconciliation?
2. Does PaySplit itself require CBN authorisation/licensing for any proposed activity, or can it operate solely as an approved technology provider/agent/outsourced service under a regulated partner? Identify the exact legal basis, conditions and limits.
3. Which entity must legally receive, hold, control and safeguard customer funds?
4. Does the proposed wallet/savings allocation constitute stored value, e-money, deposit-taking or another regulated activity? What product design changes are necessary if PaySplit cannot itself hold customer funds?
5. Which CBN licence category and permissible activities apply to each regulated party? Which activities are not permitted under a proposed partner arrangement?
6. Is prior CBN non-objection, approval, regulatory sandbox participation or other engagement required?
7. What restrictions apply to marketing PaySplit as a salary-routing, savings or payment product?

### B. Partner and funds custody
1. Is the proposed HePaid arrangement legally and operationally sufficient for this flow? Which exact legal entity provides the virtual account, holds funds, settles funds and executes transfers?
2. What agreement is required between PaySplit, HePaid, the bank/MMO and each other participant?
3. How must customer funds be segregated, safeguarded and reconciled? Who bears insolvency risk?
4. Can funds be held in a pooled or settlement account, and who has withdrawal/control rights?
5. What happens to customer funds during provider outage, insolvency, termination, dispute, reversal or regulatory direction?
6. Which party owns the customer relationship and handles complaints, refunds, disputes and regulatory reporting?

### C. Salary classification and customer disclosures
1. What evidence is sufficient to classify an incoming credit as salary/payroll rather than another transfer?
2. Can PaySplit apply a customer-authorised rule to all credits into a dedicated virtual account, or must non-payroll credits be held/unclassified?
3. What customer consent, instruction, revocation and notice is required before automatic allocation?
4. What disclosures are required for expected salary dates, processing windows, insufficient funds, residual balances, provider fees, reversals and failed payouts?
5. What restrictions apply to marketing a wallet allocation as "savings" or representing that funds are protected/insured?

### D. AML/CFT, sanctions and fraud
1. Which entity is the accountable reporting entity for CDD, ongoing due diligence, sanctions/PEP screening, transaction monitoring, suspicious transaction reporting, recordkeeping and law-enforcement requests?
2. Which AML/CFT/CPF obligations apply directly to PaySplit and which are contractually delegated to the regulated partner?
3. What customer, transaction, source-of-funds, beneficiary and enhanced due-diligence controls are required?
4. What restrictions apply to third-party credits, high-risk beneficiaries, cash-equivalent transfers, account takeover and unusual velocity?
5. What record retention and staff training requirements apply?

### E. Data protection and identity verification
1. What are the controller/processor/joint-controller roles for PaySplit, HePaid, Dojah, Render, Neon and other vendors?
2. What lawful basis applies to each category and purpose, including NIN/BVN verification, selfie/liveness, fraud monitoring and financial profiling?
3. Is a DPIA required or advisable? Are any biometric/sensitive-data requirements engaged?
4. What cross-border transfer mechanism and safeguards are required for data processed outside Nigeria?
5. Does PaySplit qualify as a data controller/processor of major importance under the Nigeria Data Protection Act and GAID 2025? Is NDPC registration, a DPO, audit return or other filing required?
6. What retention, deletion, data-subject access/correction/objection and breach notification requirements apply?

### F. Corporate, consumer, tax and accounting
1. What entity structure, objects, board approvals and capital requirements are appropriate?
2. What terms, disclosures, complaint handling, dispute resolution and refund/reversal rules are mandatory?
3. How should customer funds, wallet liabilities, provider fees and revenue be accounted for?
4. What tax, VAT, withholding or other tax treatment applies to fees and service revenue?
5. What records, audits, reporting and governance must be maintained?

## 5. Documents counsel should review

- Product requirements document and current functional requirements audit.
- Current Phase 11 readiness checklist and execution programme.
- Current architecture, sequence diagrams and funds-flow diagrams.
- HePaid API/product documentation, proposed contract, fee schedule, settlement statements and written product confirmations (when obtained).
- Dojah KYC/KYB contract, DPA, flow configuration and privacy documents (when obtained).
- Customer terms, fee schedule, privacy notice and consent flows (drafts to be prepared).
- Ledger/accounting design, payout lifecycle, reconciliation SOP and sample synthetic statements.
- Data inventory, vendor list, data locations and cross-border transfer map.
- Corporate incorporation and beneficial ownership documents (shared securely, not in public repo).

## 6. Regulatory sources for counsel to verify

- CBN Payments System Supervision: https://www.cbn.gov.ng/PaymentsSystem/
- CBN Payment Service Providers register: https://www.cbn.gov.ng/PaymentsSystem/PSPs.html
- CBN 2020 New Licence Categorisations circular: https://www.cbn.gov.ng/out/2020/ccd/categorization%20of%20psps.pdf
- NFIU Laws and Regulations: https://www.nfiu.gov.ng/LawsAndRegulations
- Nigeria Data Protection Act 2023: https://ndpc.gov.ng/wp-content/uploads/2024/03/Nigeria_Data_Protection_Act_2023.pdf
- NDPC NDP Act GAID 2025: https://ndpc.gov.ng/wp-content/uploads/2025/03/NDP-ACT-GAID-2025-MARCH-20TH.pdf
- NDPC registration guidance for controllers/processors of major importance: https://ndpc.gov.ng/wp-content/uploads/2026/01/NDP-ACT-GAID-2025-MARCH-20-1.pdf

## 7. Requested counsel deliverable

Please provide a signed written opinion that:
- states the facts and assumptions relied upon;
- maps each activity to the applicable Nigerian law, regulation, CBN framework and regulator;
- identifies the legal entity responsible for each regulated activity;
- specifies any licence, approval, registration, partner, agency or outsourcing conditions;
- assesses custody, safeguarding, settlement, customer-funds and insolvency treatment;
- identifies required AML/CFT, data protection, consumer protection, tax and accounting work;
- identifies prohibited activities and required product/funds-flow changes;
- lists outstanding conditions precedent to any pilot or production launch; and
- states the date by which the opinion must be refreshed if the model or law changes.

**Requested outcome:** a clear written answer on whether the proposed PaySplit model may lawfully operate as designed, what regulated partner and contractual structure is required, and what must change before any customer funds are accepted or transferred.
