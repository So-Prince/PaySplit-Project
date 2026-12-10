from decimal import Decimal

from app.services.split_execution import _minor_units, _percentage_minor
from app.services.product_analytics import _safe_properties


def test_fixed_allocations_convert_exactly_to_minor_units():
    assert _minor_units(Decimal("0.01")) == 1
    assert _minor_units(Decimal("1250.50")) == 125_050
    assert _minor_units(Decimal("999999999.99")) == 99_999_999_999


def test_percentage_allocations_use_original_amount_and_round_down():
    original_salary_minor = 10_001

    assert _percentage_minor(original_salary_minor, Decimal("100")) == 10_001
    assert _percentage_minor(original_salary_minor, Decimal("50")) == 5_000
    assert _percentage_minor(original_salary_minor, Decimal("33.3333")) == 3_333
    assert _percentage_minor(original_salary_minor, Decimal("0.01")) == 1


def test_percentage_allocation_that_rounds_below_one_minor_unit_is_zero():
    assert _percentage_minor(1, Decimal("0.01")) == 0


def test_product_analytics_properties_are_allowlisted_and_pii_minimised():
    properties = _safe_properties({
        "status": "successful",
        "provider": "hepaid",
        "currency_code": "NGN",
        "account_number": "0123456789",
        "email": "customer@example.com",
        "token": "secret-token",
        "raw_provider_payload": {"account": "0123456789"},
        "unsupported_field": "must not persist",
    })

    assert properties == {
        "status": "successful",
        "provider": "hepaid",
        "currency_code": "NGN",
    }


def test_product_analytics_ignores_null_and_unsupported_properties():
    assert _safe_properties({
        "status": None,
        "provider_payload": {"secret": "value"},
    }) is None


def test_product_analytics_drops_non_primitive_values_and_bounds_strings():
    class SensitiveProviderObject:
        def __str__(self):
            return "account=0123456789 token=should-not-be-stored"

    properties = _safe_properties({
        "provider": SensitiveProviderObject(),
        "status": "x" * 500,
        "outcome": float("inf"),
    })

    assert properties == {"status": "x" * 120}
