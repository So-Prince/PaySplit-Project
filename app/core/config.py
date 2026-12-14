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
    trusted_proxy_cidrs: str = ""
    admin_allowed_cidrs: str = ""
    beneficiary_encryption_key: SecretStr | None = None
    salary_account_encryption_key: SecretStr | None = None

    salary_account_provider: str = "simulation"
    salary_account_simulation_outcome: str = "pending"
    salary_account_currency_code: str = "NGN"
    payment_webhook_provider: str = "disabled"
    payment_webhook_secret: SecretStr | None = None
    staging_salary_credit_simulation_enabled: bool = False
    payout_provider: str = "disabled"
    payout_sandbox_dispatch_enabled: bool = False
    payout_live_enabled: bool = False
    payout_funding_confirmed: bool = False

    monnify_env: str = "sandbox"
    monnify_base_url: str = "https://sandbox.monnify.com"
    monnify_api_key: SecretStr | None = None
    monnify_secret_key: SecretStr | None = None
    monnify_contract_code: str | None = None
    monnify_disbursement_account_number: str | None = None


    # Dojah EasyOnboard KYC; sandbox and production credentials are separate.
    dojah_env: str = "sandbox"
    dojah_base_url: str = "https://sandbox.dojah.io"
    dojah_app_id: str | None = None
    dojah_public_key: str | None = None
    dojah_secret_key: SecretStr | None = None
    dojah_webhook_secret: SecretStr | None = None
    dojah_bvn_widget_id: str | None = None
    dojah_nin_widget_id: str | None = None
    kyc_liveness_required: bool = True

    log_level: str = "INFO"
    access_token_expire_minutes: int = 15
    refresh_token_expire_days: int = 7
    email_verification_expire_minutes: int = 30
    password_reset_expire_minutes: int = 15
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_from_email: str | None = None
    smtp_use_starttls: bool = True
    smtp_timeout_seconds: int = 10
    frontend_base_url: str = "http://localhost:3000"

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", case_sensitive=False, extra="ignore"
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
        if environment in {"production", "prod"} and provider == "simulation":
            raise ValueError("The simulation salary-account provider cannot be used in production.")
        if provider == "simulation" and self.salary_account_simulation_outcome.lower() not in {"pending", "failed"}:
            raise ValueError("Simulation outcome must be 'pending' or 'failed'.")
        currency = self.salary_account_currency_code.strip().upper()
        if len(currency) != 3 or not currency.isalpha():
            raise ValueError("Salary-account currency code must contain exactly three letters.")
        self.salary_account_currency_code = currency

        if not provider:
            raise ValueError("Salary-account provider cannot be empty.")
        self.salary_account_provider = provider

        webhook_provider = self.payment_webhook_provider.strip().lower()
        if webhook_provider not in {"disabled", "monnify"}:
            raise ValueError("PAYMENT_WEBHOOK_PROVIDER must be disabled or monnify.")
        self.payment_webhook_provider = webhook_provider
        if self.payment_webhook_secret is not None and len(self.payment_webhook_secret.get_secret_value()) < 32:
            raise ValueError("Payment webhook secret must contain at least 32 characters.")

        payout_provider = self.payout_provider.strip().lower()
        if payout_provider not in {"disabled", "monnify"}:
            raise ValueError("PAYOUT_PROVIDER must be disabled or monnify.")
        self.payout_provider = payout_provider
        self.monnify_env = self.monnify_env.strip().lower()
        self.monnify_base_url = self.monnify_base_url.rstrip("/")
        if self.monnify_env != "sandbox" or self.monnify_base_url != "https://sandbox.monnify.com":
            raise ValueError("This integration is restricted to Monnify Sandbox.")
        monnify_credentials = (
            self.monnify_api_key.get_secret_value().strip() if self.monnify_api_key else "",
            self.monnify_secret_key.get_secret_value().strip() if self.monnify_secret_key else "",
            (self.monnify_contract_code or "").strip(),
        )
        if any(monnify_credentials) and not all(monnify_credentials):
            raise ValueError("MONNIFY_API_KEY, MONNIFY_SECRET_KEY and MONNIFY_CONTRACT_CODE must be configured together.")
        if provider == "monnify" and not all(monnify_credentials):
            raise ValueError("Monnify Sandbox credentials and contract code are required.")
        if payout_provider == "monnify" and not all(monnify_credentials):
            raise ValueError("Monnify Sandbox credentials and contract code are required for bank verification.")
        if self.monnify_disbursement_account_number and (
            len(self.monnify_disbursement_account_number) != 10
            or not self.monnify_disbursement_account_number.isdigit()
        ):
            raise ValueError("MONNIFY_DISBURSEMENT_ACCOUNT_NUMBER must contain 10 digits.")
        if self.payout_sandbox_dispatch_enabled and (
            payout_provider != "monnify"
            or not self.monnify_disbursement_account_number
            or self.monnify_env != "sandbox"
            or self.monnify_base_url != "https://sandbox.monnify.com"
            or environment in {"production", "prod", "demo"}
        ):
            raise ValueError("Sandbox payout dispatch requires Monnify Sandbox, a merchant wallet account, and a non-production environment.")
        if environment in {"production", "prod"} and (
            provider == "monnify"
            or payout_provider == "monnify"
            or any(monnify_credentials)
            or self.payout_sandbox_dispatch_enabled
        ):
            raise ValueError("Monnify Sandbox cannot be enabled or configured in production.")
        if self.payout_live_enabled or self.payout_funding_confirmed:
            raise ValueError("Live payouts and payout funding must remain disabled during the Sandbox phase.")
        if self.staging_salary_credit_simulation_enabled and (
            environment != "staging"
            or self.payout_sandbox_dispatch_enabled
            or self.payout_live_enabled
            or self.payout_funding_confirmed
        ):
            raise ValueError(
                "Staging salary-credit simulation requires APP_ENV=staging "
                "and all external payout dispatch/live-money gates disabled."
            )
        self.dojah_env = self.dojah_env.strip().lower()
        self.dojah_base_url = self.dojah_base_url.rstrip("/")
        hosts = {"sandbox": "https://sandbox.dojah.io", "production": "https://api.dojah.io"}
        if self.dojah_env not in hosts or self.dojah_base_url != hosts[self.dojah_env]:
            raise ValueError("DOJAH_ENV and DOJAH_BASE_URL must select the matching Dojah host.")
        if environment in {"production", "prod"} and self.dojah_env != "production":
            raise ValueError("Production application mode requires Dojah production KYC.")
        if self.dojah_env == "production" and environment not in {"production", "prod"}:
            raise ValueError("Dojah production credentials may only be used in production application mode.")
        dojah_secret = self.dojah_secret_key.get_secret_value().strip() if self.dojah_secret_key else ""
        dojah_webhook = self.dojah_webhook_secret.get_secret_value().strip() if self.dojah_webhook_secret else ""
        if dojah_secret and not (self.dojah_app_id and dojah_webhook):
            raise ValueError("Dojah App ID and webhook signing secret are required with the API secret.")
        if environment in {"production", "prod"} and not all((dojah_secret, dojah_webhook, self.dojah_app_id, self.dojah_bvn_widget_id, self.dojah_nin_widget_id)):
            raise ValueError("Production KYC requires Dojah live credentials and published BVN/NIN widgets.")

        if not 1 <= self.smtp_port <= 65535:
            raise ValueError("SMTP_PORT must be between 1 and 65535.")
        if not 1 <= self.smtp_timeout_seconds <= 60:
            raise ValueError("SMTP_TIMEOUT_SECONDS must be between 1 and 60.")
        smtp_username_configured = bool((self.smtp_username or "").strip())
        smtp_password_configured = bool(self.smtp_password and self.smtp_password.get_secret_value())
        if smtp_username_configured != smtp_password_configured:
            raise ValueError("SMTP_USERNAME and SMTP_PASSWORD must be configured together.")

        if environment == "demo":
            if self.debug:
                raise ValueError("DEBUG must be false in the demo environment.")
            if provider not in {"disabled", "simulation"}:
                raise ValueError("The demo environment only permits a disabled or simulated salary-account provider.")
            if payout_provider != "disabled":
                raise ValueError("The demo environment requires PAYOUT_PROVIDER=disabled.")
            if self.payout_sandbox_dispatch_enabled:
                raise ValueError("The demo environment must keep Sandbox payout dispatch disabled.")
            if any((self.payout_live_enabled, self.payout_funding_confirmed)):
                raise ValueError("Live financial safety gates must remain false in the demo environment.")
            configured_secrets = (
                self.dojah_secret_key,
                self.dojah_webhook_secret,
                self.payment_webhook_secret,
                self.smtp_password,
            )
            has_provider_secret = any(
                value is not None and bool(value.get_secret_value().strip())
                for value in configured_secrets
            )
            has_external_flow_or_delivery_config = any(
                bool(value and value.strip())
                for value in (
                    self.dojah_bvn_widget_id,
                    self.dojah_nin_widget_id,
                    self.smtp_host,
                    self.smtp_username,
                    self.smtp_from_email,
                )
            )
            if has_provider_secret or has_external_flow_or_delivery_config:
                raise ValueError("Provider credentials, identity-verification flows and SMTP credentials must not be configured in the demo environment.")

        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
