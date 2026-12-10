import pytest
from pydantic import ValidationError

from app.core.config import Settings


def build_settings(**overrides):
    values = {
        "database_url": "sqlite://",
        "secret_key": "test-secret-key",
        "app_env": "development",
        "salary_account_provider": "simulation",
        "salary_account_simulation_outcome": "pending",
        "salary_account_currency_code": "NGN",
        "payment_webhook_provider": "disabled",
    }

    values.update(overrides)

    return Settings(_env_file=None, **values)


def test_development_allows_simulation_provider():
    settings = build_settings()

    assert settings.app_env == "development"
    assert settings.salary_account_provider == "simulation"


def test_production_rejects_simulation_provider():
    with pytest.raises(ValidationError):
        build_settings(
            app_env="production",
            salary_account_provider="simulation",
        )


def test_prod_alias_rejects_simulation_provider():
    with pytest.raises(ValidationError):
        build_settings(
            app_env="prod",
            salary_account_provider="simulation",
        )


def test_production_allows_disabled_provider():
    settings = build_settings(
        app_env="production",
        salary_account_provider="disabled",
    )

    assert settings.salary_account_provider == "disabled"


def test_simulation_rejects_invalid_outcome():
    with pytest.raises(ValidationError):
        build_settings(
            salary_account_simulation_outcome="succeeded",
        )


def test_simulation_allows_failed_outcome():
    settings = build_settings(
        salary_account_simulation_outcome="failed",
    )

    assert settings.salary_account_simulation_outcome == "failed"
def test_salary_account_currency_is_normalized():
    settings = build_settings(
        salary_account_currency_code="ngn",
    )

    assert settings.salary_account_currency_code == "NGN"


def test_salary_account_rejects_invalid_currency():
    with pytest.raises(ValidationError):
        build_settings(
            salary_account_currency_code="NG",
        )


def test_salary_account_rejects_empty_provider():
    with pytest.raises(ValidationError):
        build_settings(
            salary_account_provider=" ",
        )