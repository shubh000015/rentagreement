"""Supervisor: end-to-end flow, human gates, retries, reconciliation and audit integrity."""

from __future__ import annotations

from typing import Any

import pytest

from rentagreement.errors import ComplianceError, ProviderError

from .conftest import FakeESign


def test_end_to_end_flow_with_audit(make_supervisor: Any, request_payload: dict[str, Any]) -> None:
    esign = FakeESign()
    sup = make_supervisor(esign=esign)
    state = sup.start(request_payload)
    agreement_id = state["agreement_id"]
    assert state["stage"] == "drafted"
    assert not state["payment_approved"]  # free layer stops at the human gate

    state = sup.approve_payment(agreement_id, "ops@example.com", acknowledge_review=False)
    assert state["stage"] == "awaiting_signatures", state.get("last_error")
    assert state["stamp"]["face_value"] == "6160"
    assert state["stamp"]["digio_tags"] == {"DL1000": 6, "DL100": 1, "DL50": 1, "DL10": 1}
    created = esign.created[0]
    assert [s.role for s in created["signers"]] == ["landlord", "tenant"]
    assert created["stamp"].digio_tags  # stamps travel atomically with the sign request

    state = sup.refresh(agreement_id)
    assert state["stage"] == "awaiting_signatures"  # still pending

    esign.status = "completed"
    state = sup.refresh(agreement_id)
    assert state["stage"] == "completed"
    assert state["signed_doc"]["sha256"]
    assert state["stamp"]["certificate_numbers"] == ["IN-DL98765432109876A"]

    events = [e.event for e in sup.s.repo.audit_trail(agreement_id)]
    assert events[0] == "created" and "payment_approved" in events and events[-1] == "completed"
    assert sup.s.repo.verify_chain(agreement_id)


def test_audit_tampering_detected(make_supervisor: Any, request_payload: dict[str, Any]) -> None:
    from rentagreement.persistence.db import AuditEvent

    sup = make_supervisor()
    agreement_id = sup.start(request_payload)["agreement_id"]
    with sup.s.repo._sessions.begin() as s:
        ev = s.query(AuditEvent).filter_by(agreement_id=agreement_id, seq=2).one()
        ev.data = {**ev.data, "tampered": True}
    assert not sup.s.repo.verify_chain(agreement_id)


def test_payment_requires_review_ack_and_runs_once(
    make_supervisor: Any, request_payload: dict[str, Any]
) -> None:
    sup = make_supervisor()
    state = sup.start(
        {**request_payload, "custom_clauses": ["Tenant may use the terrace garden on weekends"]}
    )
    with pytest.raises(ComplianceError, match="highlighted clauses"):
        sup.approve_payment(state["agreement_id"], "ops", acknowledge_review=False)
    state = sup.approve_payment(state["agreement_id"], "ops", acknowledge_review=True)
    assert state["stage"] == "awaiting_signatures"
    with pytest.raises(ComplianceError):
        sup.approve_payment(state["agreement_id"], "ops", acknowledge_review=True)


def test_ambiguous_paid_failure_requires_reconciliation(
    make_supervisor: Any, request_payload: dict[str, Any]
) -> None:
    esign = FakeESign(fail_create=ProviderError("digio", "read timeout", retryable=False))
    sup = make_supervisor(esign=esign)
    agreement_id = sup.start(request_payload)["agreement_id"]
    state = sup.approve_payment(agreement_id, "ops", acknowledge_review=False)

    assert state["stage"] == "stamped"
    assert state["esign_inflight"] is True
    assert sup.s.repo.get(agreement_id).status == "action_required"

    esign.fail_create = None
    state = sup.retry(agreement_id)
    assert state["last_error"]["kind"] == "ReconciliationRequired"
    assert esign.created == []  # never silently re-charged


def test_transient_paid_failure_is_retried(
    make_supervisor: Any, request_payload: dict[str, Any], monkeypatch: Any
) -> None:
    monkeypatch.setattr("rentagreement.agents.supervisor.time.sleep", lambda _: None)
    esign = FakeESign()
    calls = {"n": 0}
    original = esign.create_request

    def flaky(**kwargs: Any) -> Any:
        calls["n"] += 1
        if calls["n"] == 1:
            raise ProviderError("digio", "connection refused", retryable=True)
        return original(**kwargs)

    esign.create_request = flaky  # type: ignore[method-assign]
    sup = make_supervisor(esign=esign)
    agreement_id = sup.start(request_payload)["agreement_id"]
    state = sup.approve_payment(agreement_id, "ops", acknowledge_review=False)
    assert state["stage"] == "awaiting_signatures"
    assert calls["n"] == 2
    assert "esign" not in state.get("attempts", {})  # a success resets that agent's retry budget
    assert sup.s.repo.get(agreement_id).status == "ok"
