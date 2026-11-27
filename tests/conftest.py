"""Shared fixtures: in-memory providers, fake PDF/LLM/eSign doubles and a sample request."""

from __future__ import annotations

import io
import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from pypdf import PdfWriter

from rentagreement.agents import AgreementSupervisor, Services
from rentagreement.bootstrap import build_services
from rentagreement.config import REPO_ROOT, Settings
from rentagreement.integrations.types import (
    SignatureSession,
    SignatureStatus,
    Signer,
    SignerState,
    StampPlan,
)
from rentagreement.llm.cache import MemoryCache
from rentagreement.llm.providers import Completion
from rentagreement.llm.router import LLMRouter
from rentagreement.states import StateRegistry


def blank_pdf(pages: int = 1) -> bytes:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=595, height=842)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


class FakePdf:
    def __init__(self) -> None:
        self.html: list[str] = []

    def __call__(self, html: str) -> bytes:
        self.html.append(html)
        return blank_pdf(3)


class FakeLLM:
    name = "fake"

    def __init__(self, risk: str = "low", body: str | None = None) -> None:
        self.calls = 0
        self.risk = risk
        self.body = body

    def complete_json(self, system: str, user: str, schema: dict[str, Any]) -> Completion:
        self.calls += 1
        term = user.split(":", 1)[1].strip()
        payload = {
            "title_en": "Air-conditioner Servicing",
            "body_en": self.body or f"The Landlord shall reimburse the Tenant as agreed: {term}.",
            "title_hi": "एयर कंडीशनर सर्विसिंग",
            "body_hi": f"मकान मालिक सहमति अनुसार प्रतिपूर्ति करेगा: {term}।",
            "risk": self.risk,
            "risk_reason": "" if self.risk == "low" else "unclear",
        }
        return Completion(json.dumps(payload, ensure_ascii=False), "fake", "gpt-4o-mini", 600, 400)


class FakeStamping:
    name = "digio"

    def prepare(self, *, quote: Any, cfg: Any, certificate: Any, context: Any) -> StampPlan:
        from rentagreement.integrations.estamp import DigioStampingProvider

        return DigioStampingProvider().prepare(quote=quote, cfg=cfg, certificate=certificate, context=context)


class FakeESign:
    name = "digio"

    def __init__(self, fail_create: Exception | None = None) -> None:
        self.created: list[dict[str, Any]] = []
        self.status = "pending"
        self.fail_create = fail_create

    def create_request(self, *, pdf: bytes, filename: str, signers: list[Signer], reference: str,
                       stamp: StampPlan | None, redirect_url: str) -> SignatureSession:  # fmt: skip
        if self.fail_create:
            raise self.fail_create
        self.created.append({"signers": signers, "stamp": stamp, "redirect": redirect_url})
        return SignatureSession(
            provider="digio",
            request_id="DID-TEST-1",
            signers=[SignerState(role=s.role, name=s.name, identifier=s.masked) for s in signers],
            created_at=datetime.now(UTC),
        )

    def get_status(self, request_id: str, signers: list[SignerState]) -> SignatureStatus:
        return SignatureStatus(
            status=self.status,  # type: ignore[arg-type]
            signers=[s.model_copy(update={"status": "signed"}) for s in signers]
            if self.status == "completed"
            else signers,
            estamp_certificates=["IN-DL98765432109876A"] if self.status == "completed" else [],
            raw_status=self.status,
        )

    def download_signed(self, request_id: str) -> bytes:
        return blank_pdf(4)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=f"sqlite:///{tmp_path / 'test.db'}",
        redis_url=None,
        storage_dir=tmp_path / "docs",
        legal_dir=REPO_ROOT / "legal",
        ollama_base_url=None,
        max_agent_retries=2,
    )


@pytest.fixture
def registry(settings: Settings) -> StateRegistry:
    return StateRegistry(settings.states_dir)


def make_router(*providers: Any) -> LLMRouter:
    return LLMRouter(list(providers), MemoryCache(), ttl_s=3600, usd_to_inr=Decimal(85))


@pytest.fixture
def make_services(settings: Settings):  # type: ignore[no-untyped-def]
    def _make(llm: LLMRouter | None = None, esign: FakeESign | None = None, demo: bool = False) -> Services:
        services = build_services(settings, llm=llm or make_router(), pdf=FakePdf())
        if demo:  # no credentials in `settings`, so the real factories resolve to demo providers
            return services
        services.stamping_factory = FakeStamping
        fake = esign or FakeESign()
        services.esign_factory = lambda: fake
        return services

    return _make


@pytest.fixture
def make_supervisor(make_services):  # type: ignore[no-untyped-def]
    def _make(**kwargs: Any) -> AgreementSupervisor:
        return AgreementSupervisor(make_services(**kwargs))

    return _make


def party(name: str, mobile: str) -> dict[str, Any]:
    return {
        "full_name": name,
        "relation": "S/o",
        "relative_name": "Ramesh Kumar",
        "age": 40,
        "mobile": mobile,
        "address": "12, MG Road, Bengaluru 560001",
    }


@pytest.fixture
def request_payload() -> dict[str, Any]:
    return {
        "landlords": [party("Rajesh Sharma", "9811000001")],
        "tenants": [party("Ananya Iyer", "9811000002")],
        "property": {
            "address": "Flat 302, Tower B, Green Meadows, Dwarka",
            "city": "New Delhi",
            "state_code": "DL",
            "pincode": "110075",
        },
        "terms": {
            "monthly_rent": "28000",
            "security_deposit": "56000",
            "start_date": (date.today() + timedelta(days=7)).isoformat(),
            "duration_months": 11,
        },
        "custom_clauses": [],
        "language": "bilingual",
    }
