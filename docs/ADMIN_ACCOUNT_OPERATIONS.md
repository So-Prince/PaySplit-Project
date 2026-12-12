# PaySplit administrator account operations

## Administrator profile

`GET /api/v1/admin/profile` requires a valid administrator access token and returns only the authenticated administrator's own account ID, email, role, active status and timestamps.

Email and role are provisioned attributes. They cannot be changed through this self-service API. Changes require authorized out-of-band administration and an audit record.

## Password change

`POST /api/v1/admin/password/change` requires:

- The current password.
- A new password of at least 12 characters.
- A fresh six-digit TOTP code from the administrator's enrolled authenticator app.

A successful password change revokes all active administrator sessions and refresh tokens and invalidates all outstanding recovery tokens. The administrator must sign in again.

## Password recovery

1. Submit `POST /api/v1/admin/password/forgot` with the administrator email.
2. The API returns a generic response regardless of whether an active administrator account exists.
3. If the account exists, a random token is generated. Only its SHA-256 digest is stored in the reset-token table; the token is encrypted in the transactional email outbox.
4. The existing authenticated SMTP worker sends the administrator recovery email.
5. Submit `POST /api/v1/admin/password/reset` with the emailed token, new password and a fresh TOTP code.

Recovery tokens are single-use and expire using `PASSWORD_RESET_EXPIRE_MINUTES`. The reset endpoint is rate-limited. A successful reset invalidates outstanding recovery tokens and revokes all active administrator sessions and refresh tokens.

## MFA recovery boundary

The password-reset flow requires the administrator's existing TOTP factor. It intentionally does not provide an MFA bypass. If an administrator loses access to both the password and authenticator factor, recovery must be performed out of band by the authorized platform security owner, with identity re-verification, dual-control approval where available, and an immutable audit record. Do not manually edit the MFA secret or database password hash as an informal workaround.

## SMTP sandbox acceptance

The recovery email uses the same `auth.email_requested` outbox and SMTP worker as customer authentication emails. Test the rendered message in the configured Mailtrap Sandbox inbox using a dedicated staging administrator. Verify the recipient, subject, token, endpoint instruction and MFA requirement. Do not use production administrator accounts for sandbox acceptance.

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/v1/admin/profile` | Read own administrator profile |
| POST | `/api/v1/admin/password/change` | Change password with current password and TOTP |
| POST | `/api/v1/admin/password/forgot` | Request recovery email |
| POST | `/api/v1/admin/password/reset` | Reset password with emailed token and TOTP |

All routes are backend-only. They do not grant customer impersonation, role changes, pay-in, payout, ledger mutation or financial authorization.
