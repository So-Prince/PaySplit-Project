"""Read-only Paystack payout connectivity and configuration preflight.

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
    owns_provider = provider is None
    provider = provider or get_payout_provider()
    try:
        banks = provider.list_banks()
        balance_minor = provider.get_balance_minor(currency_code="NGN")
        return {
            "status": "passed",
            "provider": provider.name,
            "checks": {
                "bank_directory_access": {
                    "status": "passed",
                    "returned_bank_count": len(banks),
                },
                "ngn_balance_access": {
                    "status": "passed",
                    "balance_minor": balance_minor,
                    "currency_code": "NGN",
                },
                "live_dispatch_enabled": settings.payout_live_enabled,
                "funding_confirmed": settings.payout_funding_confirmed,
            },
            "money_moved": False,
            "scope": (
                "Read-only provider authentication, bank-directory and balance "
                "checks. This does not validate a transfer, settlement, fee, "
                "funding arrangement or reconciliation."
            ),
        }
    finally:
        if owns_provider:
            close = getattr(provider, "close", None)
            if close:
                close()


def main():
    parser = argparse.ArgumentParser(description="Read-only Paystack payout preflight")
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


if __name__ == "__main__":
    main()
