from datetime import datetime, timezone

import pytest

from app.workers.monnify_collections import (
    _minor_units,
    _paid_at,
    _verified_reserved_account_matches,
)


def test_verified_reserved_account_reference_must_match_webhook_reference():
    verified = {
        "product": {
            "type": "RESERVED_ACCOUNT",
            "reference": "reserved-account-ref-1",
        }
    }
    assert _verified_reserved_account_matches(verified, "reserved-account-ref-1")
    assert not _verified_reserved_account_matches(verified, "another-account-ref")


def test_only_reserved_account_products_are_eligible():
    assert not _verified_reserved_account_matches(
        {"product": {"type": "WEB_SDK", "reference": "reserved-account-ref-1"}},
        "reserved-account-ref-1",
    )
    assert not _verified_reserved_account_matches({}, "reserved-account-ref-1")


@pytest.mark.parametrize(
    "value,expected",
    [
        ("1000.00", 100000),
        ("0.01", 1),
        (1000, 100000),
    ],
)
def test_monnify_amount_is_converted_to_minor_units(value, expected):
    assert _minor_units(value) == expected


@pytest.mark.parametrize("value", ["0", "-1.00", "1.001", "NaN", None])
def test_invalid_monnify_amount_is_rejected(value):
    with pytest.raises(ValueError):
        _minor_units(value)


def test_paid_timestamp_is_normalized_to_utc():
    value = "2026-12-13T11:30:00.000+0100"
    parsed = _paid_at(value)
    assert parsed.tzinfo == timezone.utc
    assert parsed == datetime(2026, 12, 13, 10, 30, tzinfo=timezone.utc)
