# PaySplit — Operational Control Pack

**Status:** Draft procedures for internal review; not approved for production operations.

These procedures must be adapted and approved by named finance, compliance, privacy, security and operations owners and the regulated partner before customer funds are accepted.

## 1. Daily financial close

### Required source records
For each business date and currency, obtain authenticated records for:
- HePaid virtual-account credits and verified incoming transactions.
- PaySplit collection events and salary-receipt journal references.
- Customer salary-account and wallet ledger balances.
- Split executions, wallet allocations and payout reservations.
- HePaid transfer instructions and final provider status.
- Provider fees, failed-transfer returns and reversals.
- Funding/settlement statements and actual settlement-account balances.

A webhook alone is not a settlement statement. A provider API response or internal ledger entry alone is not proof that funds settled.

### Reconciliation sequence
1. Freeze the close window and record provider statement period, timezone and retrieval timestamp.
2. Confirm source authenticity, completeness, currency and statement sequence.
3. Match each incoming provider credit to exactly one verified PaySplit collection event and receipt journal.
4. Match each receipt journal to the resulting split execution and destination allocations.
5. Match each payout reservation to the provider transfer reference and final provider status.
6. Match fees, failed-transfer returns and reversals to expected ledger journals.
7. Reconcile provider available/settled balance to control accounts and actual settlement evidence.
8. Record unmatched, duplicate, amount/currency mismatch, unknown, delayed and reversed items.
9. Assign an owner, severity, age, next action and due time to every exception.
10. Obtain preparer and independent reviewer sign-off.

Do not force-balance a reconciliation, edit historical journal entries, infer transfer success from a timeout, or release a held payment merely to close the day.

### Reconciliation exception record

| Field | Required value |
|---|---|
| Exception ID | Unique immutable identifier |
| Business date / currency | Explicit timezone and currency |
| Source system | HePaid / PaySplit ledger / bank / other |
| Provider reference | Non-secret reference only |
| Internal correlation / journal reference | Stable internal ID |
| Exception type | Missing / duplicate / mismatch / unknown / delayed / reversed / fee |
| Amount | Integer minor units and currency |
| Severity | Approved severity classification |
| Owner | Named individual |
| Opened at / age | Timestamp |
| Next action / due time | Explicit action |
| Resolution | Evidence-backed outcome |
| Reviewer / closed at | Independent close evidence |

## 2. Operational ownership

Assign named individuals and deputies for:
- Incoming collection exceptions.
- Payout pending/unknown/failed/reversed exceptions.
- Provider relationship and incident escalation.
- Daily finance close and ledger reconciliation.
- AML/CFT and sanctions alerts.
- Customer complaints and transaction disputes.
- Security and privacy incidents.
- Deployment, rollback, backups and on-call response.

The API team must not be the sole approver of financial adjustments or its own production release.

## 3. Incident response

### Severity
The accountable security/operations owner must approve severity definitions and response targets. Until then, treat suspected customer-funds loss, unauthorised payout, ledger integrity failure, key compromise, material personal-data exposure and provider settlement mismatch as critical.

### Response sequence
1. Detect, timestamp and create an incident record.
2. Assign incident commander and functional leads.
3. Preserve application, provider, database, access and audit evidence.
4. Contain the affected capability using approved controls; disable payout dispatch where integrity or funding is uncertain.
5. Revoke/rotate compromised credentials and terminate affected sessions as appropriate.
6. Establish customer and financial impact from provider evidence and immutable ledger records.
7. Notify HePaid, Ninja, regulated partner, counsel, compliance and operational owners under the approved escalation matrix.
8. Assess customer, regulator, law-enforcement and privacy-notification duties with counsel/compliance; do not improvise statutory deadlines.
9. Restore only after integrity checks, reconciliation and accountable approval.
10. Complete root-cause analysis, customer remediation and post-incident review.

### Mandatory exercises
Run and record exercises for HePaid API/webhook outage; invalid/replayed webhook and duplicate credit; provider timeout after transfer submission; provider success without settlement evidence; failed/reversed payout and fee mismatch; database outage, queue backlog and worker crash; provider key compromise; account takeover; personal-data breach; and failed backup restoration.

Record scenario, date, participants, detection, containment, evidence preservation, decisions, recovery, elapsed time, gaps and action owners.

## 4. Secrets and privileged access

Maintain a restricted secret inventory containing identifiers, purpose, environment, owner, approver, secret-manager reference (never the value), access principals, rotation dates, revocation procedure and last access review.

Controls:
- Separate demo, sandbox and production credentials.
- Use service-scoped access and managed secret storage.
- Separate migration and runtime database identities.
- Require MFA and individual administrator identities.
- Review privileged access periodically and after role changes.
- Rotate immediately after suspected exposure; revoke old credentials and verify dependent services.
- Never store secret values in Git, logs, tickets, screenshots or chat.
- Test rotation and recovery in non-production.

## 5. Backup and recovery

Before production, approve RPO/RTO, backup frequency, encryption, retention, access roles, database and file/object scope, encryption-key recovery, independent backup strategy, restore runbook and integrity checks.

A backup is not accepted until a witnessed restore succeeds in an isolated environment. Record backup timestamp, restore point, duration, data-loss window, integrity checks, reviewer and corrective actions. A successful backup job alone does not prove recoverability.

## 6. Change and release control

Each release candidate records:
- Commit SHA, build/workflow run and dependency/SBOM evidence.
- Migration plan and tested rollback/forward-recovery strategy.
- Security and privacy impact review.
- Provider compatibility and webhook-version impact.
- Test results and known limitations.
- Configuration snapshot with secrets redacted.
- Approvals from engineering, security, finance/operations and other affected owners.
- Deployment, health verification and rollback decision.

Changes to provider adapters, ledger posting, payout lifecycle, KYC eligibility, authorization, encryption, webhook validation or settlement configuration require targeted review and regression evidence.

## 7. Procedure approval register

| Procedure | Owner | Reviewer | Status |
|---|---|---|---|
| Daily close and reconciliation | Finance | Independent finance reviewer | DRAFT |
| Exception management | Operations | Finance + compliance | DRAFT |
| Incident response | Security/operations | Counsel + compliance | DRAFT |
| Secret/access management | Security | Independent security reviewer | DRAFT |
| Backup/restore | Operations | Engineering + business owner | DRAFT |
| Change/release control | Engineering | Security + finance/operations | DRAFT |
