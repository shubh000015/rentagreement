"""Request and response models for the HTTP API."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field


class AgreementView(BaseModel):
    id: str
    reference: str
    stage: str
    status: str
    last_error: dict[str, Any] | None
    intake_warnings: list[str] = []
    quote: dict[str, Any] | None = None
    compliance: dict[str, Any] | None = None
    draft_stats: dict[str, Any] | None = None
    review_required: list[dict[str, Any]] = []
    payment_approved: bool = False
    certificate_number: str | None = None
    stamp: dict[str, Any] | None = None
    signature: dict[str, Any] | None = None
    documents: dict[str, str] = {}
    updated_at: datetime | None = None

    @classmethod
    def from_state(
        cls, state: dict[str, Any], status: str, updated_at: datetime | None = None
    ) -> AgreementView:
        draft = state.get("draft") or {}
        flagged = set(draft.get("review_required", []))
        docs = {
            kind: f"/agreements/{state['agreement_id']}/documents/{kind}"
            for kind, key in (("draft", "draft"), ("execution", "execution_doc"), ("signed", "signed_doc"))
            if state.get(key)
        }
        return cls(
            id=state["agreement_id"],
            reference=state["reference"],
            stage=state["stage"],
            status=status,
            last_error=state.get("last_error"),
            intake_warnings=state.get("intake_warnings", []),
            quote=state.get("quote"),
            compliance=state.get("compliance"),
            draft_stats=draft.get("stats"),
            review_required=[
                {
                    "id": c["id"],
                    "title": c["title"]["en"],
                    "body": c["body"]["en"],
                    "note": c.get("review_note"),
                }
                for c in draft.get("clauses", [])
                if c["id"] in flagged
            ],
            payment_approved=bool(state.get("payment_approved")),
            certificate_number=(state.get("certificate") or {}).get("number"),
            stamp=state.get("stamp"),
            signature=state.get("signature"),
            documents=docs,
            updated_at=updated_at,
        )


class ApprovePaymentBody(BaseModel):
    approved_by: str = Field(min_length=2, max_length=120)
    acknowledge_review: bool = False


class ReconcileBody(BaseModel):
    operator: str = Field(min_length=2, max_length=120)
    provider_request_id: str | None = Field(
        default=None, description="Existing request id from the provider dashboard; null if none was created"
    )


class CertificateMeta(BaseModel):
    number: str = Field(pattern=r"^IN-[A-Z]{2}\d{8,20}[A-Z]$")
    amount: Decimal = Field(gt=0)
    issued_on: date
    first_party: str | None = None
