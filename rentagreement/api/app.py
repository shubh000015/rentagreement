"""HTTP API.

Drafting endpoints (`/quote`, `/agreements`, documents) cost nothing per agreement beyond an
occasional LLM call for an unusual custom clause. Execution
endpoints (`/approve` onwards) spend real money on stamp duty and eSign, so they sit behind an
explicit human approval. In demo mode the same endpoints drive the specimen providers.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date
from typing import Annotated, Any

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import ValidationError

from rentagreement import __version__
from rentagreement.agents import AgreementSupervisor, Stage
from rentagreement.agents.compliance import assess
from rentagreement.api.pages import demo_sign_page, signed_landing_page
from rentagreement.api.schemas import AgreementView, ApprovePaymentBody, CertificateMeta, ReconcileBody
from rentagreement.bootstrap import build_supervisor
from rentagreement.config import Settings, get_settings
from rentagreement.domain.models import AgreementRequest
from rentagreement.errors import (
    ComplianceError,
    ConfigurationError,
    IntakeError,
    NotFoundError,
    ProviderError,
    RentAgreementError,
)
from rentagreement.integrations.demo import DemoESignProvider
from rentagreement.integrations.digio import verify_digio_webhook
from rentagreement.logging_setup import configure_logging

log = logging.getLogger(__name__)


async def _poll_signatures(supervisor: AgreementSupervisor, interval_s: int) -> None:
    """Safety net for missed webhooks/redirects: poll open signature requests."""
    while True:
        await asyncio.sleep(interval_s)
        try:
            open_requests = await run_in_threadpool(
                supervisor.s.repo.find_by_stage, Stage.AWAITING_SIGNATURES
            )
        except Exception:
            log.exception("signature poll could not list open requests")
            continue
        for rec in open_requests:
            try:
                await run_in_threadpool(supervisor.refresh, rec.id)
            except Exception:
                log.exception("signature poll failed", extra={"agreement_id": rec.id})


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)
    supervisor = build_supervisor(settings)
    app.state.settings = settings
    app.state.supervisor = supervisor
    poller = (
        asyncio.create_task(_poll_signatures(supervisor, settings.esign_poll_interval_s))
        if settings.esign_poll_interval_s
        else None
    )
    log.info(
        "api ready",
        extra={
            "version": __version__,
            "mode": "live" if settings.live else "demo",
            "stamping": settings.effective_stamping,
            "esign": settings.effective_esign,
            "states": supervisor.s.registry.codes(),
        },
    )
    unverified = [c.code for c in supervisor.s.registry.all() if c.verified_on is None]
    if unverified:
        log.warning("state duty rules awaiting legal sign-off", extra={"states": unverified})
    if settings.live and not settings.api_key:
        log.warning("live providers are configured but API_KEY is empty; the API is unauthenticated")
    yield
    if poller:
        poller.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await poller


app = FastAPI(
    title="Rent Agreement Agent API",
    version=__version__,
    lifespan=lifespan,
    description="Drafting, e-stamping and Aadhaar eSign for Indian residential rent agreements.",
)


def supervisor_dep(request: Request) -> AgreementSupervisor:
    return request.app.state.supervisor  # type: ignore[no-any-return]


def settings_dep(request: Request) -> Settings:
    return request.app.state.settings  # type: ignore[no-any-return]


def require_api_key(
    settings: Annotated[Settings, Depends(settings_dep)],
    x_api_key: Annotated[str | None, Header()] = None,
) -> None:
    if settings.api_key and not hmac.compare_digest(
        (x_api_key or "").encode(), settings.api_key.get_secret_value().encode()
    ):
        raise HTTPException(401, "invalid or missing X-API-Key")


Sup = Annotated[AgreementSupervisor, Depends(supervisor_dep)]
Auth = Depends(require_api_key)


@app.exception_handler(RentAgreementError)
async def _domain_error(_: Request, exc: RentAgreementError) -> JSONResponse:
    match exc:
        case NotFoundError():
            status = 404
        case IntakeError() | ComplianceError():
            status = 422
        case ConfigurationError():
            status = 503
        case _:
            status = 502
    detail = str(exc)
    if isinstance(exc, ProviderError):
        # Provider messages can echo raw response bodies; keep them in the logs only.
        log.warning("provider error", extra={"provider": exc.provider, "detail": detail})
        detail = f"The {exc.provider} service could not complete the request. Please try again shortly."
    return JSONResponse({"error": type(exc).__name__, "detail": detail}, status_code=status)


def _view(sup: AgreementSupervisor, agreement_id: str) -> AgreementView:
    rec = sup.s.repo.get(agreement_id)
    if rec is None:
        raise HTTPException(404, "agreement not found")
    return AgreementView.from_state(rec.state, rec.status, rec.updated_at)


# --- drafting ---------------------------------------------------------------------------
@app.get("/health")
def health(sup: Sup) -> dict[str, Any]:
    settings = sup.s.settings
    return {
        "status": "ok",
        "version": __version__,
        "mode": "live" if settings.live else "demo",
        "agreements": sup.s.repo.count(),
        "stamping_provider": settings.effective_stamping,
        "esign_provider": settings.effective_esign,
        "llm_providers": [p.name for p in sup.s.llm.providers],
    }


@app.get("/states", dependencies=[Auth])
def states(sup: Sup) -> list[dict[str, Any]]:
    return [
        {
            "code": c.code,
            "name": c.name.model_dump(),
            "document_title": c.terminology.document_title.model_dump(),
            "rules_version": c.rules_version,
            "verified": c.verified_on is not None,
            "registration_mandatory": c.registration.mandatory,
            "max_deposit_months": c.max_deposit_months,
        }
        for c in sup.s.registry.all()
    ]


@app.post("/quote", dependencies=[Auth])
def quote(body: dict[str, Any], sup: Sup) -> dict[str, Any]:
    """Instant stamp-duty + compliance preview. Pure code, no persistence, no LLM."""
    try:
        req = AgreementRequest.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(422, exc.errors(include_url=False, include_context=False)) from exc
    q, compliance = assess(req, sup.s)
    return {"quote": q, "compliance": compliance}


@app.post("/agreements", dependencies=[Auth], status_code=201)
async def create_agreement(body: dict[str, Any], sup: Sup) -> AgreementView:
    try:
        AgreementRequest.model_validate(body)  # fail fast before anything is persisted
    except ValidationError as exc:
        raise HTTPException(422, exc.errors(include_url=False, include_context=False)) from exc
    state = await run_in_threadpool(sup.start, body)
    return _view(sup, state["agreement_id"])


@app.get("/agreements", dependencies=[Auth])
def list_agreements(sup: Sup) -> list[dict[str, Any]]:
    return [
        {
            "id": r.id,
            "reference": r.reference,
            "state": r.state_code,
            "stage": r.stage,
            "status": r.status,
            "updated_at": r.updated_at,
        }
        for r in sup.s.repo.list_recent()
    ]


@app.get("/agreements/{agreement_id}", dependencies=[Auth])
def get_agreement(agreement_id: str, sup: Sup) -> AgreementView:
    return _view(sup, agreement_id)


@app.get("/agreements/{agreement_id}/documents/{kind}", dependencies=[Auth])
def get_document(agreement_id: str, kind: str, sup: Sup) -> FileResponse:
    key = {"draft": "draft", "execution": "execution_doc", "signed": "signed_doc"}.get(kind)
    rec = sup.s.repo.get(agreement_id)
    if key is None or rec is None or not rec.state.get(key):
        raise HTTPException(404, "document not available")
    ref = rec.state[key]["document"] if kind == "draft" else rec.state[key]
    return FileResponse(
        sup.s.store.path(ref["path"]),
        media_type="application/pdf",
        filename=f"{rec.reference}-{kind}.pdf",
        headers={"X-Content-SHA256": ref["sha256"]},
    )


@app.get("/agreements/{agreement_id}/preview", dependencies=[Auth], response_class=HTMLResponse)
def preview(agreement_id: str, sup: Sup) -> HTMLResponse:
    """The draft as HTML, for inline display (same source as the draft PDF)."""
    try:
        return HTMLResponse(sup.s.store.get(f"{agreement_id}/draft.html").decode())
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(404, "preview not available") from exc


@app.get("/agreements/{agreement_id}/audit", dependencies=[Auth])
def audit(agreement_id: str, sup: Sup) -> dict[str, Any]:
    _view(sup, agreement_id)  # 404 for unknown ids rather than an empty, "valid" chain
    events = sup.s.repo.audit_trail(agreement_id)
    return {
        "chain_valid": sup.s.repo.verify_chain(agreement_id),
        "events": [
            {"seq": e.seq, "ts": e.ts, "actor": e.actor, "event": e.event, "data": e.data, "hash": e.hash}
            for e in events
        ],
    }


@app.post("/agreements/{agreement_id}/retry", dependencies=[Auth])
async def retry(agreement_id: str, sup: Sup) -> AgreementView:
    await run_in_threadpool(sup.retry, agreement_id)
    return _view(sup, agreement_id)


# --- execution (stamp duty + eSign) -----------------------------------------------------
@app.post("/agreements/{agreement_id}/certificate", dependencies=[Auth])
async def upload_certificate(
    agreement_id: str,
    sup: Sup,
    number: Annotated[str, Form()],
    amount: Annotated[str, Form()],
    issued_on: Annotated[date, Form()],
    file: Annotated[UploadFile, File()],
) -> AgreementView:
    try:
        meta = CertificateMeta.model_validate(
            {"number": number.strip().upper(), "amount": amount, "issued_on": issued_on}
        )
    except ValidationError as exc:
        raise HTTPException(422, exc.errors(include_url=False, include_context=False)) from exc
    data = await file.read()
    if not data.startswith(b"%PDF") or len(data) > 5_000_000:
        raise HTTPException(422, "certificate must be a PDF under 5 MB")
    state = sup.load(agreement_id)
    if state["stage"] not in (Stage.ASSESSED, Stage.DRAFTED):
        raise ComplianceError("Certificates can only be attached before stamping")
    # Content-addressed, so a replacement never overwrites the file an earlier audit entry hashed.
    name = f"estamp_certificate-{hashlib.sha256(data).hexdigest()[:16]}.pdf"
    path, digest = sup.s.store.put(agreement_id, name, data)
    await run_in_threadpool(
        sup.attach_certificate,
        agreement_id,
        {
            **meta.model_dump(mode="json"),
            "state_code": state["request"]["property"]["state_code"],
            "pdf_path": path,
            "sha256": digest,
        },
    )
    return _view(sup, agreement_id)


@app.post("/agreements/{agreement_id}/approve", dependencies=[Auth])
async def approve(agreement_id: str, body: ApprovePaymentBody, sup: Sup) -> AgreementView:
    """Human gate: authorises spending real money on stamp duty and eSign."""
    await run_in_threadpool(sup.approve_payment, agreement_id, body.approved_by, body.acknowledge_review)
    return _view(sup, agreement_id)


@app.post("/agreements/{agreement_id}/reconcile", dependencies=[Auth])
async def reconcile(agreement_id: str, body: ReconcileBody, sup: Sup) -> AgreementView:
    """Resolve an ambiguous eSign creation after checking the provider dashboard."""
    await run_in_threadpool(sup.reconcile, agreement_id, body.provider_request_id, body.operator)
    return _view(sup, agreement_id)


@app.post("/agreements/{agreement_id}/refresh", dependencies=[Auth])
async def refresh(agreement_id: str, sup: Sup) -> AgreementView:
    await run_in_threadpool(sup.refresh, agreement_id)
    return _view(sup, agreement_id)


@app.get("/esign/callback/{provider}", response_class=HTMLResponse)
async def esign_callback(provider: str, agreement_id: str, sup: Sup) -> str:
    """Browser redirect target after a signer finishes the ESP flow."""
    rec = sup.s.repo.get(agreement_id)
    # Public endpoint: it may only poll signature status, never re-run other failed steps.
    if rec is not None and rec.stage == Stage.AWAITING_SIGNATURES:
        try:
            await run_in_threadpool(sup.refresh, agreement_id)
        except RentAgreementError:
            # The signer is done either way; the poller and webhook will catch up.
            log.warning("status refresh after signing failed", extra={"agreement_id": agreement_id})
    return signed_landing_page()


# --- demo eSign (hosted OTP screen; active only while no eSign credentials are set) -------
def _demo_esign(sup: AgreementSupervisor) -> DemoESignProvider:
    provider = sup.s.esign()
    if not isinstance(provider, DemoESignProvider):
        raise HTTPException(404, "demo signing is disabled")
    return provider


def _demo_page(sup: AgreementSupervisor, request_id: str, index: int, error: str | None = None) -> str:
    provider = _demo_esign(sup)
    try:
        data, signer = provider.signer(request_id, index)
    except NotFoundError as exc:
        raise HTTPException(404, "signing link not found") from exc
    return demo_sign_page(
        reference=data["reference"],
        name=signer.name,
        role=signer.role,
        mobile=signer.identifier,
        document_url=f"/demo/esign/{request_id}/document",
        signed=signer.status == "signed",
        error=error,
    )


@app.get("/demo/esign/{request_id}/document")
def demo_document(request_id: str, sup: Sup) -> Response:
    try:
        pdf = _demo_esign(sup).document(request_id)
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(404, "document not found") from exc
    return Response(pdf, media_type="application/pdf")


@app.get("/demo/esign/{request_id}/{index}", response_class=HTMLResponse)
def demo_sign_form(request_id: str, index: int, sup: Sup) -> str:
    return _demo_page(sup, request_id, index)


@app.post("/demo/esign/{request_id}/{index}", response_model=None)
async def demo_sign_submit(
    request_id: str, index: int, sup: Sup, otp: Annotated[str, Form()]
) -> RedirectResponse | HTMLResponse:
    provider = _demo_esign(sup)
    try:
        redirect = await run_in_threadpool(provider.sign, request_id, index, otp.strip())
    except ComplianceError as exc:
        return HTMLResponse(_demo_page(sup, request_id, index, error=str(exc)), status_code=422)
    except NotFoundError as exc:
        raise HTTPException(404, "signing link not found") from exc
    return RedirectResponse(redirect, status_code=303)


@app.post("/webhooks/digio")
async def digio_webhook(request: Request, sup: Sup) -> dict[str, str]:
    settings = sup.s.settings
    raw = await request.body()
    if not settings.digio_webhook_secret:
        raise HTTPException(503, "DIGIO_WEBHOOK_SECRET not configured")
    signature = request.headers.get("x-digio-checksum")
    if not verify_digio_webhook(raw, signature, settings.digio_webhook_secret.get_secret_value()):
        raise HTTPException(401, "bad signature")
    try:
        payload = json.loads(raw)
    except ValueError as exc:
        raise HTTPException(400, "body is not JSON") from exc
    if not isinstance(payload, dict):
        raise HTTPException(400, "body must be a JSON object")
    doc_id = ((payload.get("payload") or {}).get("document") or {}).get("id") or payload.get("id")
    rec = sup.s.repo.find_by_provider_ref(str(doc_id)) if doc_id else None
    if rec:
        sup.s.repo.audit(
            rec.id,
            "digio",
            "webhook",
            {"event": payload.get("event"), "body_sha256": hashlib.sha256(raw).hexdigest()},
        )
        await run_in_threadpool(sup.refresh, rec.id)
    return {"status": "accepted"}


@app.get("/metrics/llm", dependencies=[Auth])
def llm_metrics(sup: Sup) -> dict[str, Any]:
    return sup.s.llm.meter.snapshot()
