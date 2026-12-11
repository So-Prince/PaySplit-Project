# Mailtrap Email Sandbox — Dojah staging

This runbook enables email verification for the isolated Dojah staging environment only. It does not enable SMTP on the restricted public demo service and does not enable real-money operations.

## Architecture

- The staging API writes verification and password-reset messages to the PostgreSQL outbox.
- The dedicated `paysplit-dojah-staging-email-worker` polls that same outbox and sends messages to Mailtrap Email Sandbox over SMTP.
- Mailtrap Email Sandbox captures messages in its sandbox inbox. It does not deliver them to the recipient's real mailbox.
- The worker and API must use the **same** `DATABASE_URL` and **same** `SECRET_KEY`. The worker decrypts the short-lived token encrypted by the API using a key derived from `SECRET_KEY`. If these differ, delivery fails and the outbox event is retried.

## Render setup

Apply the updated `render.staging.yaml` Blueprint from the feature branch. The worker is a separate Render Background Worker on the Starter plan; Render does not offer a free Background Worker plan. Review current Render pricing before creating it. Do not create or upgrade a paid service without confirming the cost.

Configure the worker's environment variables in Render:

| Variable | Value |
|---|---|
| `APP_ENV` | `staging` |
| `DEBUG` | `false` |
| `DATABASE_URL` | Exact same staging database URL used by the staging API |
| `SECRET_KEY` | Exact same secret value used by the staging API |
| `SMTP_HOST` | `sandbox.smtp.mailtrap.io` |
| `SMTP_PORT` | `2525` |
| `SMTP_USERNAME` | Mailtrap **Email Testing → Sandbox → Integration → SMTP** username |
| `SMTP_PASSWORD` | Matching Mailtrap sandbox SMTP password |
| `SMTP_FROM_EMAIL` | Sender address shown/recommended in the Mailtrap SMTP integration |
| `SMTP_USE_STARTTLS` | `true` |
| `SMTP_TIMEOUT_SECONDS` | `10` |

Do not use Mailtrap Email Sending credentials for this sandbox worker. Do not commit credentials, paste them into chat, or put them in the Blueprint. The API service itself does not need SMTP credentials; only the worker sends messages.

The worker Blueprint deliberately marks database URL, application secret, and SMTP credentials as unsynchronized inputs. Copy the staging API's existing database URL and application secret exactly into the worker settings. Do not generate a second application secret for the worker.

## Deploy and verify

1. Confirm the staging API is deployed from `feature/dojah-kyc-migration` and is connected to the intended staging database.
2. Create/update the Render Blueprint from `feature/mailtrap-staging-email-worker`, reviewing the new worker and its Starter-plan cost before applying.
3. In the worker's Environment settings, enter the shared `DATABASE_URL`, shared `SECRET_KEY`, and Mailtrap SMTP values above.
4. Deploy the worker. Its logs should show completed worker cycles; do not share logs containing credentials.
5. Open the Mailtrap Sandbox inbox. A queued verification email should appear after the worker claims the existing pending outbox event. The worker polls every five seconds.
6. Open the message and copy the one-time token from the verification URL. The current backend repository has no deployed frontend route, so the email link's `localhost:3000` destination is not expected to load from Render. Submit the token manually to `POST /api/v1/auth/verify-email` in staging Swagger.
7. Confirm the API returns a successful verification response, then log in through staging Swagger.

If the email does not appear, inspect the worker logs for safe SMTP diagnostics and confirm that both services use the same database and secret. Do not manually edit outbox rows or delete the registration. Failed deliveries are retried by the worker.

## Safety boundaries

- Use synthetic test identities only. Never enter a real BVN, NIN, bank account or other sensitive personal data.
- Mailtrap Email Sandbox captures mail; it does not prove real-world inbox deliverability.
- Keep salary-account, payout and funding gates disabled. This setup is for authentication email and Dojah sandbox testing only.
- Keep the restricted `APP_ENV=demo` service unchanged. SMTP is enabled only in the isolated `APP_ENV=staging` worker.
