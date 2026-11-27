from __future__ import annotations

from rentagreement.agents import AgreementSupervisor, Services
from rentagreement.config import Settings
from rentagreement.drafting import AgreementRenderer, WeasyPrintRenderer, load_clause_set
from rentagreement.drafting.pdf import PdfRenderer
from rentagreement.integrations import build_esign_provider, build_stamping_provider
from rentagreement.llm import LLMRouter, build_router
from rentagreement.persistence import AgreementRepository, make_engine, make_session_factory
from rentagreement.states import StateRegistry
from rentagreement.storage import DocumentStore


def build_services(
    settings: Settings,
    *,
    llm: LLMRouter | None = None,
    pdf: PdfRenderer | None = None,
) -> Services:
    engine = make_engine(settings.database_url)
    return Services(
        settings=settings,
        registry=StateRegistry(settings.states_dir),
        clause_set=load_clause_set(settings.templates_dir),
        renderer=AgreementRenderer(settings.templates_dir, settings.template_version),
        pdf=pdf or WeasyPrintRenderer(settings.templates_dir),
        llm=llm or build_router(settings),
        store=DocumentStore(settings.storage_dir),
        repo=AgreementRepository(make_session_factory(engine)),
        stamping_factory=lambda: build_stamping_provider(settings),
        esign_factory=lambda: build_esign_provider(settings),
    )


def build_supervisor(settings: Settings) -> AgreementSupervisor:
    return AgreementSupervisor(build_services(settings))
