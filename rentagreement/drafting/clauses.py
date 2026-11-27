"""Clause catalogue: versioned YAML clauses, state overrides and the custom-term library matcher."""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field

from rentagreement.states.schema import Bilingual, Clause, StateConfig


class LibraryClause(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    match: list[list[str]] = Field(min_length=1)
    exclude: list[str] = Field(default_factory=list)
    title: Bilingual
    body: Bilingual


class ClauseSet(BaseModel):
    version: str
    standard: list[Clause]
    library: list[LibraryClause]


@lru_cache
def load_clause_set(templates_dir: Path) -> ClauseSet:
    with (templates_dir / "clauses.yaml").open(encoding="utf-8") as fh:
        standard = yaml.safe_load(fh)
    with (templates_dir / "clause_library.yaml").open(encoding="utf-8") as fh:
        library = yaml.safe_load(fh)
    return ClauseSet(
        version=standard["version"],
        standard=[Clause.model_validate(c) for c in standard["clauses"]],
        library=[LibraryClause.model_validate(c) for c in library["clauses"]],
    )


def resolve_clauses(clause_set: ClauseSet, cfg: StateConfig) -> list[tuple[Clause, str]]:
    """Apply state overrides; returns (clause, source) ordered by `order`."""
    by_id: dict[str, tuple[Clause, str]] = {c.id: (c, "standard") for c in clause_set.standard}
    for clause_id in cfg.clauses.remove:
        by_id.pop(clause_id, None)
    for clause in cfg.clauses.replace:
        if clause.id not in by_id:
            raise ValueError(f"{cfg.code}: cannot replace unknown clause '{clause.id}'")
        by_id[clause.id] = (clause, "state")
    for clause in cfg.clauses.add:
        by_id[clause.id] = (clause, "state")
    return sorted(by_id.values(), key=lambda pair: pair[0].order)


_TOKEN = re.compile(r"[a-z']+")
_STOPWORDS = frozenset(
    {
        "a", "an", "the", "is", "are", "be", "to", "of", "in", "on", "at", "for", "and", "or", "by",
        "with", "will", "shall", "may", "can", "should", "must", "it", "its", "this", "that", "any",
        "all", "also", "tenant", "tenants", "landlord", "landlords", "owner", "licensee", "licensor",
        "flat", "house", "premises", "property",
    }
)  # fmt: skip


def _has(tokens: list[str], keyword: str) -> bool:
    # Short keywords ("no") must match exactly; longer ones as prefixes ("smok" -> "smoking").
    if len(keyword) <= 2:
        return keyword in tokens
    return any(tok.startswith(keyword) for tok in tokens)


def match_library(text: str, library: list[LibraryClause]) -> LibraryClause | None:
    """Deterministic match of a free-text request to a pre-approved clause.

    Returns None (-> LLM) when the text carries specifics the library clause cannot represent
    (digits), is long/compound, or matches zero or several entries.
    """
    if any(ch.isdigit() for ch in text):
        return None
    tokens = _TOKEN.findall(text.lower())
    if len([t for t in tokens if t not in _STOPWORDS]) > 8 or " but " in f" {text.lower()} ":
        return None
    hits = [
        entry
        for entry in library
        if any(all(_has(tokens, kw) for kw in group) for group in entry.match)
        and not any(_has(tokens, kw) for kw in entry.exclude)
    ]
    return hits[0] if len(hits) == 1 else None
