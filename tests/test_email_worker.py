from types import SimpleNamespace

import pytest

from app.workers import emails


def test_email_worker_fails_closed_without_smtp():
    with pytest.raises(RuntimeError):
        emails.validate_email_worker_configuration(
            SimpleNamespace(smtp_host=None, smtp_from_email=None, smtp_username=None, smtp_password=None)
        )


def test_email_worker_requires_username_password_pair():
    with pytest.raises(RuntimeError):
        emails.validate_email_worker_configuration(
            SimpleNamespace(smtp_host="smtp.example.test", smtp_from_email="noreply@example.test",
                             smtp_username="user", smtp_password=None)
        )


def test_build_verification_email_uses_encrypted_token(monkeypatch):
    monkeypatch.setattr(emails, "decrypt_auth_email_token", lambda value: "one-time-token")
    event = SimpleNamespace(
        id=12,
        payload={"recipient":"person@example.test","purpose":"email_verification","encrypted_token":"ciphertext"},
    )
    config = SimpleNamespace(
        frontend_base_url="https://app.example.test/",
        smtp_from_email="noreply@example.test",
    )
    message = emails._build_message(event, config)
    assert message["To"] == "person@example.test"
    assert "one-time-token" in message.get_content()
    assert message["Subject"] == "Verify your PaySplit email address"


def test_build_email_rejects_invalid_payload():
    event = SimpleNamespace(id=1, payload={"recipient":"x@example.test","purpose":"unknown"})
    with pytest.raises(ValueError):
        emails._build_message(event, SimpleNamespace(frontend_base_url="http://localhost:3000",
                                                       smtp_from_email="noreply@example.test"))


def test_smtp_error_diagnostics_redact_addresses_and_tokens():
    smtp_error = SimpleNamespace(
        smtp_code=550,
        smtp_error=(
            b"delivery rejected for person@example.test "
            b"token=super-secret-token"
        ),
    )

    code, response = emails._smtp_error_details(smtp_error)

    assert code == 550
    assert "person@example.test" not in response
    assert "super-secret-token" not in response
    assert "[redacted-email]" in response
    assert "token=[redacted]" in response


def test_smtp_error_diagnostics_bound_provider_response_length():
    smtp_error = SimpleNamespace(
        smtp_code=451,
        smtp_error="x" * 1000,
    )

    code, response = emails._smtp_error_details(smtp_error)

    assert code == 451
    assert len(response) == 300


def test_email_worker_requires_authenticated_smtp():
    with pytest.raises(RuntimeError, match="Authenticated email delivery"):
        emails.validate_email_worker_configuration(
            SimpleNamespace(
                smtp_host="smtp.example.test",
                smtp_from_email="noreply@example.test",
                smtp_username=None,
                smtp_password=None,
                app_env="staging",
                smtp_use_starttls=True,
            )
        )
