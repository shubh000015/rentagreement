"""Schema for a state's rules: duty brackets, fees, registration, terminology, clauses."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class _Cfg(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Bilingual(_Cfg):
    en: str
    hi: str


class DepositRule(_Cfg):
    """How the security deposit enters the dutiable value."""

    mode: Literal["exclude", "include", "notional_interest"] = "exclude"
    # notional_interest: deposit * rate% per year * (months / 12)  (e.g. Maharashtra Art. 36A)
    interest_rate_percent: Decimal = Decimal(10)


class Bracket(_Cfg):
    """First bracket whose `max_months` >= term applies. `max_months: null` = open-ended."""

    max_months: int | None = None
    basis: Literal["total_rent", "average_annual_rent", "monthly_rent", "none"]
    rate_percent: Decimal = Decimal(0)
    fixed_amount: Decimal = Decimal(0)
    include_maintenance: bool = False
    deposit: DepositRule = DepositRule()
    minimum: Decimal | None = None
    maximum: Decimal | None = None


class Rounding(_Cfg):
    mode: Literal["ceil", "round", "none"] = "ceil"
    step: Decimal = Decimal(1)


class Fee(_Cfg):
    code: str
    label: str
    amount: Decimal
    area_type: Literal["urban", "rural", "any"] = "any"
    only_if_registered: bool = True


class StampDutyRules(_Cfg):
    article: str
    brackets: list[Bracket] = Field(min_length=1)
    rounding: Rounding = Rounding()
    fees: list[Fee] = Field(default_factory=list)

    @model_validator(mode="after")
    def _brackets_sorted(self) -> StampDutyRules:
        bounds = [b.max_months for b in self.brackets]
        finite = [b for b in bounds if b is not None]
        if finite != sorted(finite) or (None in bounds and bounds[-1] is not None):
            raise ValueError("brackets must be ordered by max_months with the open bracket last")
        return self


class RegistrationRules(_Cfg):
    mandatory: bool = False
    # Registration Act s.17(1)(d) covers leases "from year to year" or exceeding one year; 11 is
    # the conservative threshold used in practice (12-month terms are treated as year-to-year).
    required_above_months: int = 11
    authority: str = "Sub-Registrar"
    note: str | None = None


class EStampConfig(_Cfg):
    # Denomination (₹) -> Digio e-stamp tag name configured in your Digio dashboard.
    digio_tags: dict[int, str] = Field(default_factory=dict)
    certificate_prefix: str | None = None  # e.g. "IN-DL" for SHCIL Delhi certificates


class Clause(_Cfg):
    id: str
    order: int
    title: Bilingual
    body: Bilingual
    when: str | None = None  # Jinja expression evaluated against the drafting context


class ClauseOverrides(_Cfg):
    replace: list[Clause] = Field(default_factory=list)
    add: list[Clause] = Field(default_factory=list)
    remove: list[str] = Field(default_factory=list)


class Terminology(_Cfg):
    document_title: Bilingual = Bilingual(en="Rent Agreement", hi="किरायानामा")
    landlord: Bilingual = Bilingual(en="Landlord", hi="मकान मालिक")
    tenant: Bilingual = Bilingual(en="Tenant", hi="किरायेदार")


class StateConfig(_Cfg):
    code: str = Field(pattern=r"^[A-Z]{2}$")
    name: Bilingual
    rules_version: str
    effective_from: date
    verified_on: date | None = None
    sources: list[str] = Field(default_factory=list)
    governing_law: Bilingual
    terminology: Terminology = Terminology()
    max_deposit_months: Decimal | None = None  # statutory cap on deposit, in months of rent
    police_verification_required: bool = False
    stamp_duty: StampDutyRules
    registration: RegistrationRules = RegistrationRules()
    estamp: EStampConfig = EStampConfig()
    clauses: ClauseOverrides = ClauseOverrides()
    compliance_notes: list[str] = Field(default_factory=list)
