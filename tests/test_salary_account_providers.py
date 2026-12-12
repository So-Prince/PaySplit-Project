import pytest

from app.providers.salary_accounts import (
    ProviderNotConfiguredError,
    ProviderProvisioningStatus,
    SalaryAccountProvisioningRequest,
    SalaryAccountProviderResult,
    SimulationSalaryAccountProvider,
    get_salary_account_provider,
)


def build_request():
    return SalaryAccountProvisioningRequest(
        user_reference="user-1001",
        idempotency_key="provision-user-1001-001",
        currency_code="NGN",
    )


def test_simulation_provider_returns_pending_by_default():
    provider = SimulationSalaryAccountProvider()

    result = provider.request_salary_account(build_request())

    assert result.status == ProviderProvisioningStatus.PENDING
    assert result.is_simulated is True
    assert result.provider_name == "paysplit_simulation"
    assert result.provider_account_reference is None
    assert result.account_number is None


def test_simulation_provider_returns_failed_outcome():
    provider = SimulationSalaryAccountProvider(
        outcome="failed"
    )

    result = provider.request_salary_account(build_request())

    assert result.status == ProviderProvisioningStatus.FAILED
    assert result.is_simulated is True
    assert result.failure_code == (
        "SIMULATED_PROVISIONING_FAILURE"
    )
    assert result.account_number is None


def test_simulation_provider_rejects_unsupported_outcome():
    with pytest.raises(ValueError):
        SimulationSalaryAccountProvider(
            outcome="succeeded"
        )


def test_simulation_provider_reference_is_idempotent():
    provider = SimulationSalaryAccountProvider()

    first_result = provider.request_salary_account(
        build_request()
    )

    second_result = provider.request_salary_account(
        build_request()
    )

    assert (
        first_result.provider_request_reference
        == second_result.provider_request_reference
    )


def test_simulation_provider_reference_changes_for_new_request():
    provider = SimulationSalaryAccountProvider()

    first_request = build_request()

    second_request = SalaryAccountProvisioningRequest(
        user_reference="user-1001",
        idempotency_key="provision-user-1001-002",
        currency_code="NGN",
    )

    first_result = provider.request_salary_account(
        first_request
    )

    second_result = provider.request_salary_account(
        second_request
    )

    assert (
        first_result.provider_request_reference
        != second_result.provider_request_reference
    )


def test_successful_provider_result_requires_account_details():
    with pytest.raises(ValueError):
        SalaryAccountProviderResult(
            provider_name="test_provider",
            status=ProviderProvisioningStatus.SUCCEEDED,
            provider_request_reference="request-001",
        )


def test_failed_provider_result_requires_failure_details():
    with pytest.raises(ValueError):
        SalaryAccountProviderResult(
            provider_name="test_provider",
            status=ProviderProvisioningStatus.FAILED,
            provider_request_reference="request-001",
        )


def test_provider_factory_returns_simulation_provider(monkeypatch):
    from app.providers.salary_accounts import factory

    monkeypatch.setattr(factory.settings, "salary_account_provider", "simulation")
    provider = get_salary_account_provider()

    assert isinstance(
        provider,
        SimulationSalaryAccountProvider,
    )


def test_provider_factory_rejects_disabled_provider(monkeypatch):
    from app.providers.salary_accounts import factory

    monkeypatch.setattr(
        factory.settings,
        "salary_account_provider",
        "disabled",
    )

    with pytest.raises(ProviderNotConfiguredError):
        get_salary_account_provider()
