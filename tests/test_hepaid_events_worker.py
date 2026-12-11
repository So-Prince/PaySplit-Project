from datetime import datetime, timezone

import pytest

from app.workers.hepaid_events import (
    _validated_credit_fee_minor,
    _validated_credit_paid_at,
)


def _verified_credit(**overrides):
    payload = {
        "reference": "salary_payment_001",
        "amount": 125000,
        "amountPaid": 125000,
        "fee": 0,
        "currency": "NGN",
        "source": "VirtualAccount",
        "paidAt": "2026-12-10T08:00:00+00:00",
        "virtualAccountId": "hepaid-virtual-account-id-001",
    }
    payload.update(overrides)
    return payload


def _validate(payload):
    return _validated_credit_paid_at(
        payload,
        payment_reference="salary_payment_001",
        expected_virtual_account_id="hepaid-virtual-account-id-001",
        expected_amount=125000,
        event_amount_paid=125000,
        currency_code="NGN",
    )


def test_verified_credit_requires_matching_provider_virtual_account_id():
    assert _validate(_verified_credit()) == datetime(
        2026, 12, 10, 8, 0, tzinfo=timezone.utc
    )
    assert _validate(_verified_credit(
        virtualAccountId="another-provider-account-id"
    )) is None
    assert _validate(_verified_credit(virtualAccountId=None)) is None


@pytest.mark.parametrize("amount", [125000.0, "125000", True])
def test_verified_credit_requires_integer_amount_not_coercible_value(amount):
    assert _validate(_verified_credit(amount=amount)) is None


@pytest.mark.parametrize(
    "paid_at",
    [
        "not-a-date",
        "2026-12-10T08:00:00",
        None,
    ],
)
def test_verified_credit_requires_valid_timezone_aware_settlement_time(paid_at):
    assert _validate(_verified_credit(paidAt=paid_at)) is None


def test_verified_credit_rejects_mismatched_reference_amount_currency_or_source():
    assert _validate(_verified_credit(reference="different")) is None
    assert _validate(_verified_credit(amountPaid=124999)) is None
    assert _validate(_verified_credit(currency="USD")) is None
    assert _validate(_verified_credit(source="BankTransfer")) is None



def test_verified_credit_fee_must_be_a_matching_non_negative_integer():
    assert _validated_credit_fee_minor(
        _verified_credit(), expected_fee_minor=0
    ) == 0
    assert _validated_credit_fee_minor(
        _verified_credit(fee=250), expected_fee_minor=250
    ) == 250
    assert _validated_credit_fee_minor(
        _verified_credit(fee=250), expected_fee_minor=0
    ) is None


@pytest.mark.parametrize("fee", [None, -1, 1.5, "0", True])
def test_verified_credit_rejects_missing_or_invalid_fee(fee):
    assert _validated_credit_fee_minor(
        _verified_credit(fee=fee), expected_fee_minor=0
    ) is None
