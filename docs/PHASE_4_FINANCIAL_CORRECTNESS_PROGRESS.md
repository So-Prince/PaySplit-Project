# PaySplit v1.2 — Phase 4 verification update

**Branch:** `feature/hepaid-provider-integration`  
**Date:** 2026-12-10  
**Scope:** Backend only. This update records repository evidence; it is not a production-readiness sign-off.

## Split percentage boundary coverage

Commit `96130a04b228ebfef5af5ef95adb8c3b3cfdd085` adds deterministic regression coverage in `tests/test_financial_correctness_regressions.py` for:

- Percentage calculations across tiny, ordinary and large salary amounts.
- Fractional percentages, including values with four decimal places.
- Exact floor/round-down arithmetic in integer minor units.
- The invariant that an allocation is never negative or greater than the original salary.
- Monotonic allocations as the percentage increases.
- Deterministic results for repeated calculations with identical inputs.

The test uses the existing `_percentage_minor` service helper and does not change allocation or ledger behaviour.

## Expected salary day — audit correction

The earlier Phase 1 audit statement that expected salary day was not implemented is stale. The backend already contains:

- `SalarySettings.expected_salary_day`, constrained to days 1–31.
- `PUT /api/v1/salary-account/settings` and `GET /api/v1/salary-account/settings`.
- `calculate_next_expected_salary_date()`, which clamps days 29–31 to the last calendar day of shorter months and advances to the next month when the expected date has passed.
- Tests for February 28, leap-year February 29, next-month calculation, same-day calculation, API validation and per-user isolation.

Relevant source and test files:
- `app/models/salary_account.py`
- `app/schemas/salary_account.py`
- `app/api/v1/endpoints/salary_accounts.py`
- `app/services/salary_accounts.py`
- `tests/test_salary_accounts.py`

The expected date is explicitly informational. It does not confirm a salary payment and does not trigger split execution.

## Remaining Phase 4 verification

This change does **not** establish PostgreSQL concurrency correctness. The split service serializes execution using a row lock on the user's salary account and rechecks existing execution records after acquiring the lock; the database also enforces unique constraints on receipt + execution type and user + idempotency key. However, a dedicated concurrent PostgreSQL test with independent database sessions is still required to prove the behaviour under real concurrent requests.

Still outstanding:
- PostgreSQL race tests for simultaneous automatic/manual execution attempts.
- Full PRD scenario matrix for insufficient funds, skipped rules, partial completion and pending payout reservations.
- Provider-backed verification of unknown payout outcomes before retry.
- Independent review of ledger postings and provider settlement evidence.

No HePaid production or payout safety gate is changed by this work. No provider transaction, synthetic salary receipt, merge or deployment was performed.
