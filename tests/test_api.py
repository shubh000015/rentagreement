"""HTTP layer: status codes, input validation, webhook verification and log redaction."""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from rentagreement.api.app import app
from rentagreement.integrations.setu import _normalise
from rentagreement.logging_setup import redact

WEBHOOK_SECRET = "whsec-test"


@pytest.fixture
def client(make_supervisor: Any) -> Iterator[TestClient]:
    sup = make_supervisor(demo=True)
    sup.s.settings = sup.s.settings.model_copy(update={"digio_webhook_secret": SecretStr(WEBHOOK_SECRET)})
    app.state.supervisor = sup
    app.state.settings = sup.s.settings
    yield TestClient(app)  # no `with`: the lifespan would build services from the environment


def test_unknown_agreement_is_404_everywhere(client: TestClient) -> None:
    for method, path in [
        ("GET", "/agreements/nope"),
        ("GET", "/agreements/nope/audit"),
        ("POST", "/agreements/nope/retry"),
        ("POST", "/agreements/nope/refresh"),
    ]:
        assert client.request(method, path).status_code == 404, path
    resp = client.post("/agreements/nope/approve", json={"approved_by": "ops"})
    assert resp.status_code == 404


def test_certificate_validation_errors_are_422(client: TestClient, request_payload: dict[str, Any]) -> None:
    agreement_id = client.post("/agreements", json=request_payload).json()["id"]
    form = {"number": "not-a-certificate", "amount": "6160", "issued_on": "2026-11-01"}
    resp = client.post(
        f"/agreements/{agreement_id}/certificate",
        data=form,
        files={"file": ("c.pdf", b"%PDF-1.7 test", "application/pdf")},
    )
    assert resp.status_code == 422


def test_full_demo_flow_over_http(client: TestClient, request_payload: dict[str, Any]) -> None:
    view = client.post("/agreements", json=request_payload).json()
    assert view["stage"] == "drafted"
    assert client.get("/health").json()["mode"] == "demo"
    view = client.post(f"/agreements/{view['id']}/approve", json={"approved_by": "ops"}).json()
    assert view["stage"] == "awaiting_signatures", view["last_error"]
    for signer in view["signature"]["signers"]:
        path = signer["sign_url"].split("localhost:8000", 1)[1]
        assert client.get(path).status_code == 200
        assert client.post(path, data={"otp": "12"}).status_code == 422
        assert client.post(path, data={"otp": "123456"}, follow_redirects=False).status_code == 303
    view = client.post(f"/agreements/{view['id']}/refresh").json()
    assert view["stage"] == "completed"
    assert client.get(f"/agreements/{view['id']}/audit").json()["chain_valid"]


def test_digio_webhook_signature(client: TestClient) -> None:
    body = b'{"event": "doc.signed", "payload": null}'
    good = hmac.new(WEBHOOK_SECRET.encode(), body, hashlib.sha256).hexdigest()
    assert client.post("/webhooks/digio", content=body, headers={"x-digio-checksum": good}).status_code == 200
    assert (
        client.post("/webhooks/digio", content=body, headers={"x-digio-checksum": b"\xe9"}).status_code == 401
    )
    assert client.post("/webhooks/digio", content=body).status_code == 401
    bad_json = b"not json"
    sig = hmac.new(WEBHOOK_SECRET.encode(), bad_json, hashlib.sha256).hexdigest()
    assert (
        client.post("/webhooks/digio", content=bad_json, headers={"x-digio-checksum": sig}).status_code == 400
    )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("sign_complete", "completed"),
        ("incomplete", "pending"),
        ("not_completed", "pending"),
        ("SIGN_EXPIRED", "expired"),
    ],
)
def test_setu_status_mapping_is_exact(raw: str, expected: str) -> None:
    assert _normalise(raw) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("call 9811000001 now", "call XXXXXX0001 now"),
        ("call 98110 00001 now", "call XXXXXX0001 now"),
        ("aadhaar 1234 5678 9012", "aadhaar XXXX XXXX 9012"),
        ("amount 6160", "amount 6160"),
    ],
)
def test_logs_redact_personal_numbers(text: str, expected: str) -> None:
    assert redact(text) == expected
