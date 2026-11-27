"""Provider-neutral contracts for e-stamping and Aadhaar eSign.

Agents depend only on these protocols and models; Digio, Setu, the SHCIL-certificate flow and
the demo providers are interchangeable implementations selected at runtime.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal, Protocol

from pydantic import BaseModel, Field

from rentagreement.stamp_duty.engine import StampDutyQuote
from rentagreement.states.schema import StateConfig

SignStatus = Literal["pending", "completed", "failed", "expired", "cancelled"]
Role = Literal["landlord", "tenant"]


class Signer(BaseModel):
    role: Role
    name: str
    mobile: str
    email: str | None = None
    birth_year: int | None = None

    @property
    def masked(self) -> str:
        return f"XXXXXX{self.mobile[-4:]}"


class StampContext(BaseModel):
    """Facts printed on an e-stamp certificate."""

    agreement_id: str
    reference: str
    first_party: str
    second_party: str
    property_description: str
    consideration: Decimal
    duty_paid_by: str


class StampCertificate(BaseModel):
    """An e-stamp certificate document (uploaded SHCIL certificate or demo specimen)."""

    number: str
    amount: Decimal
    state_code: str
    issued_on: date
    first_party: str | None = None
    pdf_path: str
    sha256: str


class StampPlan(BaseModel):
    provider: Literal["digio", "certificate", "demo"]
    state_code: str
    required_duty: Decimal
    papers: list[int] = Field(default_factory=list)
    face_value: Decimal
    digio_tags: dict[str, int] = Field(default_factory=dict)
    certificate: StampCertificate | None = None
    certificate_numbers: list[str] = Field(default_factory=list)

    @property
    def overpayment(self) -> Decimal:
        return self.face_value - self.required_duty


class SignerState(BaseModel):
    role: Role
    name: str
    identifier: str  # masked mobile
    status: str = "pending"
    sign_url: str | None = None
    signed_at: datetime | None = None


class SignatureSession(BaseModel):
    provider: Literal["digio", "setu", "demo"]
    request_id: str
    status: SignStatus = "pending"
    signers: list[SignerState]
    created_at: datetime


class SignatureStatus(BaseModel):
    status: SignStatus
    signers: list[SignerState]
    estamp_certificates: list[str] = Field(default_factory=list)
    raw_status: str


class StampingProvider(Protocol):
    name: str

    def prepare(
        self,
        *,
        quote: StampDutyQuote,
        cfg: StateConfig,
        certificate: StampCertificate | None,
        context: StampContext,
    ) -> StampPlan: ...


class ESignProvider(Protocol):
    name: str

    def create_request(
        self,
        *,
        pdf: bytes,
        filename: str,
        signers: list[Signer],
        reference: str,
        stamp: StampPlan | None,
        redirect_url: str,
    ) -> SignatureSession: ...

    def get_status(self, request_id: str, signers: list[SignerState]) -> SignatureStatus: ...

    def download_signed(self, request_id: str) -> bytes: ...
