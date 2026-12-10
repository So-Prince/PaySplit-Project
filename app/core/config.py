from functools import lru_cache
import ipaddress

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "PaySplit API"
    app_env: str = "development"
    debug: bool = False

    api_v1_prefix: str = "/api/v1"

    database_url: str
    secret_key: SecretStr
    admin_mfa_encryption_key: SecretStr | None = None

    # Comma-separated CIDRs for reverse proxies allowed to supply X-Forwarded-For.
    # Empty by default: only the direct ASGI peer address is trusted.
    trusted_proxy_cidrs: str = ""
    # Optional network allowlist for the entire administrator API, including login.
    admin_allowed_cidrs: str = ""

    beneficiary_encryption_key: SecretStr | None = None
    salary_account_encryption_key: SecretStr | None = None

    # Salary-account provider configuration
    salary_account_provider: str = "simulation"
    salary_account_simulation_outcome: str = "pending"
    salary_account_currency_code: str = "NGN"

    # Incoming-payment webhook. A provider-specific adapter and secret
    # must be configured before accepting production traffic.
    payment_webhook_provider: str = "disabled"
    payment_webhook_secret: SecretStr | None = None

    # External beneficiary payout configuration. Live payouts are opt-in
    # and require a separately confirmed funding/settlement arrangement.
    payout_provider: str = "disabled"
    payout_live_enabled: bool = False
    payout_funding_confirmed: bool = False
    paystack_secret_key: SecretStr | None = None
    paystack_webhook_secret: SecretStr | None = None
    paystack_base_url: str = "https://api.paystack.co"
    paystack_dva_preferred_bank: str = "test-bank"

    # HePaid is the selected payment gateway. The test API is the only
    # available environment until HePaid deploys its production API.
    hepaid_secret_key: SecretStr | None = None
    hepaid_webhook_secret: SecretStr | None = None
    hepaid_base_url: str = "https://hepaid-be-dev-14573850302.europe-west1.run.app/v1"
    hepaid_live_api_available: bool = False
    hepaid_balance_held_settlement_confirmed: bool = False

    # Ninja identity verification. Sandbox is the safe default.
    ninja_api_key: SecretStr | None = None
    ninja_base_url: str = "https://api.sandbox.ninja.boucloud.io"
    # Fail closed until the product/compliance liveness requirement is confirmed.
    kyc_liveness_required: bool = True

    log_level: str = "INFO"

    # Authentication
    access_token_expire_minutes: int = 15
    refresh_token_expire_days: int = 7
    email_verification_expire_minutes: int = 30
    password_reset_expire_minutes: int = 15

    # Transactional email delivery (SMTP). Credentials are never logged.
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_from_email: str | None = None
    smtp_use_starttls: bool = True
    smtp_timeout_seconds: int = 10

    # Email links
    frontend_base_url: str = "http://localhost:3000"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    @model_validator(mode="after")
    def validate_salary_account_provider(self):
        for setting_name, configured_networks in (
            ("TRUSTED_PROXY_CIDRS", self.trusted_proxy_cidrs),
            ("ADMIN_ALLOWED_CIDRS", self.admin_allowed_cidrs),
        ):
            for cidr in configured_networks.split(","):
                value = cidr.strip()
                if value:
                    try:
                        ipaddress.ip_network(value, strict=False)
                    except ValueError as exc:
                        raise ValueError(f"{setting_name} must contain valid comma-separated IP networks.") from exc

        environment = self.app_env.lower()
        provider = self.salary_account_provider.strip().lower()

        if (
            environment in {"production", "prod"}
            and provider == "simulation"
        ):
            raise ValueError(
                "The simulation salary-account provider "
                "cannot be used in production."
            )

        if provider == "simulation":
            outcome = self.salary_account_simulation_outcome.lower()

            if outcome not in {"pending", "failed"}:
                raise ValueError(
                    "Simulation outcome must be 'pending' or 'failed'."
                )
        currency = self.salary_account_currency_code.strip().upper()

        if len(currency) != 3 or not currency.isalpha():
            raise ValueError(
                "Salary-account currency code must contain "
                "exactly three letters."
            )

        self.salary_account_currency_code = currency

        if environment in {"production", "prod"} and provider == "hepaid":
            if not self.hepaid_balance_held_settlement_confirmed:
                raise ValueError("HePaid virtual accounts require confirmed balance-held settlement; direct-split settlement is unsupported.")
            if self.hepaid_secret_key is None or not self.hepaid_secret_key.get_secret_value().strip():
                raise ValueError("HEPAID_SECRET_KEY is required for production salary-account provisioning.")
            if self.hepaid_webhook_secret is None or not self.hepaid_webhook_secret.get_secret_value().strip():
                raise ValueError("HEPAID_WEBHOOK_SECRET is required for production salary-account provisioning.")
            if self.salary_account_encryption_key is None or not self.salary_account_encryption_key.get_secret_value().strip():
                raise ValueError("SALARY_ACCOUNT_ENCRYPTION_KEY is required for production salary-account provisioning.")

        if provider == "paystack":
            raise ValueError("Paystack is no longer a supported salary-account provider; use SALARY_ACCOUNT_PROVIDER=hepaid.")


        if not provider.strip():
            raise ValueError(
                "Salary-account provider cannot be empty."
            )

        self.salary_account_provider = provider

        webhook_provider = self.payment_webhook_provider.strip().lower()
        if webhook_provider != "disabled":
            raise ValueError("The legacy generic payment webhook is disabled; use the HePaid webhook endpoint.")
        self.payment_webhook_provider = webhook_provider

        if environment in {"production", "prod"} and webhook_provider == "simulation":
            raise ValueError("The simulation payment webhook provider cannot be used in production.")

        if self.payment_webhook_secret is not None:
            webhook_secret_value = self.payment_webhook_secret.get_secret_value()
            if len(webhook_secret_value) < 32:
                raise ValueError(
                    "Payment webhook secret must contain at least 32 characters."
                )

        payout_provider = self.payout_provider.strip().lower()
        if payout_provider not in {"disabled", "hepaid"}:
            raise ValueError("PAYOUT_PROVIDER must be 'disabled' or 'hepaid'.")
        self.payout_provider = payout_provider
        self.paystack_base_url = self.paystack_base_url.rstrip("/")
        self.hepaid_base_url = self.hepaid_base_url.rstrip("/")
        if not self.hepaid_base_url.startswith("https://"):
            raise ValueError("HEPAID_BASE_URL must use HTTPS.")

        hepaid_secret_value = (
            self.hepaid_secret_key.get_secret_value().strip()
            if self.hepaid_secret_key is not None
            else ""
        )
        test_api_url = "https://hepaid-be-dev-14573850302.europe-west1.run.app/v1"
        live_api_url = "https://api.hepaid.com/v1"
        if hepaid_secret_value:
            if hepaid_secret_value.startswith("hp_live_sk_"):
                if (
                    environment not in {"production", "prod"}
                    or not self.hepaid_live_api_available
                    or self.hepaid_base_url != live_api_url
                ):
                    raise ValueError(
                        "Live HePaid credentials require production mode, "
                        "HEPAID_LIVE_API_AVAILABLE=true and the production API URL."
                    )
            elif hepaid_secret_value.startswith("hp_test_sk_"):
                if self.hepaid_base_url != test_api_url:
                    raise ValueError(
                        "HePaid test credentials can only use the documented test API URL."
                    )
            else:
                raise ValueError("HEPAID_SECRET_KEY must be a documented HePaid secret key.")
        if self.hepaid_live_api_available and self.hepaid_base_url != live_api_url:
            raise ValueError(
                "HEPAID_LIVE_API_AVAILABLE=true requires the production API URL."
            )
        if environment in {"production", "prod"} and (
            provider == "hepaid" or payout_provider == "hepaid"
        ):
            if not self.hepaid_live_api_available or self.hepaid_base_url != "https://api.hepaid.com/v1":
                raise ValueError("HePaid production API is not confirmed available; live integration is blocked.")
        self.ninja_base_url = self.ninja_base_url.rstrip("/")
        if not self.ninja_base_url.startswith("https://"):
            raise ValueError("NINJA_BASE_URL must use HTTPS.")

        if self.payout_live_enabled:
            if payout_provider != "hepaid":
                raise ValueError("Live payouts require PAYOUT_PROVIDER=hepaid.")
            if payout_provider == "hepaid":
                if not self.hepaid_balance_held_settlement_confirmed:
                    raise ValueError("HePaid payouts require confirmed balance-held settlement; direct-split settlement is unsupported.")
                if self.hepaid_secret_key is None or self.hepaid_webhook_secret is None:
                    raise ValueError("HEPAID_SECRET_KEY and HEPAID_WEBHOOK_SECRET are required for live payouts.")
                if not self.hepaid_live_api_available:
                    raise ValueError("HePaid production API availability has not been confirmed.")
            if not self.payout_funding_confirmed:
                raise ValueError("Live payouts are blocked until the provider funding and settlement path has been explicitly confirmed.")

        if self.smtp_port < 1 or self.smtp_port > 65535:
            raise ValueError("SMTP_PORT must be between 1 and 65535.")
        if self.smtp_timeout_seconds < 1 or self.smtp_timeout_seconds > 60:
            raise ValueError("SMTP_TIMEOUT_SECONDS must be between 1 and 60.")
        smtp_username_configured = bool((self.smtp_username or "").strip())
        smtp_password_configured = bool(
            self.smtp_password and self.smtp_password.get_secret_value()
        )
        if smtp_username_configured != smtp_password_configured:
            raise ValueError("SMTP_USERNAME and SMTP_PASSWORD must be configured together.")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()