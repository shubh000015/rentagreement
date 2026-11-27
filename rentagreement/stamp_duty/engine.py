from __future__ import annotations

import hashlib
import json
from decimal import Decimal

from pydantic import BaseModel

from rentagreement.domain.models import Property, RentTerms
from rentagreement.domain.money import ceil_to, format_inr, round_to
from rentagreement.states.schema import Bracket, StateConfig

_PCT = Decimal(100)
_CENT = Decimal("0.01")


class LineItem(BaseModel):
    label: str
    amount: Decimal
    formula: str


class StampDutyQuote(BaseModel):
    """Deterministic, fully explained duty computation. Zero LLM tokens."""

    state_code: str
    rules_version: str
    article: str
    dutiable_value: Decimal
    stamp_duty: Decimal
    fees: list[LineItem]
    total_payable: Decimal
    breakdown: list[LineItem]
    registration_required: bool
    registration_authority: str
    warnings: list[str]
    rules_verified: bool
    input_hash: str


def _select_bracket(brackets: list[Bracket], months: int) -> Bracket:
    for bracket in brackets:
        if bracket.max_months is None or months <= bracket.max_months:
            return bracket
    raise ValueError(f"No stamp duty bracket covers a {months}-month term")


def _rent_basis(bracket: Bracket, terms: RentTerms) -> tuple[Decimal, str]:
    schedule = terms.rent_schedule()
    if bracket.include_maintenance:
        schedule = [r + terms.maintenance_monthly for r in schedule]
    total = sum(schedule, Decimal(0))
    match bracket.basis:
        case "total_rent":
            return total, f"total rent for {terms.duration_months} months"
        case "average_annual_rent":
            years = max(Decimal(terms.duration_months) / 12, Decimal(1))
            return (total / years).quantize(
                _CENT
            ), f"average annual rent ({format_inr(total)} / {years:.2f} yrs)"
        case "monthly_rent":
            return schedule[0], "monthly rent"
        case "none":
            return Decimal(0), "fixed duty"


def _deposit_component(bracket: Bracket, terms: RentTerms) -> tuple[Decimal, str] | None:
    rule, deposit = bracket.deposit, terms.security_deposit
    if deposit == 0 or rule.mode == "exclude":
        return None
    if rule.mode == "include":
        return deposit, "refundable security deposit"
    interest = (deposit * rule.interest_rate_percent / _PCT * Decimal(terms.duration_months) / 12).quantize(
        _CENT
    )
    return interest, (
        f"notional interest @ {rule.interest_rate_percent}% p.a. on deposit "
        f"{format_inr(deposit)} for {terms.duration_months} months"
    )


def calculate_stamp_duty(terms: RentTerms, prop: Property, cfg: StateConfig) -> StampDutyQuote:
    rules = cfg.stamp_duty
    bracket = _select_bracket(rules.brackets, terms.duration_months)
    breakdown: list[LineItem] = []
    warnings: list[str] = []

    rent_value, rent_desc = _rent_basis(bracket, terms)
    dutiable = rent_value
    if bracket.basis != "none":
        breakdown.append(LineItem(label="Rent component", amount=rent_value, formula=rent_desc))
    if (dep := _deposit_component(bracket, terms)) is not None:
        dutiable += dep[0]
        breakdown.append(LineItem(label="Deposit component", amount=dep[0], formula=dep[1]))

    duty = (dutiable * bracket.rate_percent / _PCT).quantize(_CENT) + bracket.fixed_amount
    breakdown.append(
        LineItem(
            label="Computed duty",
            amount=duty,
            formula=f"{bracket.rate_percent}% of {format_inr(dutiable)}"
            + (f" + fixed {format_inr(bracket.fixed_amount)}" if bracket.fixed_amount else ""),
        )
    )
    if bracket.minimum is not None and duty < bracket.minimum:
        duty = bracket.minimum
        breakdown.append(LineItem(label="Minimum applied", amount=duty, formula="statutory minimum"))
    if bracket.maximum is not None and duty > bracket.maximum:
        duty = bracket.maximum
        breakdown.append(LineItem(label="Cap applied", amount=duty, formula="statutory maximum"))

    match rules.rounding.mode:
        case "ceil":
            rounded = ceil_to(duty, rules.rounding.step)
        case "round":
            rounded = round_to(duty, rules.rounding.step)
        case _:
            rounded = duty
    if rounded != duty:
        breakdown.append(
            LineItem(
                label="Rounded", amount=rounded, formula=f"{rules.rounding.mode} to ₹{rules.rounding.step}"
            )
        )
    duty = rounded

    registration_required = cfg.registration.mandatory or (
        terms.duration_months > cfg.registration.required_above_months
    )
    fees = [
        LineItem(label=f.label, amount=f.amount, formula=f.code)
        for f in rules.fees
        if f.area_type in ("any", prop.area_type) and (registration_required or not f.only_if_registered)
    ]

    if terms.duration_months > cfg.max_recommended_months:
        warnings.append(
            f"Term of {terms.duration_months} months exceeds {cfg.max_recommended_months}; "
            f"the agreement must be registered with the {cfg.registration.authority}. "
            "Aadhaar eSign alone does not satisfy registration."
        )
    if cfg.registration.mandatory and cfg.registration.note:
        warnings.append(cfg.registration.note)
    if cfg.verified_on is None:
        warnings.append(
            f"{cfg.name.en} duty rules ({cfg.rules_version}) are not yet marked as legally "
            "verified; confirm with a practitioner before production use."
        )
    warnings.extend(cfg.compliance_notes)

    payload = json.dumps(
        {"terms": terms.model_dump(mode="json"), "area": prop.area_type, "rules": cfg.rules_version},
        sort_keys=True,
    )
    return StampDutyQuote(
        state_code=cfg.code,
        rules_version=cfg.rules_version,
        article=rules.article,
        dutiable_value=dutiable,
        stamp_duty=duty,
        fees=fees,
        total_payable=duty + sum((f.amount for f in fees), Decimal(0)),
        breakdown=breakdown,
        registration_required=registration_required,
        registration_authority=cfg.registration.authority,
        warnings=warnings,
        rules_verified=cfg.verified_on is not None,
        input_hash=hashlib.sha256(payload.encode()).hexdigest(),
    )
