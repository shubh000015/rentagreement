"""Setu adapter: Aadhaar eSign on an uploaded PDF (document, signature, download)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx

from rentagreement.drafting.pdf import page_count
from rentagreement.errors import ConfigurationError, ProviderError
from rentagreement.integrations.http import ProviderHttp
from rentagreement.integrations.types import (
    SignatureSession,
    SignatureStatus,
    Signer,
    SignerState,
    SignStatus,
    StampPlan,
)

_POSITIONS = ("bottom-left", "bottom-right")


_STATUS: dict[str, SignStatus] = {
    **dict.fromkeys(("sign_complete", "completed", "signed", "success"), "completed"),
    **dict.fromkeys(("sign_expired", "expired"), "expired"),
    **dict.fromkeys(("sign_failed", "failed", "error"), "failed"),
    **dict.fromkeys(("sign_cancelled", "cancelled", "canceled", "deleted"), "cancelled"),
}


def _normalise(raw: str) -> SignStatus:
    """Exact matches only: e.g. "incomplete" must stay pending, not read as completed."""
    return _STATUS.get(raw.lower(), "pending")


class SetuESignProvider:
    """Setu Aadhaar eSign. Docs: https://docs.setu.co/data/esign/quickstart

    Flow: POST /api/documents (multipart) -> POST /api/signature -> GET /api/signature/{id}
    -> GET /api/signature/{id}/download/. Signing links are returned per signer.
    """

    name = "setu"

    def __init__(self, base_url: str, client_id: str, client_secret: str, product_instance_id: str) -> None:
        self._http = ProviderHttp(
            "setu",
            base_url,
            headers={
                "x-client-id": client_id,
                "x-client-secret": client_secret,
                "x-product-instance-id": product_instance_id,
            },
            timeout_s=60.0,
        )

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
        if stamp is not None and stamp.digio_tags:
            raise ConfigurationError("Setu cannot attach Digio e-stamp tags")
        if len(signers) > len(_POSITIONS):
            raise ConfigurationError(
                "Setu fixed-position signing supports 2 signers per page; use ESIGN_PROVIDER=digio "
                "for agreements with more parties"
            )
        pages = page_count(pdf)
        # Signers initial every page except an annexed stamp certificate. SHCIL e-stamp
        # certificates are single-page, so when one is annexed it is page 1.
        first = 2 if stamp is not None and stamp.certificate is not None else 1
        on_pages = [str(p) for p in range(first, pages + 1)]

        doc = self._http.request(
            "POST",
            "/api/documents",
            idempotent=True,  # an orphaned upload costs nothing; the signature request is the charge
            data={"name": filename},
            files={"document": (filename, pdf, "application/pdf")},
        ).json()
        if "id" not in doc:
            raise ProviderError("setu", f"unexpected upload response: {str(doc)[:300]}", retryable=True)
        body: dict[str, Any] = {
            "documentId": doc["id"],
            "redirectUrl": redirect_url,
            "reason": f"Rent agreement {reference}",
            "signers": [
                {
                    "identifier": s.mobile,
                    "displayName": s.name,
                    **({"birthYear": str(s.birth_year)} if s.birth_year else {}),
                    "signature": {
                        "onPages": on_pages,
                        "position": _POSITIONS[i],
                        "height": 60,
                        "width": 180,
                    },
                }
                for i, s in enumerate(signers)
            ],
        }
        data = self._http.request("POST", "/api/signature", idempotent=False, json=body).json()
        remote = data.get("signers", [])
        states = []
        for i, s in enumerate(signers):
            r = remote[i] if i < len(remote) else {}
            states.append(
                SignerState(
                    role=s.role,
                    name=s.name,
                    identifier=s.masked,
                    status=str(r.get("status", "pending")),
                    sign_url=r.get("url"),
                )
            )
        return SignatureSession(
            provider="setu",
            request_id=data["id"],
            status=_normalise(str(data.get("status", "pending"))),
            signers=states,
            created_at=datetime.now(UTC),
        )

    def get_status(self, request_id: str, signers: list[SignerState]) -> SignatureStatus:
        data = self._http.request("GET", f"/api/signature/{request_id}", idempotent=True).json()
        remote = data.get("signers", [])
        updated = [
            s.model_copy(update={"status": str(remote[i].get("status", s.status))}) if i < len(remote) else s
            for i, s in enumerate(signers)
        ]
        raw = str(data.get("status", "pending"))
        return SignatureStatus(status=_normalise(raw), signers=updated, raw_status=raw)

    def download_signed(self, request_id: str) -> bytes:
        meta = self._http.request("GET", f"/api/signature/{request_id}/download/", idempotent=True).json()
        url = meta.get("downloadUrl")
        if not url:
            raise ProviderError("setu", "download URL not available yet", retryable=True)
        try:
            resp = httpx.get(url, timeout=60.0, follow_redirects=True)
        except httpx.HTTPError as exc:
            raise ProviderError("setu", f"signed PDF download failed: {exc}", retryable=True) from exc
        if resp.status_code != 200 or not resp.content.startswith(b"%PDF"):
            raise ProviderError("setu", f"signed PDF download failed ({resp.status_code})", retryable=True)
        return resp.content
