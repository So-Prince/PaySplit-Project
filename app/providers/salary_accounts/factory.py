from app.core.config import settings
from app.providers.salary_accounts.base import SalaryAccountProvider
from app.providers.salary_accounts.simulation import SimulationSalaryAccountProvider
from app.providers.salary_accounts.monnify import MonnifySalaryAccountProvider


class ProviderNotConfiguredError(Exception):
    """Raised when no salary-account provider is available."""


def get_salary_account_provider() -> SalaryAccountProvider:
    provider_name = settings.salary_account_provider.strip().lower()
    if provider_name == "simulation":
        return SimulationSalaryAccountProvider(outcome=settings.salary_account_simulation_outcome)
    if provider_name == "monnify":
        try:
            return MonnifySalaryAccountProvider()
        except (RuntimeError, ValueError) as exc:
            raise ProviderNotConfiguredError("Monnify Sandbox is not configured.") from exc
    if provider_name == "disabled":
        raise ProviderNotConfiguredError("Salary-account provisioning is currently disabled.")
    raise ProviderNotConfiguredError("The configured salary-account provider is unsupported.")
