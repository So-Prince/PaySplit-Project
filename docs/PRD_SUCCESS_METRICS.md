# PaySplit PRD v1.2 — success metric instrumentation

## Generate a reporting period

Apply the product-event migration, then run:

```bash
alembic upgrade head
python -m app.analytics.report \
  --start-date 2026-12-01 \
  --end-date 2026-12-31 \
  --retention-day 30
```

The report returns numerators, denominators, observed rates and explicit
measurement limitations. It does not set launch targets; PRD v1.2 says targets
must be agreed after baseline data and operating constraints are understood.

## Event sources

| PRD metric | Server-side event/data source |
|---|---|
| Signup completion | signup_attempt + signup_completed |
| Email verification | email_verified + registered user cohort |
| KYC completion | kyc_started + provider-backed kyc_completed |
| Virtual account provisioning | provider-backed virtual_account_provisioned; simulation excluded |
| Wallet creation | wallet_created |
| Beneficiary setup | beneficiary_created |
| Split-rule activation | split_rule_activated |
| Successful split execution | final split_execution_outcome statuses |
| Duplicate execution | duplicate groups in split executions and payout transfers |
| Transaction reconciliation | provider funding statement line statuses; partial scope only |
| Transfer failure | final external_transfer_outcome statuses |
| Receipt availability | successful receipt delivery requests |
| Statement availability | successful statement delivery requests |
| Active user retention | successful user_login events, D-day cohort |
| Support contact rate | support_contact_received events |

Product lifecycle events are captured in the same database transaction as the
source mutation. Event properties are allowlisted and exclude raw identity
numbers, account numbers, email addresses, tokens and provider payloads.

Support channels must call
`app.services.product_analytics.record_support_contact_event` after a
support contact is accepted. Only category and channel are recorded; message
content and contact details are not copied into analytics.

## Interpretation limits

- KYC completion is not emitted unless an approved provider result includes a
  provider name and provider reference.
- Virtual account provisioning excludes the simulation provider.
- Funding statement reconciliation is not yet end-to-end reconciliation of
  salary collection, funding and beneficiary payouts.
- Receipt and statement counts show successful downloads, not availability
  for every eligible transaction that a user has never requested.
- Pending and unknown transfers are excluded from the transfer-failure
  denominator until a conclusive provider outcome exists.
- D-day retention counts a successful login during the UTC calendar day
  exactly N days after signup. Refresh-token rotation is not counted as login.
- Rates are period/cohort measures; they are not launch targets or guarantees.

## Provider-dependent release blockers

HePaid is PaySplit's sole payment gateway. Paystack is not an active provider
or fallback; historical Paystack financial and audit records must remain
available. Dojah EasyOnboard is the selected KYC provider and is independent of the payment
gateway decision.

The HePaid provider client, virtual-account provisioning/reconciliation,
webhook intake, incoming-payment verification and payout lifecycle are
implemented in the integration branch and covered by mocked provider tests.
No live HePaid sandbox transaction has yet been executed. Production API
availability, organization settlement model, balance/funding evidence,
fees/limits, operational support and legal requirements remain unconfirmed.

Do not treat mocked provider tests as evidence of external connectivity.
Do not enable live collection or payout flags until the HePaid production
contract, balance-held settlement model, funding reconciliation and approvals
are confirmed. Keep the live and settlement flags disabled in the meantime.

Dojah EasyOnboard is the selected hosted KYC integration for Nigerian BVN/NIN
verification with selfie/liveness. KYC completion is emitted only after a
signed Dojah webhook confirms the selected government-data and selfie/liveness
steps succeeded. Sandbox mocks are not production verification evidence.
