"""Service container injected into every agent (registry, renderer, LLM, storage, providers)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from rentagreement.config import Settings
from rentagreement.drafting import AgreementRenderer, ClauseSet, PdfRenderer
from rentagreement.integrations.types import ESignProvider, StampingProvider
from rentagreement.llm import LLMRouter
from rentagreement.persistence import AgreementRepository
from rentagreement.states import StateRegistry
from rentagreement.storage import DocumentStore


@dataclass
class Services:
    """Explicit dependency container; agents receive only what they use (easy to test)."""

    settings: Settings
    registry: StateRegistry
    clause_set: ClauseSet
    renderer: AgreementRenderer
    pdf: PdfRenderer
    llm: LLMRouter
    store: DocumentStore
    repo: AgreementRepository
    stamping_factory: Callable[[], StampingProvider]
    esign_factory: Callable[[], ESignProvider]
    _providers: dict[str, Any] = field(default_factory=dict)

    def stamping(self) -> StampingProvider:
        if "stamping" not in self._providers:
            self._providers["stamping"] = self.stamping_factory()
        return self._providers["stamping"]  # type: ignore[no-any-return]

    def esign(self) -> ESignProvider:
        if "esign" not in self._providers:
            self._providers["esign"] = self.esign_factory()
        return self._providers["esign"]  # type: ignore[no-any-return]
