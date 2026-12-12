from datetime import datetime, timezone

from pydantic import SecretStr

from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.models.user import User
from app.models.verification import LivenessStatus, VerificationRecord, VerificationStatus
from app.providers.dojah_identity import DojahIdentityProvider
from tests.conftest import TestingSessionLocal


def test_bvn_lookup_matches_profile_but_does_not_bypass_liveness(client, monkeypatch):
    db = TestingSessionLocal()
    try:
        user = User(
            first_name='Ada', last_name='Okafor', email='bvn-lookup@example.test',
            password_hash=hash_password('StrongPassword123!'), country_code='NG',
            phone_number='+2348031234567', profile_completed_at=datetime.now(timezone.utc),
            is_email_verified=True, is_active=True,
        )
        db.add(user)
        db.commit()
        user_id = user.id
        token = create_access_token(user_id)
    finally:
        db.close()

    monkeypatch.setattr(settings, 'dojah_env', 'sandbox')
    monkeypatch.setattr(settings, 'dojah_app_id', 'sandbox-app')
    monkeypatch.setattr(settings, 'dojah_secret_key', SecretStr('sandbox-secret'))
    monkeypatch.setattr(
        DojahIdentityProvider, 'verify_bvn',
        lambda self, *, bvn: {'first_name': 'ADA', 'last_name': 'OKAFOR', 'provider_reference': 'sandbox-ref', 'sandbox': True},
    )
    response = client.post(
        '/api/v1/verification/bvn/lookup',
        json={'bvn': '22222222222'},
        headers={'Authorization': f'Bearer {token}'},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body['identity_match'] is True
    assert body['matched_fields'] == ['first_name', 'last_name']
    assert body['verification']['status'] == 'pending_review'
    assert body['liveness_required'] is True
    assert body['verification']['liveness_status'] == 'not_started'

    db = TestingSessionLocal()
    try:
        record = db.query(VerificationRecord).filter_by(user_id=user_id, provider_name='dojah').one()
        assert record.status == VerificationStatus.PENDING_REVIEW
        assert record.liveness_status == LivenessStatus.NOT_STARTED
        assert record.provider_reference is None
    finally:
        db.close()
