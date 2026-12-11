"""Read-only HePaid payout connectivity and configuration preflight.

This command never creates recipients, initiates transfers or changes the ledger.
"""
import argparse
import json

from app.core.config import settings
from app.services.payout_providers import (
    PayoutProviderError,
    get_payout_provider,
)


def run_payout_preflight(provider=None):
    """Check provider authentication and bank-directory access without moving money.

    HePaid's currently supplied API contract has no balance inquiry endpoint.
    In that case report a successful connectivity check but an incomplete payout
    preflight; never invent a balance or treat an unavailable balance as zero.
    """
    owns_provider = provider is None
    provider = provider or get_payout_provider()
    try:
        banks = provider.list_banks()
        checks = {
            "bank_directory_access": {
                "status": "passed",
                "returned_bank_count": len(banks),
            },
        }
        status = "passed"
        try:
            balance_minor = provider.get_balance_minor(currency_code="NGN")
        except PayoutProviderError as exc:
            if (
                provider.name != "hepaid"
                or exc.code != "hepaid_balance_contract_pending"
            ):
                raise
            status = "incomplete"
            checks["ngn_balance_access"] = {
                "status": "blocked",
                "reason_code": exc.code,
                "message": (
                    "HePaid has not supplied a documented balance inquiry "
                    "contract. No balance was inferred."
                ),
                "currency_code": "NGN",
            }
        else:
            checks["ngn_balance_access"] = {
                "status": "passed",
                "balance_minor": balance_minor,
                "currency_code": "NGN",
            }

        checks["live_dispatch_enabled"] = settings.payout_live_enabled
        checks["funding_confirmed"] = settings.payout_funding_confirmed
        return {
            "status": status,
            "provider": provider.name,
            "checks": checks,
            "money_moved": False,
            "scope": (
                "Read-only provider authentication, bank-directory and, when "
                "documented, balance checks. This does not validate a transfer, "
                "settlement, fee, funding arrangement or reconciliation."
            ),
        }
    finally:
        if owns_provider:
            close = getattr(provider, "close", None)
            if close:
                close()


def main():
    parser = argparse.ArgumentParser(
        description="Read-only payout-provider connectivity preflight"
    )
    parser.parse_args()
    try:
        result = run_payout_preflight()
    except PayoutProviderError as exc:
        result = {
            "status": "failed",
            "provider": settings.payout_provider,
            "error_code": exc.code,
            "message": str(exc),
            "money_moved": False,
        }
        print(json.dumps(result, indent=2))
        raise SystemExit(1)
    print(json.dumps(result, indent=2))
    if result["status"] != "passed":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
