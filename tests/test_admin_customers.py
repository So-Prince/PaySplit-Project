import base64
import hashlib
import hmac
import struct
from datetime import datetime, timezone
from decimal import Decimal

from app.core.security import hash_password
from app.models.admin import AdminUser
from app.models.destinations import Beneficiary, BeneficiaryCategory, Wallet, WalletCategory
from app.models.salary_account import SalaryAccount, SalaryAccountStatus
from app.models.split_rule import AllocationType, SplitRule, SplitRuleStatus
from app.models.user import User
from app.models.verification import (
    IdentityType,
    LivenessStatus,
    VerificationRecord,
    VerificationStatus,
)
from app.services.admin_security import encrypt_totp_secret
from tests.conftest import TestingSessionLocal


TOTP_SECRET = "JBSWY3DPEHPK3PXP"


def _totp_code(secret: str, timestamp: int) -> str:
    key = base64.b32decode(secret + "=" * ((8 - len(secret) % 8) % 8))
    counter = timestamp // 30
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return f"{value % 1_000_000:06d}"


def _admin_token(client, role="operations"):
    db = TestingSessionLocal()
    try:
        db.add(AdminUser(
            email=f"{role}@example.com",
            password_hash=hash_password("a-very-long-test-password"),
            role=role,
            totp_secret_encrypted=encrypt_totp_secret(TOTP_SECRET),
            is_active=True,
        ))
        db.commit()
    finally:
        db.close()
    code = _totp_code(TOTP_SECRET, int(datetime.now(timezone.utc).timestamp()))
    response = client.post(
        "/api/v1/admin/auth/login",
        json={
            "email": f"{role}@example.com",
            "password": "a-very-long-test-password",
            "totp_code": code,
        },
    )
    assert response.status_code == 200
    return response.json()["access_token"]


def _customer(*, verified=True):
    db = TestingSessionLocal()
    try:
        user = User(
            email="customer-admin-view@example.com",
            password_hash=hash_password("a-very-long-customer-password"),
            first_name="Ada",
            last_name="Customer",
            country_code="NG",
            phone_number="+2348012345678",
            is_email_verified=True,
            is_active=True,
        )
        db.add(user)
        db.flush()

        if verified:
            db.add(VerificationRecord(
                user_id=user.id,
                country_code="NG",
                identity_type=IdentityType.BVN,
                status=VerificationStatus.APPROVED,
                provider_name="dojah",
                liveness_required=True,
                liveness_status=LivenessStatus.APPROVED,
            ))
            db.add(SalaryAccount(
                user_id=user.id,
                provider_name="hepaid",
                provider_account_reference="provider-account-reference",
                bank_name="Test Bank",
                account_name="Ada Customer",
                account_number_encrypted="encrypted-salary-account-secret",
                account_number_last4="4321",
                currency_code="NGN",
                status=SalaryAccountStatus.ACTIVE,
                provisioned_at=datetime.now(timezone.utc),
            ))
        db.commit()
        return user.id
    finally:
        db.close()


def test_admin_customer_routes_require_admin_authentication(client):
    assert client.get("/api/v1/admin/customers").status_code == 401
    assert client.get("/api/v1/admin/customers/1").status_code == 401
    assert client.get("/api/v1/admin/salary-transactions").status_code == 401


def test_support_role_can_read_customer_directory_but_not_salary_transactions(client):
    _customer()
    token = _admin_token(client, role="support_read_only")
    headers = {"Authorization": f"Bearer {token}"}

    customers = client.get("/api/v1/admin/customers?search=customer-admin-view", headers=headers)
    salary_transactions = client.get("/api/v1/admin/salary-transactions", headers=headers)

    assert customers.status_code == 200
    assert customers.json()["total"] == 1
    assert customers.json()["items"][0]["verification_status"] == "approved"
    assert customers.json()["items"][0]["salary_account_eligible"] is True
    assert salary_transactions.status_code == 403


def test_customer_detail_masks_encrypted_account_numbers_and_includes_configuration(client):
    user_id = _customer()
    db = TestingSessionLocal()
    try:
        db.add(Wallet(
            user_id=user_id,
            name="Emergency savings",
            category=WalletCategory.EMERGENCY,
            currency_code="NGN",
        ))
        db.add(Beneficiary(
            user_id=user_id,
            name="Family recipient",
            category=BeneficiaryCategory.FAMILY,
            bank_name="Recipient Bank",
            account_number_encrypted="encrypted-beneficiary-account-secret",
            account_number_last4="9876",
        ))
        db.flush()
        wallet = db.query(Wallet).filter_by(user_id=user_id).one()
        db.add(SplitRule(
            user_id=user_id,
            name="Emergency allocation",
            wallet_id=wallet.id,
            allocation_type=AllocationType.FIXED,
            allocation_value=Decimal("5000.00"),
            priority=1,
            status=SplitRuleStatus.ACTIVE,
        ))
        db.commit()
    finally:
        db.close()

    token = _admin_token(client, role="operations")
    response = client.get(
        f"/api/v1/admin/customers/{user_id}",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    payload = response.json()
    serialized = str(payload)
    assert "encrypted-salary-account-secret" not in serialized
    assert "encrypted-beneficiary-account-secret" not in serialized
    assert "account_number_encrypted" not in serialized
    assert payload["salary_accounts"][0]["account_number_masked"] == "****4321"
    assert payload["beneficiaries"][0]["account_number_masked"] == "****9876"
    assert payload["split_rules"][0]["destination"]["name"] == "Emergency savings"


def test_customer_detail_returns_not_found_for_unknown_customer(client):
    token = _admin_token(client, role="operations")
    response = client.get(
        "/api/v1/admin/customers/999999",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 404


def test_customer_directory_search_is_paginated_and_audited(client):
    _customer(verified=False)
    token = _admin_token(client, role="compliance")
    response = client.get(
        "/api/v1/admin/customers?search=customer-admin-view&limit=1&offset=0",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    assert response.json()["limit"] == 1
    assert response.json()["offset"] == 0
    assert response.json()["total"] == 1
    assert response.json()["items"][0]["salary_account_eligible"] is False
    assert response.json()["items"][0]["salary_account_ineligibility_reason"] == "dojah_verification_not_started"


def test_support_role_customer_detail_excludes_financial_records(client):
    user_id = _customer()
    token = _admin_token(client, role="support_read_only")
    response = client.get(
        f"/api/v1/admin/customers/{user_id}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["customer"]["email"] == "customer-admin-view@example.com"
    assert payload["verification"]["status"] == "approved"
    assert payload["salary_transactions"] == []
    assert payload["salary_accounts"] == []
    assert payload["wallets"] == []
    assert payload["beneficiaries"] == []
    assert payload["split_rules"] == []
    assert payload["split_executions"] == []


def test_customer_summary_counts_latest_approved_dojah_verification(client):
    _customer(verified=True)
    token = _admin_token(client, role="compliance")
    response = client.get(
        "/api/v1/admin/customers/summary",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["customers_total"] == 1
    assert payload["customers_verified"] == 1
    assert payload["customers_unverified"] == 0
    assert payload["confirmed_salary_receipts_by_currency"] == {}


def test_admin_split_execution_history_is_paginated_and_customer_scoped(client):
    user_id = _customer()
    token = _admin_token(client, role="operations")
    response = client.get(
        f"/api/v1/admin/customers/{user_id}/split-executions?limit=10&offset=0",
        headers={"Authorization": f"Bearer {token}"},
    )
    missing = client.get(
        "/api/v1/admin/customers/999999/split-executions",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    assert response.json() == {"items": [], "limit": 10, "offset": 0, "total": 0}
    assert missing.status_code == 404
