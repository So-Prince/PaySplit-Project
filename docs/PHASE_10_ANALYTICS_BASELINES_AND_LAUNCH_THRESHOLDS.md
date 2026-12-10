# Phase 10 — Analytics Dashboards, Baselines and Launch Thresholds

**Status:** In progress — backend reporting foundation and acceptance tests  
**Review date:** 2026-12-10  
**Scope:** Backend analytics/reporting only. No frontend dashboard is included.

## Current reporting capability

The backend exposes a period-based reporting command:

```bash
alembic upgrade head
python -m app.analytics.report \
  --start-date 2026-12-01 \
  --end-date 2026-12-31 \
  --retention-day 30
```

The report returns JSON with:
- Signup completion and email verification rates.
- KYC completion and virtual-account provisioning rates.
- Wallet, beneficiary and split-rule adoption rates.
- Final split-execution success rate.
- Duplicate split-execution and payout-transfer counts.
- Provider-funding statement-line reconciliation (explicitly partial).
- Final transfer failure rate.
- Receipt and statement successful request counts.
- D-day retention from successful login events.
- Support-contact counts relative to active users.

The report uses UTC half-open reporting windows: start inclusive, day after end exclusive. Rates return a null value when their denominator is zero. It does not create or infer missing events and does not set product targets.

## Baseline and launch-threshold policy

No production cohort, live provider settlement evidence, operating-cost baseline, or representative launch traffic dataset has been supplied. Therefore this branch must not publish fabricated observed rates or invent launch targets.

Before launch thresholds are approved, collect and review:
1. A representative, privacy-reviewed cohort spanning onboarding through salary receipt and split completion.
2. Confirmed HePaid provider-backed salary receipts and balance-held settlement evidence.
3. Complete beneficiary payout lifecycle outcomes, including pending, failed and reversed transfers.
4. Support volumes, incident rates, reconciliation exceptions and operational handling times.
5. Representative PostgreSQL throughput, latency, lock contention and error-rate baselines.
6. Customer-impact and financial-risk tolerances approved by product, operations, finance, compliance and engineering.

Targets should be set only after those baselines and business constraints are agreed. A metric with no valid denominator or no real provider data must be reported as unavailable/partial, not as 0% success or 100% success.

## Measurement limitations and known caveats

- Signup attempts are recorded before account creation; signup completion is distinct from an attempt and the report denominator is event-based.
- KYC completion requires provider-approved status and provider reference.
- Virtual-account provisioning excludes simulation provider events.
- Wallet, beneficiary and split-rule adoption rates currently use users created during the reporting period as denominator. They are cohort adoption indicators, not whole-population adoption rates.
- Split success rate uses final split outcome events; it is not the percentage of all salary receipts that completed splitting.
- Duplicate counts are constrained by database uniqueness invariants and may remain zero by design. They are integrity exception counters, not ordinary funnel rates.
- Funding reconciliation covers provider-funding statement lines only. It is not complete end-to-end reconciliation of incoming salary, wallet allocations, beneficiary payouts, fees and settlement balances.
- Transfer failure rate counts only conclusive final outcomes. Pending and unknown transfers are excluded.
- Receipt and statement measures count successful delivery requests, not all transactions eligible for a receipt/statement.
- D-day retention counts successful password logins in the UTC calendar day exactly N days after signup. Refresh-token rotation is not a login.
- Support contact counts depend on the support system invoking the analytics service after accepting a contact.
- Metrics currently run as a backend CLI report. There is no customer-facing or admin dashboard endpoint/UI in this scope.

## New automated reporting coverage

`tests/test_analytics_report.py` covers:
- UTC reporting period boundaries.
- Zero-denominator behavior.
- D-day retention from successful login events.
- Exclusion of events at the exclusive end boundary.

## Exit criteria

Phase 10 remains **in progress** until:
- Metric definitions and denominators are signed off by product/operations/finance.
- Real provider-backed baseline data is available and reconciled.
- Reporting is validated against independently calculated sample periods.
- Dashboard access controls and data minimization are reviewed before any dashboard endpoint/UI is added.
- Launch thresholds are agreed from observed baselines and documented operational risk tolerances.

No launch readiness, growth target, revenue projection or production capacity claim is made by this report.
