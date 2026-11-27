"""Indian money formatting (lakh/crore grouping, amount in words) and rounding helpers."""

from __future__ import annotations

from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal

_ONES = (
    "", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten",
    "Eleven", "Twelve", "Thirteen", "Fourteen", "Fifteen", "Sixteen", "Seventeen",
    "Eighteen", "Nineteen",
)  # fmt: skip
_TENS = ("", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety")


def _two_digits(n: int) -> str:
    if n < 20:
        return _ONES[n]
    tens, ones = divmod(n, 10)
    return f"{_TENS[tens]} {_ONES[ones]}".strip()


def _three_digits(n: int) -> str:
    hundreds, rest = divmod(n, 100)
    parts = [f"{_ONES[hundreds]} Hundred"] if hundreds else []
    if rest:
        parts.append(_two_digits(rest))
    return " ".join(parts)


def rupees_in_words(amount: Decimal | int) -> str:
    """Indian numbering system: 1,25,000 -> 'Rupees One Lakh Twenty Five Thousand Only'."""
    value = Decimal(amount).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if value < 0:
        raise ValueError("amount in words is only defined for non-negative amounts")
    rupees = int(value)
    paise = int((value - rupees) * 100)
    if rupees == 0 and paise == 0:
        return "Rupees Zero Only"

    parts: list[str] = []
    crore, rupees = divmod(rupees, 10_000_000)
    lakh, rupees = divmod(rupees, 100_000)
    thousand, rupees = divmod(rupees, 1_000)
    if crore:
        parts.append(f"{rupees_in_words(crore).removeprefix('Rupees ').removesuffix(' Only')} Crore")
    if lakh:
        parts.append(f"{_two_digits(lakh)} Lakh")
    if thousand:
        parts.append(f"{_two_digits(thousand)} Thousand")
    if rupees:
        parts.append(_three_digits(rupees))

    words = "Rupees " + " ".join(parts) if parts else "Rupees Zero"
    if paise:
        words += f" and {_two_digits(paise)} {'Paisa' if paise == 1 else 'Paise'}"
    return words + " Only"


def format_inr(amount: Decimal | int, *, symbol: bool = True) -> str:
    """Indian digit grouping: 1250000 -> '₹12,50,000'."""
    value = Decimal(amount).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    negative = value < 0
    whole, _, fraction = f"{abs(value):.2f}".partition(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups: list[str] = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join([*groups, tail])
    text = whole if fraction == "00" else f"{whole}.{fraction}"
    return f"{'-' if negative else ''}{'₹' if symbol else ''}{text}"


def ceil_to(amount: Decimal, step: Decimal) -> Decimal:
    if step <= 0:
        return amount
    return (amount / step).to_integral_value(rounding=ROUND_CEILING) * step


def round_to(amount: Decimal, step: Decimal) -> Decimal:
    if step <= 0:
        return amount
    return (amount / step).to_integral_value(rounding=ROUND_HALF_UP) * step
