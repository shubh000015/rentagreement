from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal, Protocol

from pydantic import BaseModel, Field

from rentagreement.stamp_duty.engine import StampDutyQuote
from rentagreement.states.schema import StateConfig

SignStatus = Literal["pending", "completed", "failed", "expired", "cancelled"]


class Signer(BaseModel):
    role: Literal["landlord", "tenant"]
    name: str
    mobile: str
    email: str | None = None
    birth_year: int | None = None

    @property
    def masked(self) -> str:
        return f"XXXXXX{self.mobile[-4:]}"


class StampCertificate(BaseModel):
    """A government e-stamp certificate (e.g. SHCIL) purchased and uploaded by the operator."""

    number: str
    amount: Decimal
    state_code: str
    issued_on: date
    first_party: str | None = None
    pdf_path: str
    sha256: str


class StampPlan(BaseModel):
    provider: Literal["digio", "certificate"]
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
    role: Literal["landlord", "tenant"]
    name: str
    identifier: str  # masked
    status: str = "pending"
    sign_url: str | None = None


class SignatureSession(BaseModel):
    provider: Literal["digio", "setu"]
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
        self, *, quote: StampDutyQuote, cfg: StateConfig, certificate: StampCertificate | None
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
