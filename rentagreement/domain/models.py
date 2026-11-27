"""Validated input model for a residential rent agreement."""

from __future__ import annotations

import hashlib
import json
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal

from dateutil.relativedelta import relativedelta
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

Mobile = Annotated[str, StringConstraints(pattern=r"^[6-9]\d{9}$")]
Pincode = Annotated[str, StringConstraints(pattern=r"^[1-9]\d{5}$")]
Pan = Annotated[str, StringConstraints(pattern=r"^[A-Z]{5}\d{4}[A-Z]$", to_upper=True)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=120)]
Money = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)]


class Language(StrEnum):
    EN = "en"
    HI = "hi"
    BILINGUAL = "bilingual"


class Relation(StrEnum):
    SON_OF = "S/o"
    DAUGHTER_OF = "D/o"
    WIFE_OF = "W/o"
    HUSBAND_OF = "H/o"


class PaymentMode(StrEnum):
    BANK_TRANSFER = "bank_transfer"
    UPI = "upi"
    CHEQUE = "cheque"
    CASH = "cash"


class Furnishing(StrEnum):
    UNFURNISHED = "unfurnished"
    SEMI_FURNISHED = "semi_furnished"
    FULLY_FURNISHED = "fully_furnished"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, frozen=True)


class Party(_Strict):
    full_name: Name
    relation: Relation = Relation.SON_OF
    relative_name: Name
    age: int = Field(ge=18, le=120)
    mobile: Mobile = Field(description="Used as the Aadhaar eSign identifier / OTP channel.")
    email: str | None = Field(default=None, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    address: Annotated[str, StringConstraints(min_length=10, max_length=400)]
    pan: Pan | None = None
    birth_year: int | None = Field(default=None, ge=1900, le=2010)

    @model_validator(mode="after")
    def _birth_year_consistent(self) -> Party:
        if self.birth_year is not None and abs((date.today().year - self.birth_year) - self.age) > 1:
            raise ValueError("birth_year does not match age")
        return self


class Property(_Strict):
    address: Annotated[str, StringConstraints(min_length=10, max_length=400)]
    city: Name
    state_code: Annotated[str, StringConstraints(pattern=r"^[A-Z]{2}$", to_upper=True)]
    pincode: Pincode
    area_type: Literal["urban", "rural"] = "urban"
    property_type: Literal["apartment", "independent_house", "villa", "room", "pg"] = "apartment"
    bhk: int | None = Field(default=None, ge=1, le=10)
    carpet_area_sqft: int | None = Field(default=None, ge=50, le=50_000)
    furnishing: Furnishing = Furnishing.UNFURNISHED


class Fixture(_Strict):
    name: Annotated[str, StringConstraints(min_length=2, max_length=80)]
    quantity: int = Field(default=1, ge=1, le=100)


class RentTerms(_Strict):
    monthly_rent: Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=2)]
    security_deposit: Money = Decimal(0)
    maintenance_monthly: Money = Decimal(0)
    maintenance_paid_by: Literal["landlord", "tenant"] = "tenant"
    start_date: date
    duration_months: int = Field(ge=1, le=60)
    rent_due_day: int = Field(default=5, ge=1, le=28)
    annual_escalation_percent: Annotated[Decimal, Field(ge=0, le=25, decimal_places=2)] = Decimal(0)
    notice_period_months: int = Field(default=1, ge=1, le=6)
    lock_in_months: int = Field(default=0, ge=0, le=60)
    payment_mode: PaymentMode = PaymentMode.BANK_TRANSFER
    stamp_duty_paid_by: Literal["landlord", "tenant", "shared"] = "tenant"

    @model_validator(mode="after")
    def _lock_in_within_term(self) -> RentTerms:
        if self.lock_in_months > self.duration_months:
            raise ValueError("lock_in_months cannot exceed duration_months")
        return self

    @property
    def end_date(self) -> date:
        return self.start_date + relativedelta(months=self.duration_months) - relativedelta(days=1)

    def rent_schedule(self) -> list[Decimal]:
        """Rent per month for the whole term, compounding escalation every 12 months."""
        factor = Decimal(1) + self.annual_escalation_percent / Decimal(100)
        return [
            (self.monthly_rent * factor ** (month // 12)).quantize(Decimal("0.01"))
            for month in range(self.duration_months)
        ]

    @property
    def total_rent(self) -> Decimal:
        return sum(self.rent_schedule(), Decimal(0))


class AgreementRequest(_Strict):
    landlords: list[Party] = Field(min_length=1, max_length=4)
    tenants: list[Party] = Field(min_length=1, max_length=6)
    property: Property
    terms: RentTerms
    fixtures: list[Fixture] = Field(default_factory=list, max_length=60)
    custom_clauses: list[Annotated[str, StringConstraints(min_length=5, max_length=500)]] = Field(
        default_factory=list, max_length=10
    )
    language: Language = Language.EN
    execution_city: Name | None = None

    @field_validator("custom_clauses")
    @classmethod
    def _dedupe_clauses(cls, value: list[str]) -> list[str]:
        seen: set[str] = set()
        unique = []
        for clause in value:
            key = " ".join(clause.lower().split())
            if key not in seen:
                seen.add(key)
                unique.append(clause)
        return unique

    @model_validator(mode="after")
    def _distinct_signers(self) -> AgreementRequest:
        mobiles = [p.mobile for p in (*self.landlords, *self.tenants)]
        if len(mobiles) != len(set(mobiles)):
            raise ValueError("every signer needs a distinct mobile number for Aadhaar eSign")
        return self

    def fingerprint(self) -> str:
        """Stable hash of the full request; identical inputs produce identical documents."""
        canonical = json.dumps(self.model_dump(mode="json"), sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(canonical.encode()).hexdigest()
