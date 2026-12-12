> **Provider migration notice (December 2026):** This document contains historical provider assumptions and is not an operational guide for the current integration. PaySplit has selected Monnify. The implemented Monnify scope is Sandbox DVA provisioning, read-only DVA reconciliation, and bank name enquiry. Incoming payment notifications are queued for server-side verification; they do not post salary funds. Disbursement dispatch remains disabled. Do not use any HePaid/Paystack credentials, endpoints, environment variables or instructions below for current deployments. Revalidate legal, settlement, safeguarding, fee and regulatory assumptions against the actual Monnify contract and bank/custody arrangements before production.

# PaySplit Phase 11 — Operational Control Templates

Use these templates only in an approved restricted operations workspace. Do not place customer PII, full bank details, BVN/NIN, credentials, webhook secrets or confidential provider payloads in Git.

## A. Daily reconciliation and close record

| Field | Entry |
|---|---|
| Business date / timezone | |
| Currency / provider | |
| Prepared by / timestamp | |
| Reviewed by / timestamp | |
| Evidence folder/reference | |
| Opening provider available balance | |
| Verified incoming credits total | |
| Incoming credits pending/unclassified | |
| Salary receipt journals total | |
| Wallet/savings allocation total | |
| Beneficiary payout reservations total | |
| Provider payout success total | |
| Provider payout failed/reversed total | |
| Provider fees total | |
| Closing provider balance | |
| Closing customer liability ledger balance | |
| Difference and explanation | |
| Aged exceptions and owner | |
| Unresolved unknown outcomes | |
| Manual adjustments (must reference approved journal) | |
| Close status (OPEN / REVIEW / CLOSED) | |
| Finance checker approval and timestamp | |

**Close rules**
- Reconcile provider statement lines to provider events, verified receipts, ledger journals, payout attempts and settlement evidence.
- Do not equate virtual-account credits with salary until the approved source-classification policy permits it.
- Every unmatched, duplicate, delayed, unknown, reversed or amount/currency mismatch item must have an owner, age, reason, next action and audit reference.
- Do not silently clear differences, edit posted journals or mark a close complete while material unexplained differences remain.
- The preparer cannot approve their own close.

## B. Incident / tabletop exercise record

| Field | Entry |
|---|---|
| Exercise ID / scenario | |
| Date / environment | |
| Facilitator | |
| Participants and roles | |
| Scenario inject / trigger | |
| Detection source and time | |
| Acknowledgement / incident commander | |
| Customer/funds/data impact assessment | |
| Containment actions | |
| Provider / partner escalation reference | |
| Ledger and provider reconciliation performed | |
| Privacy / regulatory notification assessment owner | |
| Recovery decision and validation | |
| Communications and customer support actions | |
| Root cause / contributing factors | |
| Corrective actions, owners and due dates | |
| Evidence location | |
| Independent reviewer and outcome | |

Minimum tabletop scenarios: HePaid outage; webhook replay/signature failure; payout POST timeout with unknown outcome; provider success without settlement evidence; duplicate credit; delayed/failed/reversed payout; database outage or worker backlog; compromised provider secret; administrator compromise; account takeover; personal-data breach.

## C. Risk acceptance record

| Field | Entry |
|---|---|
| Risk ID / title | |
| Asset, process or obligation affected | |
| Threat / failure mode | |
| Inherent likelihood and impact | |
| Existing controls and test evidence | |
| Residual likelihood and impact | |
| Risk owner | |
| Proposed treatment | |
| Compensating controls | |
| Expiry / mandatory review date | |
| Independent approver | |
| Decision and rationale | |

**Prohibited risk acceptance:** no project implementer may self-approve a critical/high security finding; no risk acceptance can waive a licence, legal custody, safeguarding, AML/CFT, privacy legality, provider production approval or settlement hard stop. A risk record does not turn a blocked release gate into an approved gate.

## D. Final go/no-go record

| Field | Entry |
|---|---|
| Release candidate / commit | |
| Environment and intended user cohort | |
| Product scope and funds-flow version | |
| Evidence register version | |
| Legal/regulatory gate decision | |
| Partner/custody/settlement gate decision | |
| Provider gate decision | |
| AML/CFT and privacy gate decision | |
| Finance/reconciliation gate decision | |
| Security/operations gate decision | |
| PRD acceptance gate decision | |
| Open conditions and expiry | |
| Explicit funds-movement authorisation (must be separately approved) | |
| Final decision (GO / NO-GO) | |
| Accountable executive signature / timestamp | |
| Independent control-owner approvals | |

A GO decision is invalid if any blocking evidence row is OPEN, REJECTED, expired or lacks an independent approval. Production funds movement requires a separate, explicit approval after all prerequisites have passed. This template itself grants no authority.
