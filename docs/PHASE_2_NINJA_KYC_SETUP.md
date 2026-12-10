# PaySplit Phase 2 — Ninja BVN/NIN Hosted KYC Setup

## Scope

PaySplit uses Ninja for Nigerian BVN and NIN identity verification. The customer-facing identity capture, selfie comparison and liveness challenge run on Ninja's hosted KYC page. PaySplit's backend creates the one-time link and trusts only a signed `verification.completed` webhook.

The backend deliberately does not store raw BVN/NIN values, registry payloads, selfies or video. It stores the PaySplit user/session correlation, Ninja verification reference, provider outcome and timestamps.

## Required Ninja setup

Create **two separate hosted KYC flows** in the Ninja dashboard, first in Sandbox mode:

### NIN flow
- Accepted ID types: `nin` only.
- Required fields: `first_name`, `last_name` (source: business); `date_of_birth` (source: customer).
- Enable `selfie_required=true`.
- Enable `liveness_required=true`.
- Use the Ninja default selfie and liveness thresholds unless a documented risk decision approves another value.
- Set the webhook URL to `https://<your-api-host>/api/v1/webhooks/ninja`.

### BVN flow
- Same configuration, but accepted ID type: `bvn` only.
- Use the same webhook URL. Ninja creates a separate signing secret for each flow.

Do not set `min_age` until PaySplit's legal/compliance owner has approved the applicable minimum-age policy. If the policy is 18+, set `rules.min_age=18` on both flows. Do not infer age from the profile or client.

Ninja's hosted KYC flow supports ID matching, selfie comparison and an active liveness video challenge. The documented sandbox API base is `https://api.sandbox.ninja.boucloud.io` and sandbox secret keys begin `sk_sandbox_`. The live API base is `https://api.ninja.boucloud.io` and live secret keys begin `sk_` (not `sk_sandbox_`). Ninja's live links require approved Ninja KYB. A plain direct REST verify call does not complete the selfie/liveness step; it cannot satisfy PaySplit's mandatory liveness gate by itself.

## Environment configuration

Copy these values from the matching Ninja environment into the deployment secret manager or local untracked `.env` file:

```dotenv
NINJA_API_KEY=sk_sandbox_REPLACE_ME
NINJA_BASE_URL=https://api.sandbox.ninja.boucloud.io

# Live only after Ninja KYB approval and controlled production sign-off:
# NINJA_API_KEY=sk_REPLACE_WITH_LIVE_SECRET
# NINJA_BASE_URL=https://api.ninja.boucloud.io

NINJA_NIN_FLOW_ID=vf_REPLACE_WITH_NIN_FLOW
NINJA_NIN_WEBHOOK_SECRET=REPLACE_WITH_NIN_FLOW_SIGNING_SECRET

NINJA_BVN_FLOW_ID=vf_REPLACE_WITH_BVN_FLOW
NINJA_BVN_WEBHOOK_SECRET=REPLACE_WITH_BVN_FLOW_SIGNING_SECRET

KYC_LIVENESS_REQUIRED=true
```

Each flow's signing secret is distinct. Never commit these values or send them in chat. Keep sandbox keys with the sandbox host and live keys/flow IDs/secrets with the live host. Live hosted links require Ninja business KYB approval. Copy the tested sandbox flows to Live in Ninja's dashboard, then configure the live flow IDs and their newly issued signing secrets.

The backend rejects a configured flow ID unless its corresponding webhook secret is also configured.

## Backend API

The customer must already be authenticated, email-verified, active, and have a completed Nigerian profile.

Start a hosted NIN journey:

```http
POST /api/v1/verification/hosted-link?identity_type=nin
Authorization: Bearer <PaySplit access token>
```

Start a hosted BVN journey:

```http
POST /api/v1/verification/hosted-link?identity_type=bvn
Authorization: Bearer <PaySplit access token>
```

The response contains:
- `verification`: the PaySplit verification record and current status.
- `verification_url`: one-time Ninja-hosted URL. The client should open it for the customer; do not log it.
- `expires_at`: provider expiry, when supplied.
- `sandbox`: provider environment indicator.

The customer completes the ID, DOB, selfie and liveness steps on Ninja's hosted page. The browser redirect is informational only; it must never activate financial eligibility.

## Webhook contract and security

Ninja posts `verification.completed` to:

```
POST /api/v1/webhooks/ninja
```

PaySplit verifies `X-Ninja-Signature` as `hmac-sha256=<hex>` over the exact raw request bytes using the signing secret for the configured flow. The comparison is constant-time.

The event is correlated using Ninja's verification ID and PaySplit's opaque `customer_ref`. PaySplit also checks:
- the event belongs to the configured NIN or BVN flow;
- the event's identity type matches the PaySplit verification record;
- the sandbox/live indicator matches the configured Ninja base URL;
- the provider event ID has not already been processed.

Only the authoritative provider outcome updates KYC:
- `verified` → identity approved and liveness approved;
- `review` → pending manual review; restricted financial operations remain blocked;
- `mismatch`, `not_found`, `underage`, `face_mismatch`, `liveness_failed` → rejected;
- unknown outcomes → pending review and blocked.

Duplicate webhook delivery is idempotent. Unmatched, incorrectly signed, cross-flow or cross-environment events are rejected. The webhook body is not retained.

## Database migration

Apply the new migration after deploying the code:

```bash
alembic upgrade head
```

It adds:
- `provider_customer_reference` for correlation to the hosted Ninja session;
- `provider_event_id` with a unique index for webhook idempotency.

## Sandbox acceptance checklist

1. Configure the sandbox API key (`sk_sandbox_...`), sandbox base URL, both sandbox flow IDs and both per-flow webhook secrets.
2. Apply `alembic upgrade head`.
3. Complete the NIN hosted flow using Ninja's sandbox identity test data (James Bond, 1975-01-01; test ID 77777777777). Ninja's documented sandbox hosted-KYC flow simulates selfie acceptance and liveness; sandbox verifications are free.
4. Complete the BVN hosted flow using the same sandbox test identity.
5. Confirm a signed webhook changes the record to `approved` and `liveness_status=approved`.
6. Replay the same webhook and confirm it is acknowledged as a duplicate without a second state change.
7. Send an invalid signature, wrong flow, wrong identity type and wrong sandbox flag; each must be rejected.
8. Confirm review, not-found, mismatch, face-mismatch and liveness-failed outcomes never grant restricted financial access.
9. Confirm no BVN/NIN, registry payload, selfie, video, or one-time URL appears in application logs or the verification table.
10. Repeat against Live only after Ninja KYB, live key issuance, flow copy-to-live, legal/privacy approval and a controlled production acceptance plan.

## Current evidence boundary

Repository code and automated tests do not prove that Ninja credentials, hosted flows, webhook delivery, registry access, live billing, legal basis/consent, data-processing terms or production KYB approval are configured. Those require actual Ninja dashboard setup and controlled provider-backed acceptance. Until then, use sandbox and keep PaySplit restricted financial operations subject to the existing KYC eligibility gate.
