"""Stamp duty engine and denomination planner, checked against hand-computed values."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from rentagreement.domain.models import Property, RentTerms
from rentagreement.domain.money import format_inr, rupees_in_words
from rentagreement.errors import ConfigurationError
from rentagreement.stamp_duty import calculate_stamp_duty, plan_denominations, to_tag_request
from rentagreement.states import StateRegistry


def terms(**kw: object) -> RentTerms:
    base: dict[str, object] = {
        "monthly_rent": "28000",
        "start_date": date(2026, 12, 1),
        "duration_months": 11,
    }
    return RentTerms.model_validate({**base, **kw})


def prop(state: str, area: str = "urban") -> Property:
    return Property(
        address="Flat 1, Some Building, Some Road",
        city="City",
        state_code=state,
        pincode="110001",
        area_type=area,
    )  # type: ignore[arg-type]


def test_delhi_short_term_uses_total_rent(registry: StateRegistry) -> None:
    q = calculate_stamp_duty(terms(), prop("DL"), registry.get("DL"))
    assert q.stamp_duty == Decimal("6160")  # 2% of 28,000 x 11
    assert not q.registration_required
    assert q.fees == []


def test_delhi_multi_year_uses_average_annual_rent_with_escalation(registry: StateRegistry) -> None:
    q = calculate_stamp_duty(
        terms(monthly_rent="20000", duration_months=24, annual_escalation_percent="5"),
        prop("DL"),
        registry.get("DL"),
    )
    # (12 x 20,000 + 12 x 21,000) / 2 years = 2,46,000 -> 2% = 4,920
    assert q.stamp_duty == Decimal("4920")
    assert q.registration_required
    assert any("registered" in w for w in q.warnings)
    assert q.total_payable == Decimal("4920") + Decimal("1100")


def test_maharashtra_notional_interest_and_rounding(registry: StateRegistry) -> None:
    q = calculate_stamp_duty(
        terms(monthly_rent="30000", security_deposit="100000"), prop("MH"), registry.get("MH")
    )
    # 3,30,000 + (1,00,000 x 10% x 11/12 = 9,166.67) = 3,39,166.67 x 0.25% = 847.92 -> ceil 100
    assert q.stamp_duty == Decimal("900")
    assert [(b.label, b.amount) for b in q.breakdown][-1] == ("Rounded", Decimal("900"))
    assert q.registration_required  # mandatory in MH regardless of term
    assert not any("longer than" in w for w in q.warnings)  # the state note covers mandatory registration
    assert {f.label for f in q.fees} == {"Registration fee (urban)", "Document handling charges"}
    assert q.total_payable == Decimal("2200")


def test_maharashtra_rural_fee(registry: StateRegistry) -> None:
    q = calculate_stamp_duty(terms(), prop("MH", "rural"), registry.get("MH"))
    assert {f.label for f in q.fees} == {"Registration fee (rural)", "Document handling charges"}


def test_karnataka_cap(registry: StateRegistry) -> None:
    q = calculate_stamp_duty(
        terms(monthly_rent="20000", security_deposit="100000"), prop("KA"), registry.get("KA")
    )
    assert q.stamp_duty == Decimal("500")
    assert any(line.label == "Cap applied" for line in q.breakdown)


def test_unverified_rules_are_flagged_for_operators_only(registry: StateRegistry) -> None:
    q = calculate_stamp_duty(terms(), prop("TN"), registry.get("TN"))
    assert not q.rules_verified
    assert not any("verified" in w for w in q.warnings)


def test_quote_is_deterministic(registry: StateRegistry) -> None:
    a = calculate_stamp_duty(terms(), prop("DL"), registry.get("DL"))
    b = calculate_stamp_duty(terms(), prop("DL"), registry.get("DL"))
    assert a == b


@pytest.mark.parametrize(
    ("duty", "denoms", "expected"),
    [
        (Decimal("6160"), [10, 50, 100, 500, 1000], [1000] * 6 + [100, 50, 10]),
        (Decimal("847.92"), [100, 500, 1000], [500, 100, 100, 100, 100]),
        (Decimal("120"), [100, 500], [100, 100]),
        (Decimal("0"), [100], []),
    ],
)
def test_denomination_planner(duty: Decimal, denoms: list[int], expected: list[int]) -> None:
    assert plan_denominations(duty, denoms) == expected


def test_planner_trades_overpayment_against_paper_fees() -> None:
    # ₹1,900 exact needs 10 papers; at ₹50/paper two ₹1,000 papers (₹100 over) cost less overall.
    assert plan_denominations(Decimal("1900"), [100, 1000]) == [1000] + [100] * 9
    assert plan_denominations(Decimal("1900"), [100, 1000], Decimal(5)) == [1000] + [100] * 9
    assert plan_denominations(Decimal("1900"), [100, 1000], Decimal(50)) == [1000, 1000]


def test_tag_request_requires_all_denominations() -> None:
    assert to_tag_request([500, 100, 100], {100: "DL100", 500: "DL500"}) == {"DL500": 1, "DL100": 2}
    with pytest.raises(ConfigurationError):
        to_tag_request([50], {100: "DL100"})


def test_money_formatting() -> None:
    assert format_inr(Decimal("1250000")) == "₹12,50,000"
    assert format_inr(Decimal("999.5")) == "₹999.50"
    assert rupees_in_words(125000) == "Rupees One Lakh Twenty Five Thousand Only"
    assert rupees_in_words(Decimal("20000000.50")) == "Rupees Two Crore and Fifty Paise Only"
    assert rupees_in_words(Decimal("1.01")) == "Rupees One and One Paisa Only"
    with pytest.raises(ValueError):
        rupees_in_words(Decimal("-1"))


def test_all_state_configs_load(registry: StateRegistry) -> None:
    assert {"DL", "KA", "MH", "TN"} <= set(registry.codes())
