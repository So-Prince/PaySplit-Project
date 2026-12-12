# Dojah backend BVN lookup (Sandbox)

PaySplit exposes a backend-only BVN lookup for Swagger/API testing. It uses Dojah's documented server-side endpoint:

- `GET https://sandbox.dojah.io/api/v1/kyc/bvn`
- Query: `bvn` (11 digits)
- Headers: `AppId: <sandbox app id>` and `Authorization: <sandbox secret>` (no Bearer prefix)

## PaySplit endpoint

`POST /api/v1/verification/bvn/lookup`

Requires an authenticated, active, email-verified Nigerian user with a completed profile. Request body:

```json
{ "bvn": "22222222222" }
```

Use only Dojah's documented Sandbox test BVN. Never use a real BVN for development or paste identity numbers into tickets, logs, or chat.

PaySplit compares only the returned first and last names against the authenticated user's profile. The BVN and raw provider response are not stored or logged.

## KYC decision boundary

A successful registry lookup confirms a name match only. It does not prove selfie/liveness. The record therefore remains `pending_review` with `liveness_required=true` and `liveness_status=not_started`; it cannot satisfy the full KYC gate or unlock restricted financial actions. A name mismatch is rejected.

## Hosted EasyOnboard

The existing `/verification/hosted-link` path remains separate. EasyOnboard is an interactive flow and its hosted session-initiation request currently receives HTTP 403 from the provider. This lookup endpoint does not pretend to fix or bypass that provider permission failure. The hosted flow should only be retried after Dojah confirms the Sandbox app has access to the selected EasyOnboard workflow.

All PaySplit tests remain Sandbox-only. Live Dojah and Monnify environments, live funding, and payout dispatch are out of scope.