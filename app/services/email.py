"""Legacy email facade retained without exposing one-time tokens in logs."""


class DevelopmentEmailService:
    def send_verification_email(self, email: str, token: str) -> None:
        raise RuntimeError("Direct email delivery is disabled; use the transactional outbox.")

    def send_password_reset_email(self, email: str, token: str) -> None:
        raise RuntimeError("Direct email delivery is disabled; use the transactional outbox.")


def get_email_service() -> DevelopmentEmailService:
    return DevelopmentEmailService()
