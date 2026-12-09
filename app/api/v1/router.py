from fastapi import APIRouter

from app.api.v1.endpoints import (
    auth,
    beneficiaries,
    health,
    onboarding,
    payment_webhooks,
    salary_accounts,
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

# Phase 4: Destination management
api_router.include_router(wallets.router)
api_router.include_router(beneficiaries.router)

# Phase 4.3: Split Rule management
api_router.include_router(split_rules.router)

# Phase 5.1: Salary account and salary settings
api_router.include_router(salary_accounts.router)
# Phase 7: verified incoming-payment events and salary receipt posting
api_router.include_router(payment_webhooks.router)
