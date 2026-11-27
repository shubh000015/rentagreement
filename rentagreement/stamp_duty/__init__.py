"""Stamp duty: deterministic, rule-driven calculation and e-stamp denomination planning."""

from rentagreement.stamp_duty.denominations import plan_denominations, to_tag_request
from rentagreement.stamp_duty.engine import LineItem, StampDutyQuote, calculate_stamp_duty

__all__ = [
    "LineItem",
    "StampDutyQuote",
    "calculate_stamp_duty",
    "plan_denominations",
    "to_tag_request",
]
