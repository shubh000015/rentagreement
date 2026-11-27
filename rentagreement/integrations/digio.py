"""Digio adapter: e-stamped document upload, Aadhaar eSign, status, download, webhooks."""

from __future__ import annotations

import base64
import hashlib
import hmac
from datetime import UTC, datetime
from typing import Any

from rentagreement.errors import ProviderError
from rentagreement.integrations.http import ProviderHttp
from rentagreement.integrations.types import (
    SignatureSession,
    SignatureStatus,
    Signer,
    SignerState,
    SignStatus,
    StampPlan,
)

_DOC_STATUS: dict[str, SignStatus] = {
    "requested": "pending",
    "completed": "completed",
    "expired": "expired",
    "cancelled": "cancelled",
    "failed": "failed",
}


class DigioESignProvider:
    """Digio Aadhaar eSign (+ optional e-stamp attachment) via the v2 document API.

    Docs: https://documentation.digio.in  (uploadpdf, document details, download).
    Auth: HTTP Basic client_id:client_secret.
    Digio sends signing links to signers itself (`send_sign_link`) and reports progress by
    webhook, backed up by the status poller, so `redirect_url` is not used.
    """

    name = "digio"

    def __init__(self, base_url: str, client_id: str, client_secret: str, expiry_days: int) -> None:
        self._http = ProviderHttp("digio", base_url, auth=(client_id, client_secret), timeout_s=60.0)
        self._expiry_days = expiry_days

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
        body: dict[str, Any] = {
            "file_name": filename,
            "file_data": base64.b64encode(pdf).decode(),
            "signers": [
                {
                    "identifier": s.mobile,
                    "name": s.name,
                    "reason": f"{s.role.title()} — rent agreement {reference}",
                    "sign_type": "aadhaar",
                }
                for s in signers
            ],
            "expire_in_days": self._expiry_days,
            "display_on_page": "all",
            "notify_signers": True,
            "send_sign_link": True,
        }
        if stamp is not None and stamp.digio_tags:
            body["estamp_request"] = {
                "tags": stamp.digio_tags,
                "note_content": f"Rent agreement {reference}",
                "note_on_page": "first",
            }
        data = self._http.request("POST", "/v2/client/document/uploadpdf", idempotent=False, json=body).json()
        if "id" not in data:
            raise ProviderError("digio", f"unexpected create response: {str(data)[:300]}")
        return SignatureSession(
            provider="digio",
            request_id=data["id"],
            status="pending",
            signers=[
                SignerState(role=s.role, name=s.name, identifier=s.masked, status="requested")
                for s in signers
            ],
            created_at=datetime.now(UTC),
        )

    def get_status(self, request_id: str, signers: list[SignerState]) -> SignatureStatus:
        data = self._http.request("GET", f"/v2/client/document/{request_id}", idempotent=True).json()
        raw = str(data.get("agreement_status", "requested")).lower()
        # Digio returns signing parties in the order they were submitted; two signers may share
        # the last digits of a mobile number, so match by position rather than identifier.
        parties = data.get("signing_parties") or []
        updated = [
            s.model_copy(update={"status": parties[i].get("status", s.status)}) if i < len(parties) else s
            for i, s in enumerate(signers)
        ]
        estamps = data.get("attached_estamp_details") or {}
        return SignatureStatus(
            status=_DOC_STATUS.get(raw, "pending"),
            signers=updated,
            estamp_certificates=[str(v) for v in estamps.values()] if isinstance(estamps, dict) else [],
            raw_status=raw,
        )

    def download_signed(self, request_id: str) -> bytes:
        resp = self._http.request(
            "GET",
            "/v2/client/document/download",
            idempotent=True,
            params={"document_id": request_id},
        )
        if not resp.content.startswith(b"%PDF"):
            raise ProviderError("digio", "download did not return a PDF", retryable=True)
        return resp.content


def verify_digio_webhook(body: bytes, signature: str | None, secret: str) -> bool:
    """HMAC-SHA256 of the raw body with the webhook secret configured in the Digio dashboard."""
    if not secret or not signature:  # an empty key would make any HMAC forgeable
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected.encode(), signature.strip().lower().encode())
