# PaySplit notification operations

This document describes the backend notification behavior implemented for PRD FR-24.

## Supported channels

- In-app notifications are always enabled and remain available through the authenticated notification inbox.
- Transactional email is delivered through the existing authenticated SMTP outbox worker.
- Push notifications and SMS are not implemented or advertised as available.

## Customer preference API

All endpoints require a valid customer access token.

- `GET /api/v1/notifications/preferences`
- `PUT /api/v1/notifications/preferences`

The currently supported optional email preferences are:

- `salary_received_email_enabled`
- `successful_disbursement_email_enabled`
- `monthly_split_summary_email_enabled`

All three default to `true` when a user has no saved preference row. The PUT endpoint accepts one or more boolean fields and only updates fields supplied by the customer.

The following are mandatory service/security/compliance emails and cannot be disabled through optional preferences:

- Email verification / welcome
- Password reset
- Final identity-verification result
- Definitive failed beneficiary transfer
- Provider-confirmed reversal of a successful beneficiary transfer

Disabling an optional email never disables the in-app notification and never changes payment execution, accounting or transaction state.

## Event coverage

| PRD event | Backend source | Email policy |
|---|---|---|
| Welcome and email verification | Existing registration/auth email outbox | Mandatory |
| Password reset | Existing auth email outbox | Mandatory security notice |
| Verification result | Signed Dojah webhook after a final mapped status | Mandatory |
| Salary received | Confirmed posted salary receipt | Optional preference |
| Successful disbursement receipt | Provider-confirmed successful payout settlement | Optional preference |
| Failed-transfer alert | Definitive payout failure after reservation reversal | Mandatory service notice |
| Reversal notice | Provider-confirmed payout reversal | Mandatory service notice |
| Monthly split summary | Monthly summary worker | Optional preference |

Pending, unknown or unconfirmed payout states do not generate success receipts. A failed-transfer email is emitted only after the backend records the definitive failure and posts the reservation reversal. Duplicate source events use stable notification/outbox deduplication keys.

## Email delivery

The existing application-lifespan worker consumes both authentication and notification email outbox event types. It retains the existing bounded retry/backoff behavior, SMTP authentication requirement and STARTTLS requirement in staging/production. It does not claim events when SMTP configuration is incomplete. Successful or terminally failed email events have their payload cleared to avoid retaining recipient and transaction details unnecessarily.

Disbursement receipts contain the PaySplit transaction reference, confirmed amount, beneficiary display name, bank, masked account last four digits, provider reference when available, recorded provider fee, confirmation timestamp and source account label. Full account numbers, BVN/NIN values, provider webhook payloads and raw provider failure messages are not included.

## Monthly summary scheduling

The summary generator is idempotent per customer and currency for a calendar month. It only includes active, email-verified users with posted salary-receipt ledger credits in the selected month. It derives salary totals from posted customer-salary ledger credits, allocation totals from split-execution records and disbursement totals from payouts whose current status is successful and whose confirmation timestamp falls in the month.

Run the previous month's summary:

```bash
python -m app.workers.monthly_split_summaries
```

Run a specific month (UTC calendar month):

```bash
python -m app.workers.monthly_split_summaries --month 2026-11
```

The command commits the in-app summary and optional email outbox event together. It is safe to rerun for the same month because the user-scoped notification key prevents duplicate summaries. The email worker rechecks a customer's current optional-email preference immediately before SMTP delivery, so a queued optional email is suppressed if the customer opts out before it is sent.

**Automatic scheduling:** the FastAPI lifespan starts a monthly-summary scheduler in staging and production. It processes the previous UTC calendar month immediately after startup and then retries daily. It uses a PostgreSQL transaction-scoped advisory lock so only one application instance runs the batch at a time; the user/currency/month notification key makes retries idempotent. No separately billed Render Cron service is required. The CLI command remains available for controlled manual backfills.

## Verification boundaries

Automated tests cover preference isolation, mandatory-notice behavior, event deduplication, template validation, masked disbursement receipts, final Dojah approval notification, monthly aggregation/idempotency and payout success/failure/reversal notifications.

A passing test suite does not prove external SMTP delivery. Staging delivery must be tested with the configured SMTP sandbox before production use. Bounce processing, delivery-provider webhooks and a customer-visible delivery-status endpoint remain outside this implementation.


## Mailtrap Sandbox configuration and acceptance

The staging service uses Mailtrap Sandbox as its SMTP sink. Configure these Render service variables using the values from the Mailtrap Sandbox SMTP settings (never commit credentials):

- `SMTP_HOST=sandbox.smtp.mailtrap.io`
- `SMTP_PORT=2525`
- `SMTP_USERNAME` and `SMTP_PASSWORD` from the selected Mailtrap inbox
- `SMTP_FROM_EMAIL` as the verified/sandbox sender identity used by the environment
- `SMTP_USE_STARTTLS=true`
- `SMTP_TIMEOUT_SECONDS=10` (or another approved value from 1–60)

The staging Render service currently has the required SMTP variable names present: `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL`, `SMTP_USE_STARTTLS` and `SMTP_TIMEOUT_SECONDS`. Secret values are intentionally not read or copied into repository documentation.

Acceptance is a real sandbox send, not merely a successful application boot or unit test:

1. Confirm the Render staging service is deployed from the notification-coverage branch before testing these new templates; the currently configured staging service may still track `main`.
2. Trigger a safe email-producing test event using a dedicated test account and a non-financial event (registration/email verification or password reset).
3. Confirm the message appears in the intended Mailtrap Sandbox inbox, with the expected recipient, sender, subject and body.
4. Inspect the rendered message for token/link usability and ensure no full account number, raw BVN/NIN, provider payload or secret is present.
5. For each notification template, verify its rendered subject/body through the automated template tests; do not create artificial salary credits or payouts merely to exercise an email.

A successful SMTP send to Mailtrap proves sandbox transport and rendering only. It does not prove delivery to real customer inboxes, production sender-domain authentication, bounce handling or production mail deliverability.
