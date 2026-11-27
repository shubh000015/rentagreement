"""Shared graph state: the persisted `AgreementState`, lifecycle stages and error envelope."""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal, TypedDict


class Stage(StrEnum):
    RECEIVED = "received"
    VALIDATED = "validated"
    ASSESSED = "assessed"
    DRAFTED = "drafted"  # free layer done; waiting for payment approval
    STAMPED = "stamped"
    AWAITING_SIGNATURES = "awaiting_signatures"
    SIGNED = "signed"
    COMPLETED = "completed"
    FAILED = "failed"


# Agents that move no money; unexpected crashes here are safe to retry automatically.
FREE_LAYER = frozenset({"intake", "compliance", "drafting"})


class AgentError(TypedDict):
    agent: str
    message: str
    retryable: bool
    kind: str


class AgreementState(TypedDict, total=False):
    """Everything is JSON-serialisable so the state is persisted verbatim after every node."""

    agreement_id: str
    reference: str
    stage: str
    trigger: Literal["advance", "poll"]
    request: dict[str, Any]
    intake_warnings: list[str]
    quote: dict[str, Any]
    compliance: dict[str, Any]
    draft: dict[str, Any]
    payment_approved: bool
    approved_by: str | None
    certificate: dict[str, Any] | None
    stamp: dict[str, Any]
    execution_doc: dict[str, Any]
    esign_inflight: bool
    signature: dict[str, Any]
    signed_doc: dict[str, Any]
    polled: bool
    attempts: dict[str, int]
    last_error: AgentError | None
    next: str
