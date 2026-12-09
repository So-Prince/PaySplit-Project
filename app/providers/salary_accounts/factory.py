from app.core.config import settings
from app.providers.salary_accounts.base import SalaryAccountProvider
from app.providers.salary_accounts.simulation import (
    SimulationSalaryAccountProvider,
)


class ProviderNotConfiguredError(Exception):
    """Raised when no salary-account provider is available."""


def get_salary_account_provider() -> SalaryAccountProvider:
    """
    Return the configured salary-account provider.

    Only the simulation provider is currently implemented.
    """

    provider_name = settings.salary_account_provider.strip().lower()

    if provider_name == "simulation":
        return SimulationSalaryAccountProvider(
            outcome=settings.salary_account_simulation_outcome
        )

    if provider_name == "disabled":
        raise ProviderNotConfiguredError(
            "Salary-account provisioning is currently disabled."
        )

    raise ProviderNotConfiguredError(
        "The configured salary-account provider is unsupported."
    )