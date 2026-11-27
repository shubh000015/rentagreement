from __future__ import annotations

from typing import Any

from rentagreement.agents.deps import Services
from rentagreement.agents.state import AgreementState, Stage
from rentagreement.domain.models import AgreementRequest
from rentagreement.errors import ComplianceError
from rentagreement.integrations.types import StampCertificate
from rentagreement.stamp_duty import StampDutyQuote


class StampingAgent:
    """Turns the computed duty into a concrete, verifiable stamp plan.

    digio:       selects the cheapest combination of pre-procured state e-stamp papers; they are
                 consumed atomically when the sign request is created (no orphaned stamps).
    certificate: verifies an uploaded SHCIL/state e-stamp certificate against the exact duty.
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
        plan = self.s.stamping().prepare(quote=quote, cfg=cfg, certificate=certificate)
        return {"stage": Stage.STAMPED, "stamp": plan.model_dump(mode="json")}
