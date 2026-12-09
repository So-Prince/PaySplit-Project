import hashlib

from app.providers.salary_accounts.base import (
    ProviderProvisioningStatus,
    SalaryAccountProvisioningRequest,
    SalaryAccountProviderResult,
)


class SimulationSalaryAccountProvider:
    """
    Simulated salary-account provider.

    This adapter never:
    - Creates real bank accounts.
    - Generates fake bank account numbers.
    - Receives money.
    - Executes transfers.

    Supported outcomes:
        pending
        failed
    """

    provider_name = "paysplit_simulation"

    def __init__(self, outcome: str = "pending"):
        supported_outcomes = {"pending", "failed"}

        normalized_outcome = outcome.strip().lower()

        if normalized_outcome not in supported_outcomes:
            raise ValueError(
                "Simulation outcome must be 'pending' or 'failed'."
            )

        self.outcome = normalized_outcome

    def _build_request_reference(
        self,
        idempotency_key: str,
    ) -> str:
        """
        Generate a stable reference for the same logical request.
        """

        digest = hashlib.sha256(
            idempotency_key.encode("utf-8")
        ).hexdigest()

        return f"sim_{digest[:24]}"

    def request_salary_account(
        self,
        request: SalaryAccountProvisioningRequest,
    ) -> SalaryAccountProviderResult:

        provider_reference = self._build_request_reference(
            request.idempotency_key
        )

        if self.outcome == "pending":
            return SalaryAccountProviderResult(
                provider_name=self.provider_name,
                status=ProviderProvisioningStatus.PENDING,
                provider_request_reference=provider_reference,
                currency_code=request.currency_code,
                is_simulated=True,
            )

        return SalaryAccountProviderResult(
            provider_name=self.provider_name,
            status=ProviderProvisioningStatus.FAILED,
            provider_request_reference=provider_reference,
            currency_code=request.currency_code,
            failure_code="SIMULATED_PROVISIONING_FAILURE",
            failure_message=(
                "This is a simulated provisioning failure. "
                "No real banking provider was contacted."
            ),
            is_simulated=True,
        )