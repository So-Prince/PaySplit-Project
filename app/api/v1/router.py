from fastapi import APIRouter

from app.api.v1.endpoints import (
    auth,
    admin,
    admin_customers,
    admin_account,
    admin_sandbox_payouts,
    beneficiaries,
    health,
    dojah_kyc,
    dojah_webhooks,
    notifications,
    onboarding,
    payment_webhooks,
    payout_webhooks,
    salary_accounts,
    split_executions,
    split_rules,
    transactions,
    users,
    verification,
    wallets,
)

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(admin.router)
api_router.include_router(admin_customers.router)
api_router.include_router(admin_account.router)
api_router.include_router(admin_sandbox_payouts.router)
api_router.include_router(users.router)
api_router.include_router(verification.router)
api_router.include_router(dojah_kyc.router)
api_router.include_router(dojah_webhooks.router)
api_router.include_router(onboarding.router)

api_router.include_router(wallets.router)
api_router.include_router(beneficiaries.router)
api_router.include_router(split_rules.router)
api_router.include_router(split_executions.router)
api_router.include_router(transactions.router)
api_router.include_router(salary_accounts.router)
api_router.include_router(payment_webhooks.router)
api_router.include_router(payout_webhooks.router)
api_router.include_router(notifications.router)
