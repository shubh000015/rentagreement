"""StampingAgent: turns the computed stamp duty into a concrete, verifiable stamp plan."""

from __future__ import annotations

from typing import Any

from rentagreement.agents.deps import Services
from rentagreement.agents.state import AgreementState, Stage
from rentagreement.domain.models import AgreementRequest
from rentagreement.errors import ComplianceError
from rentagreement.integrations.types import StampCertificate, StampContext
from rentagreement.stamp_duty import StampDutyQuote

_PAID_BY = {"landlord": "First Party (Landlord)", "tenant": "Second Party (Tenant)", "shared": "Both parties"}


class StampingAgent:
    """Runs only after explicit payment approval (human gate).

    digio:       selects the cheapest combination of pre-procured state e-stamp papers; they are
                 consumed atomically when the sign request is created (no orphaned stamps).
    certificate: verifies an uploaded SHCIL/state e-stamp certificate against the exact duty.
    demo:        issues a SPECIMEN certificate so the full flow can be exercised without keys.
    """

    name = "stamping"

    def __init__(self, services: Services) -> None:
        self.s = services

    def __call__(self, state: AgreementState) -> dict[str, Any]:
        if not state.get("payment_approved"):
            raise ComplianceError("Stamping requires explicit payment approval")
        req = AgreementRequest.model_validate(state["request"])
        cfg = self.s.registry.get(req.property.state_code)
        quote = StampDutyQuote.model_validate(state["quote"])
        certificate = (
            StampCertificate.model_validate(state["certificate"]) if state.get("certificate") else None
        )
        context = StampContext(
            agreement_id=state["agreement_id"],
            reference=state["reference"],
            first_party=", ".join(p.full_name for p in req.landlords),
            second_party=", ".join(p.full_name for p in req.tenants),
            property_description=f"{req.property.address}, {req.property.city} - {req.property.pincode}",
            consideration=quote.dutiable_value,
            duty_paid_by=_PAID_BY[req.terms.stamp_duty_paid_by],
        )
        plan = self.s.stamping().prepare(quote=quote, cfg=cfg, certificate=certificate, context=context)
        return {"stage": Stage.STAMPED, "stamp": plan.model_dump(mode="json")}
