import pytest

from fastapi.testclient import TestClient

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.core.database import get_db
from app.models import Base
from app.core.encryption import decrypt_auth_email_token
from app.models.payout import OutboxEvent
from app.services.email_outbox import AUTH_EMAIL_EVENT


TEST_DATABASE_URL = "sqlite://"

test_engine = create_engine(
    TEST_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)

TestingSessionLocal = sessionmaker(
    bind=test_engine,
    autoflush=False,
    autocommit=False,
    expire_on_commit=False,
)

@pytest.fixture(autouse=True)
def test_database_schema():
    Base.metadata.create_all(bind=test_engine)

    yield

    Base.metadata.drop_all(bind=test_engine)

@pytest.fixture
def client():
    def override_get_db():
        db = TestingSessionLocal()

        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db

    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()


def get_auth_email_token(email: str, purpose: str) -> str:
    """Read a test auth token from its encrypted transactional outbox event."""
    db = TestingSessionLocal()
    try:
        events = (
            db.query(OutboxEvent)
            .filter(OutboxEvent.event_type == AUTH_EMAIL_EVENT)
            .order_by(OutboxEvent.id.desc())
            .all()
        )
        for event in events:
            payload = event.payload or {}
            if payload.get("recipient") == email and payload.get("purpose") == purpose:
                return decrypt_auth_email_token(payload["encrypted_token"])
        raise AssertionError(
            f"No queued {purpose} email was found for {email}."
        )
    finally:
        db.close()
