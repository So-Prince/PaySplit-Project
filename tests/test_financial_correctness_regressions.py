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


def test_split_execution_terminal_status_reflects_allocation_and_skips():
    from app.models.split_execution import SplitExecutionStatus
    from app.services.split_execution import _execution_status

    assert _execution_status(0, 0) == SplitExecutionStatus.SUCCESSFUL
    assert _execution_status(5_000, 0) == SplitExecutionStatus.SUCCESSFUL
    assert _execution_status(0, 1) == SplitExecutionStatus.FAILED
    assert _execution_status(5_000, 1) == SplitExecutionStatus.PARTIALLY_COMPLETED


def test_split_percentage_never_exceeds_original_salary_at_one_hundred_percent():
    from app.services.split_execution import _percentage_minor

    for salary_minor in (1, 99, 100, 101, 10_001, 25_000_000):
        assert _percentage_minor(salary_minor, Decimal("100")) == salary_minor


def test_split_percentage_is_monotonic_for_increasing_valid_percentages():
    from app.services.split_execution import _percentage_minor

    salary_minor = 9_999_999
    values = [
        _percentage_minor(salary_minor, Decimal(str(percent)))
        for percent in (0, 1, 10, 25, 50, 75, 99, 100)
    ]

    assert values == sorted(values)
    assert values[0] == 0
    assert values[-1] == salary_minor


def test_analytics_report_date_bounds_and_zero_denominator_are_explicit():
    from datetime import date
    import pytest
    from app.analytics.report import _bounds, _rate

    start, end = _bounds(date(2026, 12, 1), date(2026, 12, 31))
    assert start.isoformat() == "2026-12-01T00:00:00+00:00"
    assert end.isoformat() == "2027-01-01T00:00:00+00:00"

    with pytest.raises(ValueError):
        _bounds(date(2026, 12, 31), date(2026, 12, 1))

    assert _rate(0, 0) == {
        "numerator": 0,
        "denominator": 0,
        "rate": None,
    }


def test_percentage_minor_units_match_floor_arithmetic_across_boundaries():
    """Percentage allocations use integer minor units and always round down."""
    percentages = (
        Decimal("0.01"),
        Decimal("0.10"),
        Decimal("1"),
        Decimal("12.34"),
        Decimal("33.3333"),
        Decimal("49.99"),
        Decimal("50"),
        Decimal("66.6667"),
        Decimal("99.99"),
        Decimal("100"),
    )
    salary_amounts = (
        1,
        2,
        9,
        10,
        99,
        100,
        101,
        9_999,
        10_001,
        1_000_000,
        9_999_999_999,
    )

    for salary_minor in salary_amounts:
        previous = -1
        for percentage in percentages:
            actual = _percentage_minor(salary_minor, percentage)
            exact = (
                Decimal(salary_minor) * percentage / Decimal("100")
            )
            expected = int(exact)

            assert actual == expected
            assert 0 <= actual <= salary_minor
            assert actual >= previous
            previous = actual


def test_percentage_minor_units_are_deterministic_for_repeated_calls():
    cases = (
        (1, Decimal("33.3333")),
        (101, Decimal("33.3333")),
        (10_001, Decimal("15.50")),
        (25_000_000, Decimal("99.99")),
    )

    for salary_minor, percentage in cases:
        first = _percentage_minor(salary_minor, percentage)
        second = _percentage_minor(salary_minor, percentage)
        assert first == second

