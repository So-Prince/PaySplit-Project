from app.core.config import settings
from app.providers.salary_accounts.base import SalaryAccountProvider
from app.providers.salary_accounts.simulation import (
    SimulationSalaryAccountProvider,
)
from app.providers.salary_accounts.paystack import PaystackSalaryAccountProvider
from app.providers.salary_accounts.hepaid import HePaidSalaryAccountProvider


class ProviderNotConfiguredError(Exception):
    """Raised when no salary-account provider is available."""


def get_salary_account_provider() -> SalaryAccountProvider:
    """
    Return the configured salary-account provider.

    Paystack DVA assignment is asynchronous. The account remains pending
    until an authenticated assignment webhook is reconciled.
    """

    provider_name = settings.salary_account_provider.strip().lower()

    if provider_name == "simulation":
        return SimulationSalaryAccountProvider(
            outcome=settings.salary_account_simulation_outcome
        )

    if provider_name == "hepaid":
        if settings.hepaid_secret_key is None:
            raise ProviderNotConfiguredError(
                "HePaid salary-account credentials are not configured."
            )
        return HePaidSalaryAccountProvider()

    if provider_name == "paystack":
        if settings.paystack_secret_key is None:
            raise ProviderNotConfiguredError(
                "Paystack salary-account credentials are not configured."
            )
        return PaystackSalaryAccountProvider(
            secret_key=settings.paystack_secret_key.get_secret_value(),
            base_url=settings.paystack_base_url,
            preferred_bank=settings.paystack_dva_preferred_bank,
        )

    if provider_name == "disabled":
        raise ProviderNotConfiguredError(
            "Salary-account provisioning is currently disabled."
        )

    raise ProviderNotConfiguredError(
        "The configured salary-account provider is unsupported."
    )