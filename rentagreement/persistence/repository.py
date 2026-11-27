"""AgreementRepository: state snapshots, audit chain writes/verification and advisory locks."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, sessionmaker

from rentagreement.persistence.db import AgreementRecord, AuditEvent

GENESIS = "0" * 64


def _event_hash(prev_hash: str, seq: int, actor: str, event: str, data: dict[str, Any], ts: str) -> str:
    canonical = json.dumps(
        {"prev": prev_hash, "seq": seq, "actor": actor, "event": event, "data": data, "ts": ts},
        sort_keys=True,
        ensure_ascii=False,
        default=str,
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


class AgreementRepository:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._sessions = session_factory

    def create(
        self, *, agreement_id: str, reference: str, state_code: str, fingerprint: str, state: dict[str, Any]
    ) -> None:
        with self._sessions.begin() as s:
            s.add(
                AgreementRecord(
                    id=agreement_id,
                    reference=reference,
                    state_code=state_code,
                    stage=state["stage"],
                    status="ok",
                    request_fingerprint=fingerprint,
                    state=state,
                )
            )

    def get(self, agreement_id: str) -> AgreementRecord | None:
        with self._sessions() as s:
            return s.get(AgreementRecord, agreement_id)

    def find_by_status(self, stage: str, limit: int = 100) -> list[AgreementRecord]:
        with self._sessions() as s:
            return list(s.scalars(select(AgreementRecord).where(AgreementRecord.stage == stage).limit(limit)))

    def find_by_provider_ref(self, request_id: str) -> AgreementRecord | None:
        with self._sessions() as s:
            for rec in s.scalars(
                select(AgreementRecord).where(AgreementRecord.stage == "awaiting_signatures")
            ):
                if (rec.state.get("signature") or {}).get("request_id") == request_id:
                    return rec
        return None

    def save_state(self, agreement_id: str, state: dict[str, Any], *, status: str, error: str | None) -> None:
        with self._sessions.begin() as s:
            rec = s.get(AgreementRecord, agreement_id)
            if rec is None:
                raise KeyError(agreement_id)
            rec.state = state
            rec.stage = state["stage"]
            rec.status = status
            rec.last_error = error

    def list_recent(self, limit: int = 50) -> list[AgreementRecord]:
        with self._sessions() as s:
            stmt = select(AgreementRecord).order_by(AgreementRecord.created_at.desc()).limit(limit)
            return list(s.scalars(stmt))

    # --- audit ---------------------------------------------------------------------------
    def audit(self, agreement_id: str, actor: str, event: str, data: dict[str, Any] | None = None) -> str:
        payload = json.loads(json.dumps(data or {}, default=str))
        with self._sessions.begin() as s:
            last = s.scalars(
                select(AuditEvent)
                .where(AuditEvent.agreement_id == agreement_id)
                .order_by(AuditEvent.seq.desc())
                .limit(1)
                .with_for_update()
            ).first()
            seq = (last.seq + 1) if last else 1
            prev = last.hash if last else GENESIS
            ts = datetime.now(UTC)
            digest = _event_hash(prev, seq, actor, event, payload, ts.isoformat())
            s.add(
                AuditEvent(
                    agreement_id=agreement_id, seq=seq, ts=ts, actor=actor, event=event,
                    data=payload, prev_hash=prev, hash=digest,
                )
            )  # fmt: skip
            return digest

    def audit_trail(self, agreement_id: str) -> list[AuditEvent]:
        with self._sessions() as s:
            stmt = select(AuditEvent).where(AuditEvent.agreement_id == agreement_id).order_by(AuditEvent.seq)
            return list(s.scalars(stmt))

    def verify_chain(self, agreement_id: str) -> bool:
        prev = GENESIS
        for ev in self.audit_trail(agreement_id):
            ts = ev.ts.astimezone(UTC) if ev.ts.tzinfo else ev.ts.replace(tzinfo=UTC)
            if ev.prev_hash != prev or ev.hash != _event_hash(
                prev, ev.seq, ev.actor, ev.event, ev.data, ts.isoformat()
            ):
                return False
            prev = ev.hash
        return True

    @contextmanager
    def advisory_lock(self, agreement_id: str) -> Iterator[None]:
        """Cross-process mutual exclusion per agreement (Postgres); no-op on SQLite."""
        engine = self._sessions.kw.get("bind")
        if engine is None or engine.dialect.name != "postgresql":
            yield
            return
        key = int(hashlib.sha256(agreement_id.encode()).hexdigest()[:15], 16)
        with engine.connect() as conn:
            conn.execute(text("SELECT pg_advisory_lock(:k)"), {"k": key})
            try:
                yield
            finally:
                conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": key})
                conn.commit()

    def count(self) -> int:
        with self._sessions() as s:
            return int(s.scalar(select(func.count()).select_from(AgreementRecord)) or 0)
