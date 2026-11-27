"""Chooses the cheapest set of e-stamp papers (face value plus per-paper fees) covering the duty."""

from __future__ import annotations

from collections import Counter
from decimal import ROUND_CEILING, Decimal

from rentagreement.errors import ConfigurationError


def plan_denominations(duty: Decimal, available: list[int], fee_per_paper: Decimal = Decimal(0)) -> list[int]:
    """Cheapest multiset of stamp papers whose face value >= duty.

    Minimises face value + fee_per_paper x papers (providers charge per paper), then paper
    count. Unbounded-knapsack DP over [duty, duty + max_denomination].
    """
    denoms = sorted({d for d in available if d > 0})
    if not denoms:
        raise ConfigurationError("No e-stamp denominations configured for this state")
    target = int(duty.to_integral_value(rounding=ROUND_CEILING))
    if target <= 0:
        return []
    limit = target + denoms[-1]
    inf = limit + 1
    count = [0] + [inf] * limit
    prev = [0] * (limit + 1)
    for value in range(1, limit + 1):
        for d in denoms:
            if d <= value and count[value - d] + 1 < count[value]:
                count[value] = count[value - d] + 1
                prev[value] = d
    reachable = [v for v in range(target, limit + 1) if count[v] < inf]
    best = min(reachable, key=lambda v: (v + fee_per_paper * count[v], count[v]), default=None)
    if best is None:
        raise ConfigurationError(f"Cannot compose ₹{target} from denominations {denoms}")
    papers: list[int] = []
    while best:
        papers.append(prev[best])
        best -= prev[best]
    return sorted(papers, reverse=True)


def to_tag_request(papers: list[int], tags: dict[int, str]) -> dict[str, int]:
    missing = sorted({p for p in papers if p not in tags})
    if missing:
        raise ConfigurationError(f"No e-stamp tag configured for denominations {missing}")
    return {tags[d]: n for d, n in Counter(papers).items()}
