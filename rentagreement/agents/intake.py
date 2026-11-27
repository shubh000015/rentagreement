"""IntakeAgent: validates and normalises the request, raising advisories for unusual terms."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from pydantic import ValidationError

from rentagreement.agents.deps import Services
from rentagreement.agents.state import AgreementState, Stage
from rentagreement.domain.clock import today_ist
from rentagreement.domain.models import AgreementRequest
from rentagreement.errors import IntakeError


def _format_validation(exc: ValidationError) -> str:
    return "; ".join(f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in exc.errors()[:10])


class IntakeAgent:
    """Pure validation. No LLM: Pydantic schema + deterministic sanity rules."""

    name = "intake"

    def __init__(self, services: Services) -> None:
        self.s = services

    def __call__(self, state: AgreementState) -> dict[str, Any]:
        try:
            req = AgreementRequest.model_validate(state["request"])
        except ValidationError as exc:
            raise IntakeError(_format_validation(exc)) from exc
        self.s.registry.get(req.property.state_code)  # raises for unsupported states

        landlord_names = {p.full_name.casefold() for p in req.landlords}
        if landlord_names & {p.full_name.casefold() for p in req.tenants}:
            raise IntakeError("The same person cannot be both landlord and tenant")

        warnings: list[str] = []
        today = today_ist()
        if req.terms.start_date < today - timedelta(days=60):
            warnings.append("Start date is more than 60 days in the past; stamp date will post-date it.")
        if req.terms.start_date > today + timedelta(days=180):
            warnings.append("Start date is more than 6 months ahead; e-stamp certificates may age out.")
        months_deposit = req.terms.security_deposit / req.terms.monthly_rent
        if months_deposit > 10:
            warnings.append(f"Deposit equals {months_deposit:.1f} months of rent, which is unusually high.")
        if req.terms.notice_period_months > req.terms.duration_months:
            warnings.append("Notice period is longer than the term.")

        return {
            "stage": Stage.VALIDATED,
            "request": req.model_dump(mode="json"),
            "intake_warnings": warnings,
        }
