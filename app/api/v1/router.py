from fastapi import APIRouter

from app.api.v1.endpoints import (
    auth,
    beneficiaries,
    health,
    onboarding,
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