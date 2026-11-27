"""DraftingAgent: produces the bilingual draft agreement (HTML + watermarked PDF).

Standard and state-specific clauses are rendered from versioned YAML templates. Free-text custom
terms are matched against a curated clause library first; only misses reach a language model,
whose output is schema-validated, cached and risk-rated, and whose English text is checked
against the request for added, dropped or altered figures.
"""

from __future__ import annotations

import logging
import re
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from rentagreement.agents.deps import Services
from rentagreement.agents.state import AgreementState, Stage
from rentagreement.domain.models import AgreementRequest
from rentagreement.drafting import RenderedClause, match_library, page_count, resolve_clauses
from rentagreement.errors import ProviderError
from rentagreement.llm import LLMCall
from rentagreement.stamp_duty import StampDutyQuote
from rentagreement.states.schema import StateConfig

log = logging.getLogger(__name__)

PROMPT_VERSION = "custom-clause/v1"
_CUSTOM_ORDER = 800  # after standard clauses, before execution/jurisdiction boilerplate

_SYSTEM = """You draft clauses for Indian residential rent agreements.
Rewrite the user's informal term as exactly ONE formal, neutral clause.
Rules:
- Refer to the parties only as "the {L}" and "the {T}"; in Hindi as "{L_hi}" and "{T_hi}".
- Reproduce every amount, date and number exactly as given. Add no new numbers or obligations.
- Plain legal English, at most 90 words. Hindi: faithful formal Devanagari translation.
- risk="high" if the term is unlawful or unconscionable in India (eviction without notice or due
  process, forfeiting the whole deposit, waiving statutory rights, discrimination, entry without
  notice); "medium" if ambiguous; otherwise "low". Give a one-line risk_reason when not low.
Return only JSON with keys: title_en, body_en, title_hi, body_hi, risk, risk_reason."""


class DraftedClause(BaseModel):
    model_config = ConfigDict(extra="ignore")

    title_en: str = Field(min_length=2, max_length=80)
    body_en: str = Field(min_length=10, max_length=1500)
    title_hi: str = Field(min_length=2, max_length=160)
    body_hi: str = Field(min_length=10, max_length=3000)
    risk: Literal["low", "medium", "high"]
    risk_reason: str = ""


class DraftStats(BaseModel):
    total_clauses: int
    template_clauses: int
    state_clauses: int
    library_clauses: int
    llm_clauses: int
    verbatim_clauses: int
    llm_calls: int
    llm_cache_hits: int
    llm_tokens: int
    llm_cost_inr: Decimal
    deterministic_share: float = Field(description="Share of English text produced without an LLM")


class DocRef(BaseModel):
    path: str
    sha256: str
    pages: int


class DraftResult(BaseModel):
    reference: str
    template_version: str
    clause_set_version: str
    rules_version: str
    clauses: list[RenderedClause]
    stats: DraftStats
    llm_calls: list[LLMCall]
    review_required: list[str]
    document: DocRef


_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _numbers(text: str) -> set[str]:
    return {n.replace(",", "") for n in _NUMBER.findall(text)}


def _numbers_preserved(source: str, drafted: str) -> bool:
    """Guard against hallucinated or dropped figures: the number sets must be identical."""
    return _numbers(source) == _numbers(drafted)


class DraftingAgent:
    """Template-first drafting. LLM tokens are spent only on custom clauses that miss the library
    and the cache; everything else is deterministic Jinja rendering."""

    name = "drafting"

    def __init__(self, services: Services) -> None:
        self.s = services

    def __call__(self, state: AgreementState) -> dict[str, Any]:
        req = AgreementRequest.model_validate(state["request"])
        cfg = self.s.registry.get(req.property.state_code)
        quote = StampDutyQuote.model_validate(state["quote"])
        renderer = self.s.renderer

        base = renderer.base_context(req, cfg, registration_required=quote.registration_required)
        ctx = {lang: renderer.lang_context(base, req, cfg, lang) for lang in ("en", "hi")}

        ordered: list[tuple[int, RenderedClause]] = []
        for clause, source in resolve_clauses(self.s.clause_set, cfg):
            if clause.when and not renderer.evaluate(clause.when, ctx["en"]):
                continue
            ordered.append(
                (
                    clause.order,
                    RenderedClause(
                        id=clause.id,
                        title=clause.title.model_dump(),
                        body={
                            lang: renderer.render_text(getattr(clause.body, lang), ctx[lang])
                            for lang in ("en", "hi")
                        },
                        source=source,  # type: ignore[arg-type]
                    ),
                )
            )

        calls: list[LLMCall] = []
        for i, text in enumerate(req.custom_clauses):
            custom, call = self._custom_clause(i, text, cfg, ctx)
            ordered.append((_CUSTOM_ORDER + i, custom))
            if call:
                calls.append(call)

        clauses = [
            c.model_copy(update={"number": n})
            for n, (_, c) in enumerate(sorted(ordered, key=lambda pair: pair[0]), start=1)
        ]

        html = renderer.render_html(
            req, cfg, clauses, reference=state["reference"], base=base, watermark="DRAFT"
        )
        pdf = self.s.pdf(html)
        agreement_id = state["agreement_id"]
        self.s.store.put(agreement_id, "draft.html", html.encode())
        path, digest = self.s.store.put(agreement_id, "draft.pdf", pdf)

        result = DraftResult(
            reference=state["reference"],
            template_version=renderer.template_version,
            clause_set_version=self.s.clause_set.version,
            rules_version=cfg.rules_version,
            clauses=clauses,
            stats=self._stats(clauses, calls),
            llm_calls=calls,
            review_required=[c.id for c in clauses if c.needs_review],
            document=DocRef(path=path, sha256=digest, pages=page_count(pdf)),
        )
        log.info("draft ready", extra={"agreement_id": agreement_id, **result.stats.model_dump(mode="json")})
        return {"stage": Stage.DRAFTED, "draft": result.model_dump(mode="json")}

    # ------------------------------------------------------------------------------------
    def _custom_clause(
        self, index: int, text: str, cfg: StateConfig, ctx: dict[str, dict[str, Any]]
    ) -> tuple[RenderedClause, LLMCall | None]:
        if (entry := match_library(text, self.s.clause_set.library)) is not None:
            return (
                RenderedClause(
                    id=f"custom_{index + 1}_{entry.id}",
                    title=entry.title.model_dump(),
                    body={
                        lang: self.s.renderer.render_text(getattr(entry.body, lang), ctx[lang])
                        for lang in ("en", "hi")
                    },
                    source="library",
                ),
                None,
            )

        if not self.s.llm.available:
            return self._verbatim(index, text), None

        L, T = cfg.terminology.landlord, cfg.terminology.tenant
        try:
            outcome = self.s.llm.generate(
                task="custom_clause",
                prompt_version=PROMPT_VERSION,
                system=_SYSTEM.format(L=L.en, T=T.en, L_hi=L.hi, T_hi=T.hi),
                user=f"Term agreed between the parties: {text}",
                # State-independent key: identical wording + terminology is reused across states.
                cache_payload={
                    "text": " ".join(text.lower().split()),
                    "L": L.model_dump(),
                    "T": T.model_dump(),
                },
                output_model=DraftedClause,
            )
        except ProviderError as exc:
            log.warning("custom clause fell back to verbatim", extra={"error": str(exc)[:200]})
            return self._verbatim(index, text), None

        value = outcome.value
        notes = []
        if value.risk != "low":
            notes.append(
                f"{'May not be enforceable' if value.risk == 'high' else 'Wording may be ambiguous'}: "
                f"{value.risk_reason or 'please review this clause with both parties.'}"
            )
        if not _numbers_preserved(text, value.body_en):
            notes.append("Please confirm the amounts and dates in this clause match what was agreed.")
        return (
            RenderedClause(
                id=f"custom_{index + 1}",
                title={"en": value.title_en, "hi": value.title_hi},
                body={"en": value.body_en, "hi": value.body_hi},
                source="llm",
                needs_review=bool(notes),
                review_note=" ".join(notes) or None,
            ),
            outcome.call,
        )

    @staticmethod
    def _verbatim(index: int, text: str) -> RenderedClause:
        """Fallback when no language model is reachable: never block a draft on an LLM."""
        return RenderedClause(
            id=f"custom_{index + 1}",
            title={"en": "Additional Term", "hi": "अतिरिक्त शर्त"},
            body={"en": text, "hi": f"{text} (मूल पाठ अंग्रेज़ी में)"},
            source="verbatim",
            needs_review=True,
            review_note="Included exactly as you wrote it. Please check the wording reads as intended.",
        )

    @staticmethod
    def _stats(clauses: list[RenderedClause], calls: list[LLMCall]) -> DraftStats:
        by_source = {
            src: sum(1 for c in clauses if c.source == src)
            for src in ("standard", "state", "library", "llm", "verbatim")
        }
        total_chars = sum(len(c.body["en"]) for c in clauses) or 1
        llm_chars = sum(len(c.body["en"]) for c in clauses if c.source == "llm")
        return DraftStats(
            total_clauses=len(clauses),
            template_clauses=by_source["standard"],
            state_clauses=by_source["state"],
            library_clauses=by_source["library"],
            llm_clauses=by_source["llm"],
            verbatim_clauses=by_source["verbatim"],
            llm_calls=sum(1 for c in calls if not c.cached),
            llm_cache_hits=sum(1 for c in calls if c.cached),
            llm_tokens=sum(c.input_tokens + c.output_tokens for c in calls),
            llm_cost_inr=sum((c.cost_inr for c in calls), Decimal(0)),
            deterministic_share=round(1 - llm_chars / total_chars, 4),
        )
