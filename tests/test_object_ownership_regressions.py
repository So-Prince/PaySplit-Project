from sqlalchemy import select

from app.models.destinations import Beneficiary
from app.models.split_rule import SplitRule, SplitRuleStatus
from tests.conftest import TestingSessionLocal
from tests.test_wallets import create_verified_user


def _create_owner_beneficiary(client, headers):
    response = client.post(
        "/api/v1/beneficiaries",
        headers=headers,
        json={
            "name": "Private Recipient",
            "category": "family",
            "bank_name": "Example Bank",
            "account_number": "0123456789",
            "account_name": "Example Recipient",
            "narration": "Private",
        },
    )
    assert response.status_code == 201
    return response.json()


def _create_owner_rule(client, headers):
    wallet = client.post(
        "/api/v1/wallets",
        headers=headers,
        json={"name": "Private Wallet", "category": "emergency"},
    )
    assert wallet.status_code == 201
    rule = client.post(
        "/api/v1/split-rules",
        headers=headers,
        json={
            "name": "Private Rule",
            "destination_type": "wallet",
            "destination_id": wallet.json()["id"],
            "allocation_type": "fixed",
            "allocation_value": "1000.00",
            "priority": 1,
        },
    )
    assert rule.status_code == 201
    return rule.json()


def test_other_user_cannot_update_or_archive_beneficiary(client, caplog):
    owner = create_verified_user(client, caplog, "owner-beneficiary-acl@example.com")
    other = create_verified_user(client, caplog, "other-beneficiary-acl@example.com")
    beneficiary = _create_owner_beneficiary(client, owner)

    update = client.patch(
        f"/api/v1/beneficiaries/{beneficiary['id']}",
        headers=other,
        json={"name": "Attacker Modified"},
    )
    archive = client.delete(
        f"/api/v1/beneficiaries/{beneficiary['id']}",
        headers=other,
    )

    assert update.status_code == 404
    assert archive.status_code == 404
    db = TestingSessionLocal()
    try:
        stored = db.get(Beneficiary, beneficiary["id"])
        assert stored is not None
        assert stored.name == "Private Recipient"
        assert stored.archived_at is None
    finally:
        db.close()


def test_other_user_cannot_update_pause_or_archive_split_rule(client, caplog):
    owner = create_verified_user(client, caplog, "owner-rule-acl@example.com")
    other = create_verified_user(client, caplog, "other-rule-acl@example.com")
    rule = _create_owner_rule(client, owner)
    rule_url = f"/api/v1/split-rules/{rule['id']}"

    update = client.patch(
        rule_url,
        headers=other,
        json={"name": "Attacker Modified"},
    )
    pause = client.post(f"{rule_url}/pause", headers=other)
    archive = client.delete(rule_url, headers=other)

    assert update.status_code == 404
    assert pause.status_code == 404
    assert archive.status_code == 404
    db = TestingSessionLocal()
    try:
        stored = db.get(SplitRule, rule["id"])
        assert stored is not None
        assert stored.name == "Private Rule"
        assert stored.status == SplitRuleStatus.DRAFT
        assert stored.archived_at is None
    finally:
        db.close()
