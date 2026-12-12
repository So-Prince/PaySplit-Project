> **Provider migration notice (December 2026):** This document contains historical provider assumptions and is not an operational guide for the current integration. PaySplit has selected Monnify. The implemented Monnify scope is Sandbox DVA provisioning, read-only DVA reconciliation, and bank name enquiry. Incoming payment notifications are queued for server-side verification; they do not post salary funds. Disbursement dispatch remains disabled. Do not use any HePaid/Paystack credentials, endpoints, environment variables or instructions below for current deployments. Revalidate legal, settlement, safeguarding, fee and regulatory assumptions against the actual Monnify contract and bank/custody arrangements before production.

# PaySplit Safe Demo Deployment Guide

## 1. Purpose and limits

This guide deploys the PaySplit API as a public technical demonstration. It is not a production deployment and must not process real customer funds or identity data.

The target setup is:

- Render Free Web Service for the FastAPI process.
- Neon Free PostgreSQL project for durable database storage.
- GitHub branch `feature/hepaid-provider-integration` as the source.
- Synthetic data only.

The Render Blueprint in the repository is deliberately configured with automatic deploys off, a generated application secret, a required database connection string, and disabled payment/identity provider credentials.

**The demo environment is intentionally restricted:**

- `APP_ENV=demo` and `DEBUG=false`.
- Salary-account provider is disabled.
- Payout provider is disabled.
- HePaid live API, balance-held settlement, payout live and payout funding gates are false.
- HePaid, Ninja, Paystack and SMTP credentials/flows are rejected by demo configuration validation.
- No background workers are started.
- No real BVN, NIN, bank account details, customer information or live provider credentials may be used.

The deployment exposes the API and interactive documentation for technical review. It is not a complete real-money end-to-end flow. In particular, email delivery is not configured, so registration and verification should not be presented as a working email onboarding journey.

## 2. Prerequisites

You need:

1. A GitHub account with access to `So-Prince/PaySplit-Project`.
2. A Render account connected to that GitHub account.
3. A Neon account.
4. Python 3.12 and Git on your Ubuntu machine.

Never paste database URLs, application secrets or provider credentials into GitHub files, issues, screenshots or chat.

## 3. Create the Neon database first

1. Sign in to Neon and create a new project named `paysplit-demo`.
2. Select **AWS Europe Central 1 (Frankfurt), `eu-central-1`**. Render's Blueprint also places the API in Frankfurt.
3. Create or use a database role dedicated to this demo.
4. In the Neon Connect dialog, choose the pooled connection option for the running application. Copy the connection string and keep it private.
5. For SQLAlchemy with the installed Psycopg 3 driver, use the `postgresql+psycopg://` scheme. Add `sslmode=require` if the connection string does not already include TLS enforcement.

Use the **direct** Neon connection string for the one-time migration step below. Use the **pooled** connection string in Render for the running API.

Neon project regions cannot be changed after creation. Do not put production or personal data in this demo project.

## 4. Apply migrations before creating the Render service

Render's Free Web Service plan does not provide a pre-deploy command or SSH/one-off job workflow. Apply the database migrations from your Ubuntu machine before the first service deployment.

In a terminal:

```bash
git worktree add /tmp/paysplit-demo-migrate feature/hepaid-provider-integration
cd /tmp/paysplit-demo-migrate

python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
```

Set the environment for this isolated migration checkout. Replace the example connection string with the **direct** Neon connection string; do not put it in the repository.

```bash
export APP_ENV=demo
export DEBUG=false
export SALARY_ACCOUNT_PROVIDER=disabled
export PAYMENT_WEBHOOK_PROVIDER=disabled
export PAYOUT_PROVIDER=disabled
export PAYOUT_LIVE_ENABLED=false
export PAYOUT_FUNDING_CONFIRMED=false
export HEPAID_LIVE_API_AVAILABLE=false
export HEPAID_BALANCE_HELD_SETTLEMENT_CONFIRMED=false
export DATABASE_URL='postgresql+psycopg://USER:PASSWORD@DIRECT_HOST/DBNAME?sslmode=require'
export SECRET_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')"

alembic upgrade head
alembic current
```

Confirm that `alembic current` reports the current repository head. If migration fails, stop and resolve the error before deploying the API.

The temporary migration secret is not the Render application secret. Render generates its own `SECRET_KEY` from the Blueprint. Do not reuse or publish either value.

When finished, leave the isolated worktree:

```bash
deactivate
cd -
git worktree remove /tmp/paysplit-demo-migrate
```

If the worktree removal reports that files remain, inspect them before removing anything. Do not force-remove a worktree containing work you need.

## 5. Create the Render service from the Blueprint

1. Sign in to Render and connect the GitHub repository if it is not already connected.
2. Choose **New → Blueprint**.
3. Select `So-Prince/PaySplit-Project` and branch `feature/hepaid-provider-integration`.
4. Render should detect the root `render.yaml`.
5. Review the service configuration before creating it:
   - Service: `paysplit-demo-api`
   - Runtime: Python
   - Region: Frankfurt
   - Plan: Free
   - Build: `pip install -r requirements.txt`
   - Start: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
   - Health check: `/api/v1/health/database`
   - Auto-deploy: Off
6. When prompted for `DATABASE_URL`, enter the **pooled** Neon connection string with the Psycopg 3 SQLAlchemy scheme. Do not enter the direct migration URL.
7. Allow Render to generate `SECRET_KEY`. Do not replace it with a real provider key or a value from another environment.
8. Confirm that no HePaid, Ninja, Paystack or SMTP credentials are configured.
9. Create the service and wait for the build and health check to complete.

The Blueprint sets `autoDeployTrigger: off`. Later GitHub commits will not automatically deploy to the public demo; review and trigger a deploy manually when appropriate.

## 6. Verify the deployment

After Render reports the service as live, replace `YOUR_RENDER_HOST` with the service hostname (without a trailing slash):

```bash
curl -i https://YOUR_RENDER_HOST/
curl -i https://YOUR_RENDER_HOST/api/v1/health
curl -i https://YOUR_RENDER_HOST/api/v1/health/database
curl -i https://YOUR_RENDER_HOST/openapi.json
```

Expected results:

- Root endpoint: HTTP 200 with the PaySplit API welcome response.
- Application health: HTTP 200.
- Database health: HTTP 200 and a connected status.
- OpenAPI: HTTP 200 with the generated API schema.

Then open:

- `https://YOUR_RENDER_HOST/docs` — Swagger UI.
- `https://YOUR_RENDER_HOST/redoc` — ReDoc.

Confirm that responses include the baseline security headers and `Strict-Transport-Security`. Do not use the service with real personal or financial information.

## 7. Important functional limitations

This public demonstration is deliberately restricted. It is suitable for inspecting the API surface, OpenAPI contract, health checks and deployment architecture. It does not establish:

- Successful real email verification or password-reset delivery.
- A complete hosted KYC journey.
- A real salary-account assignment or incoming salary collection.
- A provider-backed payout, settlement or reversal.
- Real end-to-end money movement.
- Production security, legal or regulatory approval.

The current salary-account simulation adapter can return pending or failed outcomes only; it does not create synthetic bank account numbers or claim that an account exists. The demo Blueprint disables even that adapter.

No worker process is deployed. Do not add workers or enable payment provider credentials as a shortcut to make the demo appear more complete.

## 8. Cost and operational caveats

Render Free Web Services sleep after 15 minutes without inbound traffic and may take about a minute to wake. Their local filesystem is ephemeral. Free services are for testing and demonstration, not production.

Neon's current Free plan has usage limits, including 100 compute-hours per project per month and 1 GB storage per project; compute scales to zero when idle. Monitor the current provider dashboard and pricing because limits can change.

The database is persistent independently of the Render filesystem, but this does not replace a production backup and restore strategy. Use the demo database only for synthetic data and delete it when it is no longer needed.

## 9. Cleanup

When the demonstration is finished:

1. Suspend or delete the Render demo web service.
2. Export any non-sensitive demo evidence you intentionally need to keep.
3. Delete the Neon demo project if it is no longer needed.
4. Revoke any temporary credentials that were created for the demo.
5. Confirm that no secrets were committed to Git.

## 10. Official hosting references

- Render FastAPI deployment: https://render.com/docs/deploy-fastapi
- Render Free instance limitations: https://render.com/docs/free
- Render health checks: https://render.com/docs/health-checks
- Render Blueprint specification: https://render.com/docs/blueprint-spec
- Render environment variables: https://render.com/docs/configure-environment-variables
- Render Python version selection: https://render.com/docs/python-version
- Neon Free plan limits: https://neon.com/docs/introduction/pro-plan
- Neon region and project FAQ: https://neon.com/faqs
