"""Demo e-stamping and Aadhaar eSign providers.

Active automatically while no provider credentials are configured, so the complete workflow
(stamp -> sign -> signed PDF) can be demonstrated before contracts with Digio/Setu are in place.
Every artefact is watermarked SPECIMEN and carries a not-legally-valid disclaimer. Adding the
real credentials to `.env` switches the same workflow to live providers with no code change.
"""

from __future__ import annotations

import json
import re
import secrets
import threading
from datetime import UTC, datetime
from decimal import ROUND_CEILING
from typing import Any

from rentagreement.domain.clock import IST, format_ist
from rentagreement.domain.money import format_inr, rupees_in_words
from rentagreement.drafting.pdf import PdfRenderer, concat_pdfs
from rentagreement.drafting.renderer import AgreementRenderer
from rentagreement.errors import ComplianceError, NotFoundError, ProviderError
from rentagreement.integrations.types import (
    SignatureSession,
    SignatureStatus,
    Signer,
    SignerState,
    StampCertificate,
    StampContext,
    StampPlan,
)
from rentagreement.stamp_duty.engine import StampDutyQuote
from rentagreement.states.schema import StateConfig
from rentagreement.storage import DocumentStore

WATERMARK = "SPECIMEN"
DISCLAIMER = (
    "SPECIMEN generated in demo mode — not a government e-stamp or a legally valid signature. "
    "Configure provider credentials to execute real agreements."
)
_OTP = re.compile(r"^\d{6}$")
# Providers are built per request, so the lock that serialises concurrent signers is module-level.
_SIGN_LOCK = threading.Lock()


class DemoStampingProvider:
    """Issues a specimen e-stamp certificate for the exact duty, laid out like a SHCIL one."""

    name = "demo"

    def __init__(self, renderer: AgreementRenderer, pdf: PdfRenderer, store: DocumentStore) -> None:
        self._renderer = renderer
        self._pdf = pdf
        self._store = store

    def prepare(
        self,
        *,
        quote: StampDutyQuote,
        cfg: StateConfig,
        certificate: StampCertificate | None,
        context: StampContext,
    ) -> StampPlan:
        now = datetime.now(UTC)
        number = f"DEMO-{cfg.code}{now:%Y%m%d}{secrets.token_hex(4).upper()}"
        amount = quote.stamp_duty.to_integral_value(rounding=ROUND_CEILING)
        html = self._renderer.render_page(
            "estamp_certificate.html.j2",
            watermark=WATERMARK,
            issuer=f"Demo e-Stamp Service · Government of {cfg.name.en} (specimen)",
            number=number,
            issued_at=format_ist(now),
            reference=context.reference,
            state_name=cfg.name.en,
            article=f"{quote.article} — {cfg.terminology.document_title.en}",
            property_description=context.property_description,
            consideration=format_inr(context.consideration),
            first_party=context.first_party,
            second_party=context.second_party,
            duty_paid_by=context.duty_paid_by,
            amount=format_inr(amount),
            amount_words=rupees_in_words(amount),
            disclaimer=DISCLAIMER,
        )
        path, digest = self._store.put(context.agreement_id, "estamp_certificate.pdf", self._pdf(html))
        return StampPlan(
            provider="demo",
            state_code=cfg.code,
            required_duty=quote.stamp_duty,
            papers=[int(amount)],
            face_value=amount,
            certificate=StampCertificate(
                number=number,
                amount=amount,
                state_code=cfg.code,
                issued_on=now.astimezone(IST).date(),
                first_party=context.first_party,
                pdf_path=path,
                sha256=digest,
            ),
            certificate_numbers=[number],
        )


class DemoESignProvider:
    """Simulated Aadhaar eSign: each signer gets a link to a hosted OTP page (any 6 digits).

    State lives in the document store, so sessions survive restarts like a real provider's.
    """

    name = "demo"

    def __init__(
        self, renderer: AgreementRenderer, pdf: PdfRenderer, store: DocumentStore, public_base_url: str
    ) -> None:
        self._renderer = renderer
        self._pdf = pdf
        self._store = store
        self._base = public_base_url.rstrip("/")

    # --- ESignProvider protocol ----------------------------------------------------------
    def create_request(
        self,
        *,
        pdf: bytes,
        filename: str,
        signers: list[Signer],
        reference: str,
        stamp: StampPlan | None,
        redirect_url: str,
    ) -> SignatureSession:
        request_id = f"DEMO-{secrets.token_hex(6).upper()}"
        _, digest = self._store.put(self._folder(request_id), "document.pdf", pdf)
        states = [
            SignerState(
                role=s.role,
                name=s.name,
                identifier=s.masked,
                sign_url=f"{self._base}/demo/esign/{request_id}/{i}",
            )
            for i, s in enumerate(signers)
        ]
        self._save(
            request_id,
            {
                "reference": reference,
                "redirect_url": redirect_url,
                "document_sha256": digest,
                "signers": [s.model_dump(mode="json") for s in states],
            },
        )
        return SignatureSession(
            provider="demo", request_id=request_id, signers=states, created_at=datetime.now(UTC)
        )

    def get_status(self, request_id: str, signers: list[SignerState]) -> SignatureStatus:
        remote = [SignerState.model_validate(s) for s in self._load(request_id)["signers"]]
        done = all(s.status == "signed" for s in remote)
        return SignatureStatus(
            status="completed" if done else "pending",
            signers=remote,
            raw_status="completed" if done else "requested",
        )

    def download_signed(self, request_id: str) -> bytes:
        data = self._load(request_id)
        signers = [SignerState.model_validate(s) for s in data["signers"]]
        if not all(s.signed_at for s in signers):
            raise ProviderError("demo", "document is not fully signed yet", retryable=True)
        html = self._renderer.render_page(
            "signature_certificate.html.j2",
            watermark=WATERMARK,
            issuer="Demo eSign Service Provider (specimen)",
            reference=data["reference"],
            request_id=request_id,
            completed_at=format_ist(max(s.signed_at for s in signers if s.signed_at)),
            document_sha256=data["document_sha256"],
            signers=[
                {**s.model_dump(), "signed_at": format_ist(s.signed_at)} for s in signers if s.signed_at
            ],
            disclaimer=DISCLAIMER,
        )
        document = self._store.get(f"{self._folder(request_id)}/document.pdf")
        return concat_pdfs(document, self._pdf(html))

    # --- hosted signing page -------------------------------------------------------------
    def signer(self, request_id: str, index: int) -> tuple[dict[str, Any], SignerState]:
        data = self._load(request_id)
        if not 0 <= index < len(data["signers"]):
            raise NotFoundError(f"signer {index} not found on {request_id}")
        return data, SignerState.model_validate(data["signers"][index])

    def document(self, request_id: str) -> bytes:
        return self._store.get(f"{self._folder(request_id)}/document.pdf")

    def sign(self, request_id: str, index: int, otp: str) -> str:
        """Record a signature for one signer; returns the provider redirect URL."""
        if not _OTP.match(otp):
            raise ComplianceError("Enter the 6-digit OTP")
        with _SIGN_LOCK:
            data, signer = self.signer(request_id, index)
            if signer.status != "signed":
                data["signers"][index] = signer.model_copy(
                    update={"status": "signed", "signed_at": datetime.now(UTC)}
                ).model_dump(mode="json")
                self._save(request_id, data)
        return str(data["redirect_url"])

    # --- persistence ---------------------------------------------------------------------
    @staticmethod
    def _folder(request_id: str) -> str:
        return f"demo-esign-{request_id}"

    def _save(self, request_id: str, data: dict[str, Any]) -> None:
        self._store.put(self._folder(request_id), "state.json", json.dumps(data, default=str).encode())

    def _load(self, request_id: str) -> dict[str, Any]:
        try:
            return json.loads(self._store.get(f"{self._folder(request_id)}/state.json"))  # type: ignore[no-any-return]
        except (FileNotFoundError, ValueError) as exc:
            raise NotFoundError(f"unknown signature request {request_id}") from exc
