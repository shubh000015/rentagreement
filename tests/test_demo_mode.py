"""Demo mode: the full workflow runs without credentials, and credentials alone switch it live."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from rentagreement.config import REPO_ROOT, Settings
from rentagreement.drafting.pdf import page_count
from rentagreement.errors import ComplianceError
from rentagreement.integrations.demo import DemoESignProvider


def _settings(**overrides: Any) -> Settings:
    return Settings(_env_file=None, legal_dir=REPO_ROOT / "legal", **overrides)  # type: ignore[call-arg]


@pytest.mark.parametrize(
    ("env", "stamping", "esign", "live"),
    [
        ({}, "demo", "demo", False),
        ({"digio_client_id": "id", "digio_client_secret": "s"}, "digio", "digio", True),
        (
            {"setu_client_id": "id", "setu_client_secret": "s", "setu_product_instance_id": "p"},
            "certificate",
            "setu",
            True,
        ),
        ({"stamping_provider": "certificate", "esign_provider": "demo"}, "certificate", "demo", False),
        # A specimen stamp never triggers paid signatures, even when Digio keys are present.
        (
            {"stamping_provider": "demo", "digio_client_id": "id", "digio_client_secret": "s"},
            "demo",
            "demo",
            False,
        ),
        ({"digio_client_id": "id", "digio_client_secret": ""}, "demo", "demo", False),  # `KEY=` is unset
    ],
)
def test_providers_resolve_from_credentials(
    env: dict[str, str], stamping: str, esign: str, live: bool
) -> None:
    s = _settings(**env)
    assert (s.effective_stamping, s.effective_esign, s.live) == (stamping, esign, live)


def test_digio_stamps_require_digio_esign() -> None:
    with pytest.raises(ValidationError, match="Digio e-stamping requires Digio eSign"):
        _settings(stamping_provider="digio", esign_provider="setu")


def test_demo_flow_end_to_end(make_supervisor: Any, request_payload: dict[str, Any]) -> None:
    sup = make_supervisor(demo=True)
    agreement_id = sup.start(request_payload)["agreement_id"]
    state = sup.approve_payment(agreement_id, "ops", acknowledge_review=False)
    assert state["stage"] == "awaiting_signatures", state.get("last_error")

    stamp = state["stamp"]
    assert stamp["provider"] == "demo"
    assert stamp["face_value"] == "6160"
    assert stamp["certificate_numbers"][0].startswith("DEMO-DL")
    rendered = sup.s.pdf.html
    assert any("e-Stamp Certificate" in h and "SPECIMEN" in h for h in rendered)
    assert any('class="watermark">SPECIMEN' in h for h in rendered)  # execution copy is marked too

    provider = sup.s.esign()
    assert isinstance(provider, DemoESignProvider)
    session = state["signature"]
    assert all("/demo/esign/" in s["sign_url"] for s in session["signers"])

    request_id = session["request_id"]
    with pytest.raises(ComplianceError):
        provider.sign(request_id, 0, "12ab")
    redirect = provider.sign(request_id, 0, "123456")
    assert redirect.endswith(f"/esign/callback/demo?agreement_id={agreement_id}")
    assert sup.refresh(agreement_id)["stage"] == "awaiting_signatures"  # tenant has not signed

    provider.sign(request_id, 1, "654321")
    state = sup.refresh(agreement_id)
    assert state["stage"] == "completed"
    # e-stamp certificate + agreement + appended signature certificate (FakePdf renders 3 pages each)
    signed = sup.s.store.get(state["signed_doc"]["path"])
    assert page_count(signed) == state["execution_doc"]["pages"] + 3
    assert all(s["status"] == "signed" and s["signed_at"] for s in state["signature"]["signers"])
    assert sup.s.repo.verify_chain(agreement_id)
