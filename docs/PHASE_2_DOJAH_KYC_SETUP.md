# Phase 2 — Dojah BVN/NIN KYC setup

**Provider:** Dojah EasyOnboard. **Current scope:** BVN only. **Code status:** BVN SDK-session configuration, hosted verification URL and signed-webhook integration implemented; sandbox acceptance has been exercised successfully. **NIN:** disabled until a separate NIN widget is correctly configured and published. **Production:** not approved.

## Dashboard prerequisites
1. Create an app in Dojah Developers → Configuration; retrieve sandbox App ID and secret key.
2. Publish the BVN EasyOnboard widget with the BVN government-data check and selfie/liveness. The current PaySplit API exposes BVN only. Do not expose NIN until its separate widget is correctly configured, published and added to the staging environment.
3. Subscribe the app to `kyc_widget`, callback `https://<api-host>/api/v1/webhooks/dojah`.
4. Retrieve the webhook subscription signing secret. It is not the API secret key.

## Environments
- Sandbox: `https://sandbox.dojah.io`; BVN test `22222222222`; NIN test `70123456789`; mock responses, no wallet charges.
- Production: `https://api.dojah.io`; live results and billable wallet calls.
- Keep App ID, secret key, webhook secret and widget IDs separate between environments.

## Configuration
Set in untracked `.env` or deployment secret manager:
```dotenv
DOJAH_ENV=sandbox
DOJAH_BASE_URL=https://sandbox.dojah.io
DOJAH_APP_ID=
DOJAH_SECRET_KEY=
DOJAH_WEBHOOK_SECRET=
DOJAH_BVN_WIDGET_ID=
# NIN is intentionally not enabled in the current API release.
DOJAH_NIN_WIDGET_ID=
KYC_LIVENESS_REQUIRED=true
```
Dojah REST authentication is `Authorization: <secret>` and `AppId: <app-id>`; no Bearer prefix. Never expose secrets in frontend code or commit them.

## PaySplit flow
Authenticated, active, email-verified Nigerian users with completed profiles call `POST /api/v1/verification/sdk-session?identity_type=bvn`. The API schema rejects `nin` until the NIN widget is ready. The response includes `app_id`, `public_key`, `widget_id`, `reference_id`, `email`, `metadata`, `sandbox`, and `verification_url`. The hosted URL is assembled as `https://identity.dojah.io/?widget_id=<configured BVN widget ID>&reference_id=<generated reference ID>`; it uses the same opaque reference persisted on the verification record and expected in Dojah's webhook. The client can open `verification_url` directly or use the returned public SDK configuration with Dojah's generated Web SDK snippet. The Dojah secret key is never returned to the client. Dojah posts a `kyc_widget` event to `POST /api/v1/webhooks/dojah`. PaySplit verifies `x-dojah-signature` as HMAC-SHA256 of the exact raw body using the subscription secret. Browser callbacks and redirects are not authoritative.

Approval requires Completed, top-level success, matching reference/customer correlation and identity type, successful selected ID step and selfie/liveness step, and successful status for every other configured step. If the webhook includes a widget ID, it must match the configured widget. A Completed status alone is not approval.

## Legacy verification records

Existing records created by the retired Ninja integration are preserved for audit and historical traceability. PaySplit does not rewrite those records as Dojah verifications. Current verification status and financial eligibility use Dojah records only; an old Ninja approval cannot unlock restricted financial actions, and an old Ninja pending session cannot block a new Dojah session. No destructive data migration is required.

## Acceptance matrix
- BVN sandbox happy path.
- NIN initiation is rejected by the API while the NIN widget is unavailable.
- Mismatch/failure, Pending, Failed, Abandoned and upstream-unavailable outcomes.
- Invalid HMAC, unknown reference, wrong widget/type/correlation.
- Duplicate and out-of-order webhook deliveries.
- Completed event with failed/missing ID, selfie/liveness, or any configured step never approves.
- Sandbox records AML as `not_tested` and does not make AML a sandbox approval gate; production requires explicit AML success and remains fail-closed.
- Financial eligibility remains blocked until approved KYC.
- Confirm sandbox-tagged sessions and webhook deliveries in Dojah dashboard.

PaySplit stores only provider references, internal correlation, normalized status and safe decision metadata. It does not store raw BVN/NIN, registry payloads, selfie/video, documents, temporary file URLs or raw webhook bodies. Mocked tests do not prove provider connectivity.

## Production gates
Do not switch live KYC until Dojah account/KYB and production API access are approved; production widgets and webhook subscription are configured; wallet funding/pricing is reviewed; data-processing, retention and cross-border terms are reviewed; Nigerian legal/compliance approval is obtained; and a controlled smoke-test/rollback plan is approved. This document does not authorise production customer use.

Official docs: https://docs.dojah.io/api-reference/get-started/environments ; https://docs.dojah.io/api-reference/get-started/authentication ; https://docs.dojah.io/api-reference/get-started/sandbox-test-data ; https://docs.dojah.io/api-reference/hosted-flows-easyonboard/verification-link ; https://docs.dojah.io/api-reference/hosted-flows-easyonboard/flow-results-webhooks ; https://docs.dojah.io/api-reference/core-concepts/webhooks-signatures
