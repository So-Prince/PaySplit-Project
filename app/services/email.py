import logging

from app.core.config import settings


logger = logging.getLogger(__name__)


class DevelopmentEmailService:
    """
    Development-only email service.

    It logs links instead of sending real emails.
    Never use this implementation in production.
    """

    def send_verification_email(
        self,
        email: str,
        token: str,
    ) -> None:
        if settings.app_env.lower() != "development":
            raise RuntimeError(
                "Development email service cannot run outside development."
            )

        logger.warning(
            "DEVELOPMENT EMAIL VERIFICATION: recipient=%s token=%s",
            email,
            token,
        )

    def send_password_reset_email(
        self,
        email: str,
        token: str,
    ) -> None:
        if settings.app_env.lower() != "development":
            raise RuntimeError(
                "Development email service cannot run outside development."
            )

        logger.warning(
            "DEVELOPMENT PASSWORD RESET: recipient=%s token=%s",
            email,
            token,
        )


def get_email_service() -> DevelopmentEmailService:
    return DevelopmentEmailService()