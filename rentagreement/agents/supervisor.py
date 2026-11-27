"""AgreementSupervisor: the LangGraph state machine that routes, retries, gates and audits agents."""

from __future__ import annotations

import hashlib
import json
import logging
import secrets
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

from langgraph.graph import END, START, StateGraph

from rentagreement.agents.compliance import ComplianceAgent
from rentagreement.agents.deps import Services
from rentagreement.agents.drafting import DraftingAgent
from rentagreement.agents.esign import ESignAgent, ESignStatusAgent, FinalizeAgent, signers_for
from rentagreement.agents.intake import IntakeAgent
from rentagreement.agents.stamping import StampingAgent
from rentagreement.agents.state import FREE_LAYER, AgentError, AgreementState, Stage
from rentagreement.domain.models import AgreementRequest
from rentagreement.errors import ComplianceError, NotFoundError, RentAgreementError
from rentagreement.integrations.types import SignatureSession, SignerState

log = logging.getLogger(__name__)


class Node(Protocol):
    def __call__(self, state: AgreementState) -> dict[str, Any]: ...


def _summary(update: dict[str, Any]) -> dict[str, Any]:
    """Small, PII-free audit payload for a node result."""
    out: dict[str, Any] = {"stage": update.get("stage")}
    if q := update.get("quote"):
        out["stamp_duty"] = q["stamp_duty"]
        out["rules_version"] = q["rules_version"]
    if d := update.get("draft"):
        out["draft_sha256"] = d["document"]["sha256"]
        out["stats"] = d["stats"]
    if s := update.get("stamp"):
        out["stamp"] = {k: s[k] for k in ("provider", "papers", "face_value", "certificate_numbers")}
    if sig := update.get("signature"):
        out["signature"] = {
            "provider": sig["provider"],
            "request_id": sig["request_id"],
            "status": sig["status"],
        }
    return out


class AgreementSupervisor:
    """Owns the LangGraph state machine. Agents never call each other; they read state and return
    a structured patch. The supervisor decides what runs next, retries transient failures with
    backoff, halts at the two human gates (payment approval, signatures) and persists + audits
    after every step."""

    def __init__(self, services: Services) -> None:
        self.s = services
        self._locks: dict[str, threading.RLock] = {}
        self._locks_guard = threading.Lock()
        agents: dict[str, Node] = {
            "intake": IntakeAgent(services),
            "compliance": ComplianceAgent(services),
            "drafting": DraftingAgent(services),
            "stamping": StampingAgent(services),
            "esign": ESignAgent(services, self._checkpoint),
            "esign_status": ESignStatusAgent(services),
            "finalize": FinalizeAgent(services),
        }
        graph: StateGraph[AgreementState] = StateGraph(AgreementState)
        graph.add_node("supervisor", self._supervise)
        for name, agent in agents.items():
            graph.add_node(name, self._wrap(name, agent))
            graph.add_edge(name, "supervisor")
        graph.add_edge(START, "supervisor")
        graph.add_conditional_edges(
            "supervisor", lambda st: st["next"], {**{n: n for n in agents}, "end": END}
        )
        self.graph = graph.compile()

    # --- public API ----------------------------------------------------------------------
    def start(self, request: dict[str, Any]) -> AgreementState:
        agreement_id = str(uuid.uuid4())
        reference = f"RA-{datetime.now(UTC):%Y}-{secrets.token_hex(3).upper()}"
        state: AgreementState = {
            "agreement_id": agreement_id,
            "reference": reference,
            "stage": Stage.RECEIVED,
            "trigger": "advance",
            "request": request,
            "payment_approved": False,
            "attempts": {},
            "last_error": None,
        }
        state_code = str(request.get("property", {}).get("state_code", "")).upper()[:2] or "NA"
        # Hash of the request exactly as submitted, recorded for audit before any validation.
        fingerprint = hashlib.sha256(json.dumps(request, sort_keys=True, default=str).encode()).hexdigest()
        self.s.repo.create(
            agreement_id=agreement_id,
            reference=reference,
            state_code=state_code,
            fingerprint=fingerprint,
            state=dict(state),
        )
        self.s.repo.audit(agreement_id, "supervisor", "created", {"reference": reference})
        return self._run(agreement_id)

    def approve_payment(
        self, agreement_id: str, approved_by: str, acknowledge_review: bool
    ) -> AgreementState:
        with self._lock(agreement_id):
            state = self.load(agreement_id)
            if state["stage"] != Stage.DRAFTED:
                raise ComplianceError("This agreement has already been sent for stamping and signing")
            flagged = state["draft"]["review_required"]
            if flagged and not acknowledge_review:
                raise ComplianceError("Please review and accept the highlighted clauses before continuing")
            self._persist({**state, "payment_approved": True, "approved_by": approved_by})
            self.s.repo.audit(
                agreement_id,
                "operator",
                "payment_approved",
                {
                    "by": approved_by,
                    "total_payable": state["quote"]["total_payable"],
                    "acknowledged": flagged,
                },
            )
        return self._run(agreement_id)

    def attach_certificate(self, agreement_id: str, certificate: dict[str, Any]) -> AgreementState:
        with self._lock(agreement_id):
            state = self.load(agreement_id)
            if state["stage"] not in (Stage.ASSESSED, Stage.DRAFTED):
                raise ComplianceError("Certificates can only be attached before stamping")
            self._persist({**state, "certificate": certificate})
            self.s.repo.audit(
                agreement_id, "operator", "certificate_attached",
                {k: certificate[k] for k in ("number", "amount", "sha256")},
            )  # fmt: skip
            return self.load(agreement_id)

    def refresh(self, agreement_id: str) -> AgreementState:
        with self._lock(agreement_id):
            state = self.load(agreement_id)
            err = state.get("last_error")
            # Status polling is read-only, so every poll gets a fresh retry budget.
            if err and err["agent"] == "esign_status" and state["stage"] == Stage.AWAITING_SIGNATURES:
                attempts = {k: v for k, v in (state.get("attempts") or {}).items() if k != "esign_status"}
                self._persist({**state, "last_error": None, "attempts": attempts})
        return self._run(agreement_id, trigger="poll")

    def retry(self, agreement_id: str) -> AgreementState:
        with self._lock(agreement_id):
            state = self.load(agreement_id)
            err = state.get("last_error")
            if err:
                attempts = dict(state.get("attempts") or {})
                attempts.pop(err["agent"], None)
                self._persist({**state, "last_error": None, "attempts": attempts})
                self.s.repo.audit(agreement_id, "operator", "retry_requested", {"agent": err["agent"]})
        return self._run(agreement_id)

    def reconcile(self, agreement_id: str, request_id: str | None, operator: str) -> AgreementState:
        """Resolve an ambiguous paid call after checking the provider dashboard.

        request_id given -> adopt the sign request that exists remotely.
        request_id None  -> operator confirms nothing was created; allow a fresh attempt.
        """
        with self._lock(agreement_id):
            state = self.load(agreement_id)
            if not state.get("esign_inflight"):
                raise ComplianceError("Nothing to reconcile")
            patch: dict[str, Any] = {"esign_inflight": False, "last_error": None, "attempts": {}}
            if request_id:
                req = AgreementRequest.model_validate(state["request"])
                signers = [
                    SignerState(role=s.role, name=s.name, identifier=s.masked) for s in signers_for(req)
                ]
                status = self.s.esign().get_status(request_id, signers)
                patch["signature"] = SignatureSession(
                    provider=self.s.esign().name,  # type: ignore[arg-type]
                    request_id=request_id,
                    status=status.status,
                    signers=status.signers,
                    created_at=datetime.now(UTC),
                ).model_dump(mode="json")
                patch["stage"] = Stage.AWAITING_SIGNATURES
            self._persist({**state, **patch})
            self.s.repo.audit(
                agreement_id, "operator", "reconciled", {"by": operator, "request_id": request_id}
            )
        return self._run(agreement_id)

    def load(self, agreement_id: str) -> AgreementState:
        rec = self.s.repo.get(agreement_id)
        if rec is None:
            raise NotFoundError(f"agreement {agreement_id} not found")
        return rec.state  # type: ignore[return-value]

    # --- graph internals -----------------------------------------------------------------
    def _run(self, agreement_id: str, trigger: Literal["advance", "poll"] = "advance") -> AgreementState:
        with self._lock(agreement_id):
            state: AgreementState = {**self.load(agreement_id), "trigger": trigger, "polled": False}
            self.graph.invoke(state, {"recursion_limit": 50})
            return self.load(agreement_id)

    def _supervise(self, state: AgreementState) -> dict[str, Any]:
        nxt = self._route(state)
        err = state.get("last_error")
        if err and nxt == err["agent"]:
            attempt = state.get("attempts", {}).get(nxt, 0)
            delay = min(2 ** (attempt - 1), 10)
            self.s.repo.audit(
                state["agreement_id"],
                "supervisor",
                "retry",
                {"agent": nxt, "attempt": attempt + 1, "delay_s": delay},
            )
            time.sleep(delay)
        return {"next": nxt}

    def _route(self, state: AgreementState) -> str:
        if err := state.get("last_error"):
            attempts = state.get("attempts", {}).get(err["agent"], 0)
            if err["retryable"] and attempts < self.s.settings.max_agent_retries:
                return err["agent"]
            return "end"
        match state["stage"]:
            case Stage.RECEIVED:
                return "intake"
            case Stage.VALIDATED:
                return "compliance"  # assess before drafting: never spend tokens on a blocked deal
            case Stage.ASSESSED:
                return "drafting"
            case Stage.DRAFTED:
                return "stamping" if state.get("payment_approved") else "end"
            case Stage.STAMPED:
                return "esign"
            case Stage.AWAITING_SIGNATURES:
                return "esign_status" if state.get("trigger") == "poll" and not state.get("polled") else "end"
            case Stage.SIGNED:
                return "finalize"
            case _:
                return "end"

    def _wrap(self, name: str, agent: Node) -> Node:
        def node(state: AgreementState) -> dict[str, Any]:
            agreement_id = state["agreement_id"]
            started = time.perf_counter()
            self.s.repo.audit(
                agreement_id, name, "started", {"attempt": state.get("attempts", {}).get(name, 0) + 1}
            )
            try:
                update = agent(state)
                update.setdefault("last_error", None)
                update["attempts"] = {k: v for k, v in (state.get("attempts") or {}).items() if k != name}
                self.s.repo.audit(
                    agreement_id, name, "completed",
                    {**_summary(update), "ms": int((time.perf_counter() - started) * 1000)},
                )  # fmt: skip
            except Exception as exc:
                if isinstance(exc, RentAgreementError):
                    message, retryable = str(exc), exc.retryable
                else:
                    log.exception("agent crashed", extra={"agent": name, "agreement_id": agreement_id})
                    # Unknown failures are retried only in the free layer, never around payments.
                    message, retryable = f"Internal error in {name}: {type(exc).__name__}", name in FREE_LAYER
                error: AgentError = {
                    "agent": name,
                    "message": message,
                    "retryable": retryable,
                    "kind": type(exc).__name__,
                }
                attempts = dict(state.get("attempts") or {})
                attempts[name] = attempts.get(name, 0) + 1
                update = {"last_error": error, "attempts": attempts, **getattr(exc, "state_patch", {})}
                self.s.repo.audit(agreement_id, name, "failed", dict(error))
            self._persist({**state, **update})
            return update

        node.__name__ = f"{name}_node"
        return node

    def _persist(self, state: dict[str, Any]) -> None:
        err = state.get("last_error")
        if not err:
            status = "ok"
        elif (
            err["retryable"]
            and state.get("attempts", {}).get(err["agent"], 0) < self.s.settings.max_agent_retries
        ):
            status = "retrying"
        else:
            status = "action_required"
        clean = {k: v for k, v in state.items() if k not in ("next", "trigger", "polled")}
        self.s.repo.save_state(
            state["agreement_id"], clean, status=status, error=err["message"] if err else None
        )

    def _checkpoint(self, agreement_id: str, patch: dict[str, Any]) -> None:
        self._persist({**self.load(agreement_id), **patch})

    @contextmanager
    def _lock(self, agreement_id: str) -> Iterator[None]:
        with self._locks_guard:
            lock = self._locks.setdefault(agreement_id, threading.RLock())
        with lock, self.s.repo.advisory_lock(agreement_id):
            yield
