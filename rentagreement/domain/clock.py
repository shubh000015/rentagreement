"""Indian Standard Time helpers.

Servers usually run in UTC, but stamp certificates, start dates and execution dates are Indian
calendar dates: between 00:00 and 05:30 IST the UTC date is still "yesterday".
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30), "IST")


def today_ist() -> date:
    return datetime.now(IST).date()


def format_ist(ts: datetime) -> str:
    """`27-Nov-2026 11:17 PM IST`, as printed on certificates."""
    return ts.astimezone(IST).strftime("%d-%b-%Y %I:%M %p IST")
