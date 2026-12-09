from fastapi import APIRouter

from app.api.v1.endpoints import (
    auth,
    beneficiaries,
    health,
    onboarding,
    payment_webhooks,
    salary_accounts,
    split_executions,
    split_rules,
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

# Split-rule configuration and execution
api_router.include_router(split_rules.router)
api_router.include_router(split_executions.router)

# Salary account and incoming salary payments
api_router.include_router(salary_accounts.router)
api_router.include_router(payment_webhooks.router)