"""Drafting: template rendering, clause library, LLM fallback and safety guards."""

from __future__ import annotations

from typing import Any

import pytest

from rentagreement.config import Settings
from rentagreement.drafting import load_clause_set, match_library

from .conftest import FakeLLM, make_router


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Tenant can keep a pet dog", "pets_allowed"),
        ("No pets allowed", "pets_prohibited"),
        ("No smoking inside the flat", "no_smoking"),
        ("Landlord will give rent receipts for HRA", "rent_receipts"),
        ("Tenant will paint the flat when vacating", "painting_by_tenant"),
        ("Car parking slot B-12 included", None),  # carries a specific detail -> LLM
        ("Pets allowed but tenant pays deep cleaning", None),  # compound -> LLM
        ("Tenant may use the terrace garden on weekends", None),
    ],
)
def test_library_matcher(settings: Settings, text: str, expected: str | None) -> None:
    hit = match_library(text, load_clause_set(settings.templates_dir).library)
    assert (hit.id if hit else None) == expected


def test_standard_agreement_uses_zero_llm(make_supervisor: Any, request_payload: dict[str, Any]) -> None:
    llm = FakeLLM()
    sup = make_supervisor(llm=make_router(llm))
    state = sup.start(
        {**request_payload, "custom_clauses": ["Tenant can keep a pet dog", "No smoking inside the flat"]}
    )

    assert state["stage"] == "drafted", state.get("last_error")
    stats = state["draft"]["stats"]
    assert llm.calls == 0
    assert stats["library_clauses"] == 2
    assert stats["deterministic_share"] == 1.0
    assert state["draft"]["review_required"] == []

    html = sup.s.pdf.html[-1]  # type: ignore[attr-defined]
    assert '"Noto Serif Devanagari"' in html.split("</style>")[0]  # stylesheet must not be HTML-escaped
    assert "किरायानामा" in html and "RENT AGREEMENT" in html.upper()
    assert "Delhi Police" in html  # state-specific clause override
    assert "Rupees Twenty Eight Thousand Only" in html


def test_custom_clause_llm_is_cached(make_supervisor: Any, request_payload: dict[str, Any]) -> None:
    llm = FakeLLM()
    router = make_router(llm)
    sup = make_supervisor(llm=router)
    payload = {
        **request_payload,
        "custom_clauses": ["Landlord will reimburse up to 1500 rupees for AC servicing"],
    }

    first = sup.start(payload)
    second = sup.start(payload)

    assert llm.calls == 1  # second agreement served from cache
    s1, s2 = first["draft"]["stats"], second["draft"]["stats"]
    assert (s1["llm_calls"], s1["llm_cache_hits"]) == (1, 0)
    assert (s2["llm_calls"], s2["llm_cache_hits"]) == (0, 1)
    assert float(s1["llm_cost_inr"]) > 0 and float(s2["llm_cost_inr"]) == 0
    assert 0.9 < s1["deterministic_share"] < 1.0


def test_hallucinated_numbers_flag_review(make_supervisor: Any, request_payload: dict[str, Any]) -> None:
    llm = FakeLLM(body="The Landlord shall reimburse up to Rs. 2500 for AC servicing.")
    sup = make_supervisor(llm=make_router(llm))
    state = sup.start(
        {**request_payload, "custom_clauses": ["Landlord will reimburse up to 1500 rupees for AC servicing"]}
    )
    assert state["draft"]["review_required"] == ["custom_1"]


def test_llm_outage_falls_back_to_verbatim(make_supervisor: Any, request_payload: dict[str, Any]) -> None:
    sup = make_supervisor()  # no providers configured
    state = sup.start(
        {**request_payload, "custom_clauses": ["Tenant may use the terrace garden on weekends"]}
    )
    clause = next(c for c in state["draft"]["clauses"] if c["id"] == "custom_1")
    assert clause["source"] == "verbatim" and clause["needs_review"]


def test_tamil_nadu_deposit_cap_blocks_before_drafting(
    make_supervisor: Any, request_payload: dict[str, Any]
) -> None:
    llm = FakeLLM()
    sup = make_supervisor(llm=make_router(llm))
    payload = {**request_payload, "property": {**request_payload["property"], "state_code": "TN"}}
    payload["terms"] = {**payload["terms"], "security_deposit": "150000"}
    state = sup.start(payload)
    assert state["stage"] == "validated"
    assert state["last_error"]["kind"] == "ComplianceError"
    assert "draft" not in state
    assert llm.calls == 0
