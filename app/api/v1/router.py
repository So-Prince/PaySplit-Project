from fastapi import APIRouter

from app.api.v1.endpoints import (
    auth,
    beneficiaries,
    health,
    hepaid_webhooks,
    notifications,
    onboarding,
    payment_webhooks,
    paystack_salary_account_webhooks,
    paystack_salary_account_assignment_webhooks,
    paystack_salary_account_charge_webhooks,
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
api_router.include_router(users.router)
api_router.include_router(verification.router)
api_router.include_router(onboarding.router)

# Destination management
api_router.include_router(wallets.router)
api_router.include_router(beneficiaries.router)

# Split-rule configuration, execution and financial history
api_router.include_router(split_rules.router)
api_router.include_router(split_executions.router)
api_router.include_router(transactions.router)

# Salary account and incoming salary payments
api_router.include_router(salary_accounts.router)
api_router.include_router(payment_webhooks.router)
api_router.include_router(hepaid_webhooks.router)
api_router.include_router(paystack_salary_account_webhooks.router)
api_router.include_router(paystack_salary_account_assignment_webhooks.router)
api_router.include_router(paystack_salary_account_charge_webhooks.router)

# In-app financial activity notifications
api_router.include_router(notifications.router)

# External beneficiary payout provider webhooks
api_router.include_router(payout_webhooks.router)
