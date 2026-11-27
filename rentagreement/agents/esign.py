"""Execution agents: open the Aadhaar eSign request, track it, and seal the completed agreement."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from rentagreement.agents.deps import Services
from rentagreement.agents.drafting import DraftResult
from rentagreement.agents.state import AgreementState, Stage
from rentagreement.domain.models import AgreementRequest
from rentagreement.domain.money import format_inr
from rentagreement.drafting import StampNote, concat_pdfs, page_count
from rentagreement.errors import ProviderError, ReconciliationRequired
from rentagreement.integrations.types import (
    SignatureSession,
    Signer,
    SignerState,
    StampPlan,
)
from rentagreement.stamp_duty import StampDutyQuote

Checkpoint = Callable[[str, dict[str, Any]], None]  # (agreement_id, state patch) -> persisted
_ENDED = {"expired": "expired", "failed": "rejected", "cancelled": "cancelled"}


def signers_for(req: AgreementRequest) -> list[Signer]:
    return [
        Signer(role="landlord", name=p.full_name, mobile=p.mobile, email=p.email, birth_year=p.birth_year)
        for p in req.landlords
    ] + [
        Signer(role="tenant", name=p.full_name, mobile=p.mobile, email=p.email, birth_year=p.birth_year)
        for p in req.tenants
    ]


class ESignAgent:
    """Renders the execution copy (stamp details embedded; SPECIMEN watermark only in demo mode)
    and opens the Aadhaar eSign request for every landlord and tenant."""

    name = "esign"

    def __init__(self, services: Services, checkpoint: Checkpoint) -> None:
        self.s = services
        self._checkpoint = checkpoint

    def __call__(self, state: AgreementState) -> dict[str, Any]:
        if state.get("signature"):
            return {"stage": Stage.AWAITING_SIGNATURES}  # already created: idempotent no-op
        if state.get("esign_inflight"):
            raise ReconciliationRequired(
                "A previous sign request may have been created at the provider without being "
                "recorded. Check the provider dashboard for reference "
                f"{state['reference']} before retrying, to avoid consuming stamps twice."
            )

        req = AgreementRequest.model_validate(state["request"])
        cfg = self.s.registry.get(req.property.state_code)
        quote = StampDutyQuote.model_validate(state["quote"])
        plan = StampPlan.model_validate(state["stamp"])
        draft = DraftResult.model_validate(state["draft"])

        note = StampNote(
            duty=format_inr(quote.stamp_duty),
            article=f"{quote.article}, {cfg.name.en}",
            mode_en="has been paid by e-stamp certificate(s) annexed to this Agreement",
            mode_hi="ई-स्टाम्प प्रमाणपत्र द्वारा अदा किया गया है, जो इस करार के साथ संलग्न है",
            certificates=", ".join(plan.certificate_numbers),
        )
        base = self.s.renderer.base_context(req, cfg, registration_required=quote.registration_required)
        provider = self.s.esign()
        html = self.s.renderer.render_html(
            req,
            cfg,
            draft.clauses,
            reference=state["reference"],
            base=base,
            watermark="SPECIMEN" if "demo" in (plan.provider, provider.name) else None,
            stamp=note,
        )
        pdf = self.s.pdf(html)
        if plan.certificate is not None:
            pdf = concat_pdfs(self.s.store.get(plan.certificate.pdf_path), pdf)
        path, digest = self.s.store.put(state["agreement_id"], "execution.pdf", pdf)
        execution_doc = {"path": path, "sha256": digest, "pages": page_count(pdf)}

        # Persist intent *before* the paid call so a crash can never cause a silent duplicate.
        self._checkpoint(state["agreement_id"], {"esign_inflight": True, "execution_doc": execution_doc})
        redirect = (
            f"{self.s.settings.public_base_url.rstrip('/')}/esign/callback/{provider.name}"
            f"?agreement_id={state['agreement_id']}"
        )
        try:
            session = provider.create_request(
                pdf=pdf,
                filename=f"{state['reference']}.pdf",
                signers=signers_for(req),
                reference=state["reference"],
                stamp=plan,
                redirect_url=redirect,
            )
        except Exception as exc:
            maybe_created = not (isinstance(exc, ProviderError) and exc.retryable)
            if not maybe_created:
                self._checkpoint(state["agreement_id"], {"esign_inflight": False})
            exc.state_patch = {"esign_inflight": maybe_created, "execution_doc": execution_doc}  # type: ignore[attr-defined]
            raise
        return {
            "stage": Stage.AWAITING_SIGNATURES,
            "signature": session.model_dump(mode="json"),
            "execution_doc": execution_doc,
            "esign_inflight": False,
        }


class ESignStatusAgent:
    """Polls the provider (also triggered by webhooks/redirects) and downloads the signed PDF."""

    name = "esign_status"

    def __init__(self, services: Services) -> None:
        self.s = services

    def __call__(self, state: AgreementState) -> dict[str, Any]:
        session = SignatureSession.model_validate(state["signature"])
        status = self.s.esign().get_status(session.request_id, session.signers)
        updated = session.model_copy(update={"status": status.status, "signers": status.signers})
        update: dict[str, Any] = {"signature": updated.model_dump(mode="json"), "polled": True}

        if status.estamp_certificates:
            stamp = StampPlan.model_validate(state["stamp"])
            update["stamp"] = stamp.model_copy(
                update={"certificate_numbers": status.estamp_certificates}
            ).model_dump(mode="json")

        if status.status == "completed":
            pdf = self.s.esign().download_signed(session.request_id)
            path, digest = self.s.store.put(state["agreement_id"], "signed.pdf", pdf)
            update["signed_doc"] = {"path": path, "sha256": digest, "pages": page_count(pdf)}
            update["stage"] = Stage.SIGNED
        elif status.status in {"expired", "failed", "cancelled"}:
            update["stage"] = Stage.FAILED
            update["last_error"] = {
                "agent": self.name,
                "message": (
                    f"The signature request was {_ENDED[status.status]} before everyone signed. "
                    "Create a new agreement to collect signatures again."
                ),
                "retryable": False,
                "kind": "SignatureNotCompleted",
            }
        return update


class FinalizeAgent:
    name = "finalize"

    def __init__(self, services: Services) -> None:
        self.s = services

    def __call__(self, state: AgreementState) -> dict[str, Any]:
        signers = [SignerState.model_validate(s) for s in state["signature"]["signers"]]
        self.s.repo.audit(
            state["agreement_id"],
            self.name,
            "executed",
            {
                "draft_sha256": state["draft"]["document"]["sha256"],
                "execution_sha256": state["execution_doc"]["sha256"],
                "signed_sha256": state["signed_doc"]["sha256"],
                "stamp_certificates": state["stamp"].get("certificate_numbers", []),
                "signers": [s.model_dump() for s in signers],
            },
        )
        return {"stage": Stage.COMPLETED}
