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
        "monnify_api_key": None,
        "monnify_secret_key": None,
        "monnify_contract_code": None,
        "dojah_app_id": None,
        "dojah_secret_key": None,
        "dojah_webhook_secret": None,
        "dojah_bvn_widget_id": None,
        "dojah_nin_widget_id": None,
        "smtp_host": None,
        "smtp_username": None,
        "smtp_password": None,
        "smtp_from_email": None,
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


def test_production_allows_disabled_salary_provider_with_valid_dojah_live_config():
    settings = build_settings(
        app_env="production",
        salary_account_provider="disabled",
        dojah_env="production",
        dojah_base_url="https://api.dojah.io",
        dojah_app_id="test-live-app-id",
        dojah_secret_key="test-live-secret",
        dojah_webhook_secret="test-live-webhook-secret",
        dojah_bvn_widget_id="test-live-bvn-widget",
        dojah_nin_widget_id="test-live-nin-widget",
    )

    assert settings.salary_account_provider == "disabled"
    assert settings.dojah_env == "production"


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


def test_demo_environment_allows_only_non_live_provider_configuration():
    settings = build_settings(
        app_env="demo",
        debug=False,
        salary_account_provider="disabled",
        payout_provider="disabled",
        payout_live_enabled=False,
        payout_funding_confirmed=False,
    )

    assert settings.app_env == "demo"
    assert settings.salary_account_provider == "disabled"
    assert settings.payout_provider == "disabled"


def test_demo_environment_rejects_debug_mode():
    with pytest.raises(ValidationError):
        build_settings(
            app_env="demo",
            debug=True,
            salary_account_provider="disabled",
        )


def test_demo_environment_rejects_unsupported_payout_provider():
    with pytest.raises(ValidationError):
        build_settings(
            app_env="demo",
            salary_account_provider="disabled",
            payout_provider="legacy_provider",
        )


def test_demo_environment_rejects_dojah_credentials():
    with pytest.raises(ValidationError):
        build_settings(
            app_env="demo",
            salary_account_provider="disabled",
            dojah_secret_key="dojah_sandbox_demo_only",
        )


def test_production_rejects_monnify_sandbox_credentials_and_provider():
    with pytest.raises(ValidationError, match="Monnify Sandbox"):
        build_settings(
            app_env="production",
            salary_account_provider="monnify",
            monnify_env="sandbox",
            monnify_base_url="https://sandbox.monnify.com",
            monnify_api_key="sandbox-api-key",
            monnify_secret_key="sandbox-secret-key",
            monnify_contract_code="sandbox-contract",
        )
