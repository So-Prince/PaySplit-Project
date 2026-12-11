import re
from decimal import Decimal

from sqlalchemy import select

from tests.test_wallets import create_verified_user
from tests.conftest import TestingSessionLocal

from app.models.user import User
from app.models.destinations import Wallet, Beneficiary
from app.models.split_rule import SplitRule, SplitRuleStatus
from app.models.verification import (
    IdentityType,
    LivenessStatus,
    VerificationRecord,
    VerificationStatus,
)


def create_wallet(client, headers, name="Emergency Fund"):
    response = client.post(
        "/api/v1/wallets",
        headers=headers,
        json={
            "name": name,
            "category": "emergency",
        },
    )

    assert response.status_code == 201
    return response.json()


def create_beneficiary(client, headers):
    response = client.post(
        "/api/v1/beneficiaries",
        headers=headers,
        json={
            "name": "Family Recipient",
            "category": "family",
            "bank_name": "Example Bank",
            "account_number": "0123456789",
            "account_name": "Example Recipient",
            "narration": "Monthly support",
        },
    )

    assert response.status_code == 201
    return response.json()


def rule_payload(
    destination_type="wallet",
    destination_id=1,
    allocation_type="fixed",
    allocation_value="50000.00",
    priority=1,
    name="Monthly Savings",
):
    return {
        "name": name,
        "destination_type": destination_type,
        "destination_id": destination_id,
        "allocation_type": allocation_type,
        "allocation_value": allocation_value,
        "priority": priority,
    }


def create_rule(
    client,
    headers,
    destination_type,
    destination_id,
    **overrides,
):
    payload = rule_payload(
        destination_type=destination_type,
        destination_id=destination_id,
        **overrides,
    )

    response = client.post(
        "/api/v1/split-rules",
        headers=headers,
        json=payload,
    )

    return response


def approve_user_kyc(email):
    db = TestingSessionLocal()

    try:
        user = db.scalar(
            select(User).where(User.email == email)
        )

        assert user is not None

        verification = VerificationRecord(
            user_id=user.id,
            country_code="NG",
            identity_type=IdentityType.BVN,
            provider_name="dojah",
            status=VerificationStatus.APPROVED,
            liveness_required=False,
            liveness_status=LivenessStatus.NOT_REQUIRED,
        )

        db.add(verification)
        db.commit()

    finally:
        db.close()


def test_split_rule_endpoints_require_authentication(client):
    response = client.get("/api/v1/split-rules")
    assert response.status_code == 401


def test_user_can_create_fixed_wallet_split_rule(client, caplog):
    headers = create_verified_user(
        client,
        caplog,
        "split-fixed@example.com",
    )

    wallet = create_wallet(client, headers)

    response = create_rule(
        client,
        headers,
        "wallet",
        wallet["id"],
        allocation_type="fixed",
        allocation_value="50000.00",
    )

    assert response.status_code == 201

    data = response.json()

    assert data["name"] == "Monthly Savings"
    assert data["destination"]["type"] == "wallet"
    assert data["destination"]["id"] == wallet["id"]
    assert data["allocation_type"] == "fixed"
    assert Decimal(data["allocation_value"]) == Decimal("50000.00")
    assert data["priority"] == 1
    assert data["status"] == "draft"


def test_user_can_create_percentage_beneficiary_split_rule(
    client,
    caplog,
):
    headers = create_verified_user(
        client,
        caplog,
        "split-percentage@example.com",
    )

    beneficiary = create_beneficiary(client, headers)

    response = create_rule(
        client,
        headers,
        "beneficiary",
        beneficiary["id"],
        allocation_type="percentage",
        allocation_value="15.50",
    )

    assert response.status_code == 201

    data = response.json()

    assert data["destination"]["type"] == "beneficiary"
    assert data["destination"]["id"] == beneficiary["id"]
    assert data["allocation_type"] == "percentage"
    assert Decimal(data["allocation_value"]) == Decimal("15.50")
    assert data["status"] == "draft"


def test_percentage_allocation_cannot_exceed_100(client, caplog):
    headers = create_verified_user(
        client,
        caplog,
        "split-over-100@example.com",
    )

    wallet = create_wallet(client, headers)

    response = create_rule(
        client,
        headers,
        "wallet",
        wallet["id"],
        allocation_type="percentage",
        allocation_value="100.01",
    )

    assert response.status_code == 422


def test_percentage_allocation_can_equal_100(client, caplog):
    headers = create_verified_user(
        client,
        caplog,
        "split-exact-100@example.com",
    )

    wallet = create_wallet(client, headers)

    response = create_rule(
        client,
        headers,
        "wallet",
        wallet["id"],
        allocation_type="percentage",
        allocation_value="100",
    )

    assert response.status_code == 201


def test_fixed_allocation_cannot_have_more_than_two_decimal_places(
    client,
    caplog,
):
    headers = create_verified_user(
        client,
        caplog,
        "split-fixed-precision@example.com",
    )

    wallet = create_wallet(client, headers)

    response = create_rule(
        client,
        headers,
        "wallet",
        wallet["id"],
        allocation_type="fixed",
        allocation_value="100.123",
    )

    assert response.status_code == 422


def test_split_rule_rejects_zero_allocation(client, caplog):
    headers = create_verified_user(
        client,
        caplog,
        "split-zero@example.com",
    )

    wallet = create_wallet(client, headers)

    response = create_rule(
        client,
        headers,
        "wallet",
        wallet["id"],
        allocation_value="0",
    )

    assert response.status_code == 422


def test_split_rule_rejects_invalid_priority(client, caplog):
    headers = create_verified_user(
        client,
        caplog,
        "split-priority-invalid@example.com",
    )

    wallet = create_wallet(client, headers)

    response = create_rule(
        client,
        headers,
        "wallet",
        wallet["id"],
        priority=11,
    )

    assert response.status_code == 422


def test_user_cannot_create_rule_for_another_users_wallet(
    client,
    caplog,
):
    owner_headers = create_verified_user(
        client,
        caplog,
        "split-wallet-owner@example.com",
    )

    other_headers = create_verified_user(
        client,
        caplog,
        "split-wallet-other@example.com",
    )

    wallet = create_wallet(client, owner_headers)

    response = create_rule(
        client,
        other_headers,
        "wallet",
        wallet["id"],
    )

    assert response.status_code == 404


def test_user_cannot_create_rule_for_another_users_beneficiary(
    client,
    caplog,
):
    owner_headers = create_verified_user(
        client,
        caplog,
        "split-beneficiary-owner@example.com",
    )

    other_headers = create_verified_user(
        client,
        caplog,
        "split-beneficiary-other@example.com",
    )

    beneficiary = create_beneficiary(client, owner_headers)

    response = create_rule(
        client,
        other_headers,
        "beneficiary",
        beneficiary["id"],
    )

    assert response.status_code == 404


def test_destination_cannot_have_duplicate_split_rules(
    client,
    caplog,
):
    headers = create_verified_user(
        client,
        caplog,
        "split-duplicate@example.com",
    )

    wallet = create_wallet(client, headers)

    first = create_rule(
        client,
        headers,
        "wallet",
        wallet["id"],
    )

    assert first.status_code == 201

    second = create_rule(
        client,
        headers,
        "wallet",
        wallet["id"],
        name="Another Savings Rule",
    )

    assert second.status_code == 409


def test_user_can_retrieve_own_split_rule(client, caplog):
    headers = create_verified_user(
        client,
        caplog,
        "split-retrieve@example.com",
    )

    wallet = create_wallet(client, headers)

    created = create_rule(
        client,
        headers,
        "wallet",
        wallet["id"],
    )

    rule_id = created.json()["id"]

    response = client.get(
        f"/api/v1/split-rules/{rule_id}",
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["id"] == rule_id


def test_user_cannot_retrieve_another_users_split_rule(
    client,
    caplog,
):
    owner_headers = create_verified_user(
        client,
        caplog,
        "split-rule-owner@example.com",
    )

    other_headers = create_verified_user(
        client,
        caplog,
        "split-rule-other@example.com",
    )

    wallet = create_wallet(client, owner_headers)

    created = create_rule(
        client,
        owner_headers,
        "wallet",
        wallet["id"],
    )

    rule_id = created.json()["id"]

    response = client.get(
        f"/api/v1/split-rules/{rule_id}",
        headers=other_headers,
    )

    assert response.status_code == 404


def test_user_can_list_and_filter_split_rules(client, caplog):
    headers = create_verified_user(
        client,
        caplog,
        "split-list@example.com",
    )

    wallet_one = create_wallet(
        client,
        headers,
        "Savings Wallet",
    )

    wallet_two = create_wallet(
        client,
        headers,
        "Emergency Wallet",
    )

    create_rule(
        client,
        headers,
        "wallet",
        wallet_one["id"],
        priority=2,
        name="Savings Rule",
    )

    create_rule(
        client,
        headers,
        "wallet",
        wallet_two["id"],
        priority=1,
        name="Emergency Rule",
    )

    listing = client.get(
        "/api/v1/split-rules",
        headers=headers,
    )

    assert listing.status_code == 200
    assert len(listing.json()) == 2

    # Lower numerical priority is returned first.
    assert listing.json()[0]["name"] == "Emergency Rule"
    assert listing.json()[1]["name"] == "Savings Rule"

    drafts = client.get(
        "/api/v1/split-rules?status=draft",
        headers=headers,
    )

    assert drafts.status_code == 200
    assert len(drafts.json()) == 2

    active = client.get(
        "/api/v1/split-rules?status=active",
        headers=headers,
    )

    assert active.status_code == 200
    assert active.json() == []


def test_user_can_update_draft_split_rule(client, caplog):
    headers = create_verified_user(
        client,
        caplog,
        "split-update@example.com",
    )

    wallet = create_wallet(client, headers)

    created = create_rule(
        client,
        headers,
        "wallet",
        wallet["id"],
    )

    rule_id = created.json()["id"]

    response = client.patch(
        f"/api/v1/split-rules/{rule_id}",
        headers=headers,
        json={
            "name": "Updated Savings",
            "allocation_value": "75000.00",
            "priority": 3,
        },
    )

    assert response.status_code == 200

    data = response.json()

    assert data["name"] == "Updated Savings"
    assert Decimal(data["allocation_value"]) == Decimal("75000.00")
    assert data["priority"] == 3


def test_active_split_rule_cannot_be_edited(client, caplog):
    email = "split-active-edit@example.com"

    headers = create_verified_user(
        client,
        caplog,
        email,
    )

    wallet = create_wallet(client, headers)

    created = create_rule(
        client,
        headers,
        "wallet",
        wallet["id"],
    )

    rule_id = created.json()["id"]

    approve_user_kyc(email)

    activation = client.post(
        f"/api/v1/split-rules/{rule_id}/activate",
        headers=headers,
    )

    assert activation.status_code == 200

    update = client.patch(
        f"/api/v1/split-rules/{rule_id}",
        headers=headers,
        json={"name": "Changed Name"},
    )

    assert update.status_code == 409


def test_empty_split_rule_update_is_rejected(client, caplog):
    headers = create_verified_user(
        client,
        caplog,
        "split-empty-update@example.com",
    )

    wallet = create_wallet(client, headers)

    created = create_rule(
        client,
        headers,
        "wallet",
        wallet["id"],
    )

    rule_id = created.json()["id"]

    response = client.patch(
        f"/api/v1/split-rules/{rule_id}",
        headers=headers,
        json={},
    )

    assert response.status_code == 400


def test_activation_requires_approved_kyc(client, caplog):
    headers = create_verified_user(
        client,
        caplog,
        "split-kyc-required@example.com",
    )

    wallet = create_wallet(client, headers)

    created = create_rule(
        client,
        headers,
        "wallet",
        wallet["id"],
    )

    rule_id = created.json()["id"]

    response = client.post(
        f"/api/v1/split-rules/{rule_id}/activate",
        headers=headers,
    )

    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "kyc_required"


def test_user_can_activate_pause_and_resume_rule(client, caplog):
    email = "split-status-flow@example.com"

    headers = create_verified_user(
        client,
        caplog,
        email,
    )

    wallet = create_wallet(client, headers)

    created = create_rule(
        client,
        headers,
        "wallet",
        wallet["id"],
    )

    rule_id = created.json()["id"]

    approve_user_kyc(email)

    activation = client.post(
        f"/api/v1/split-rules/{rule_id}/activate",
        headers=headers,
    )

    assert activation.status_code == 200
    assert activation.json()["rule"]["status"] == "active"
    assert "no funds have been moved" in activation.json()["message"]

    pause = client.post(
        f"/api/v1/split-rules/{rule_id}/pause",
        headers=headers,
    )

    assert pause.status_code == 200
    assert pause.json()["rule"]["status"] == "paused"

    resume = client.post(
        f"/api/v1/split-rules/{rule_id}/resume",
        headers=headers,
    )

    assert resume.status_code == 200
    assert resume.json()["rule"]["status"] == "active"


def test_draft_rule_cannot_be_paused(client, caplog):
    headers = create_verified_user(
        client,
        caplog,
        "split-draft-pause@example.com",
    )

    wallet = create_wallet(client, headers)

    created = create_rule(
        client,
        headers,
        "wallet",
        wallet["id"],
    )

    rule_id = created.json()["id"]

    response = client.post(
        f"/api/v1/split-rules/{rule_id}/pause",
        headers=headers,
    )

    assert response.status_code == 409


def test_active_rule_cannot_be_archived(client, caplog):
    email = "split-active-archive@example.com"

    headers = create_verified_user(
        client,
        caplog,
        email,
    )

    wallet = create_wallet(client, headers)

    created = create_rule(
        client,
        headers,
        "wallet",
        wallet["id"],
    )

    rule_id = created.json()["id"]

    approve_user_kyc(email)

    activation = client.post(
        f"/api/v1/split-rules/{rule_id}/activate",
        headers=headers,
    )

    assert activation.status_code == 200

    response = client.delete(
        f"/api/v1/split-rules/{rule_id}",
        headers=headers,
    )

    assert response.status_code == 409


def test_paused_rule_can_be_archived_and_is_preserved(
    client,
    caplog,
):
    email = "split-archive@example.com"

    headers = create_verified_user(
        client,
        caplog,
        email,
    )

    wallet = create_wallet(client, headers)

    created = create_rule(
        client,
        headers,
        "wallet",
        wallet["id"],
    )

    rule_id = created.json()["id"]

    approve_user_kyc(email)

    client.post(
        f"/api/v1/split-rules/{rule_id}/activate",
        headers=headers,
    )

    client.post(
        f"/api/v1/split-rules/{rule_id}/pause",
        headers=headers,
    )

    response = client.delete(
        f"/api/v1/split-rules/{rule_id}",
        headers=headers,
    )

    assert response.status_code == 200

    detail = client.get(
        f"/api/v1/split-rules/{rule_id}",
        headers=headers,
    )

    assert detail.status_code == 404

    db = TestingSessionLocal()

    try:
        archived = db.get(SplitRule, rule_id)

        assert archived is not None
        assert archived.archived_at is not None
        assert archived.status == SplitRuleStatus.PAUSED

    finally:
        db.close()


def test_wallet_with_split_rule_cannot_be_archived(
    client,
    caplog,
):
    headers = create_verified_user(
        client,
        caplog,
        "split-wallet-archive-guard@example.com",
    )

    wallet = create_wallet(client, headers)

    created = create_rule(
        client,
        headers,
        "wallet",
        wallet["id"],
    )

    assert created.status_code == 201

    response = client.delete(
        f"/api/v1/wallets/{wallet['id']}",
        headers=headers,
    )

    assert response.status_code == 409


def test_beneficiary_with_split_rule_cannot_be_archived(
    client,
    caplog,
):
    headers = create_verified_user(
        client,
        caplog,
        "split-beneficiary-archive-guard@example.com",
    )

    beneficiary = create_beneficiary(client, headers)

    created = create_rule(
        client,
        headers,
        "beneficiary",
        beneficiary["id"],
    )

    assert created.status_code == 201

    response = client.delete(
        f"/api/v1/beneficiaries/{beneficiary['id']}",
        headers=headers,
    )

    assert response.status_code == 409

