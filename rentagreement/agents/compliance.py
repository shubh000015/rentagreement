"""ComplianceAgent: stamp duty and statutory checks, computed purely from code and state YAML."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from rentagreement.agents.deps import Services
from rentagreement.agents.state import AgreementState, Stage
from rentagreement.domain.models import AgreementRequest
from rentagreement.domain.money import format_inr
from rentagreement.errors import ComplianceError
from rentagreement.stamp_duty import calculate_stamp_duty

# Income-tax Act: s.269ST bars cash receipts of ₹2 lakh+; s.194-IB requires TDS on rent > ₹50,000/month.
_CASH_LIMIT = Decimal(200_000)
_TDS_194IB_THRESHOLD = Decimal(50_000)


def assess(req: AgreementRequest, services: Services) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return (stamp duty quote, {"blocking": [...], "warnings": [...]}). Shared with `/quote`."""
    cfg = services.registry.get(req.property.state_code)
    quote = calculate_stamp_duty(req.terms, req.property, cfg)
    blocking: list[str] = []
    warnings = list(quote.warnings)

    if cfg.max_deposit_months is not None:
        cap = req.terms.monthly_rent * cfg.max_deposit_months
        if req.terms.security_deposit > cap:
            blocking.append(
                f"{cfg.name.en} caps the residential security deposit at {cfg.max_deposit_months} "
                f"months' rent ({format_inr(cap)}); requested {format_inr(req.terms.security_deposit)}."
            )
    peak_rent = max(req.terms.rent_schedule())  # escalation can cross a threshold mid-term
    if req.terms.payment_mode.value == "cash" and peak_rent >= _CASH_LIMIT:
        blocking.append("Cash receipts of ₹2,00,000 or more are prohibited (Income-tax Act s.269ST).")
    if peak_rent > _TDS_194IB_THRESHOLD:
        warnings.append(
            "Rent exceeds ₹50,000/month: an individual/HUF tenant must deduct TDS under s.194-IB."
        )
    if cfg.police_verification_required:
        warnings.append(
            f"Tenant police verification is mandatory in {cfg.name.en}; "
            "skipping it is an offence for the landlord."
        )

    return quote.model_dump(mode="json"), {"blocking": blocking, "warnings": warnings}


class ComplianceAgent:
    """Blocks agreements that cannot lawfully proceed; records advisories otherwise."""

    name = "compliance"

    def __init__(self, services: Services) -> None:
        self.s = services

    def __call__(self, state: AgreementState) -> dict[str, Any]:
        req = AgreementRequest.model_validate(state["request"])
        quote, compliance = assess(req, self.s)
        if compliance["blocking"]:
            raise ComplianceError(" ".join(compliance["blocking"]))
        return {"stage": Stage.ASSESSED, "quote": quote, "compliance": compliance}
