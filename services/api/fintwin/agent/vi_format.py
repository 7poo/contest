"""Vietnamese (vi-VN) rendering of server-computed values for text and voice.

Invariants:

- Money is integer VND. ``format_vnd`` rejects ``bool`` and ``float`` so a
  rounded or truthy value can never be rendered as an amount.
- The voice form ("4,2 triệu") is a shorter spelling of the same value, never
  an approximation: when an amount cannot be written exactly with at most two
  decimals in its unit, the exact text form is used instead.
- Nothing here computes a financial figure; it only spells one.
"""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

Channel = Literal["text", "voice"]

_VOICE_UNITS: tuple[tuple[int, str], ...] = (
    (1_000_000_000, "tỷ"),
    (1_000_000, "triệu"),
    (1_000, "nghìn"),
)
_MAX_VOICE_DECIMALS = 2


def _group_thousands(value: int) -> str:
    """Return a non-negative integer with "." thousands separators."""
    return f"{value:,}".replace(",", ".")


def _check_channel(channel: str) -> None:
    if channel not in ("text", "voice"):
        raise ValueError("channel must be 'text' or 'voice'")


def format_vnd(amount: int, *, channel: Channel) -> str:
    """Render an integer VND amount.

    Text: ``25_000_000`` -> "25.000.000 đồng", negatives prefixed with "-".
    Voice: ``4_200_000`` -> "4,2 triệu", ``300_000`` -> "300 nghìn",
    ``999`` -> "999 đồng"; negatives prefixed with "âm ". Amounts that need
    more than two decimals in their unit fall back to the exact text spelling.
    """
    if isinstance(amount, bool) or not isinstance(amount, int):
        raise TypeError("amount must be an int number of VND")
    _check_channel(channel)
    magnitude = abs(amount)
    exact = f"{_group_thousands(magnitude)} đồng"
    if channel == "text":
        return f"-{exact}" if amount < 0 else exact

    sign = "âm " if amount < 0 else ""
    for scale, unit in _VOICE_UNITS:
        if magnitude < scale:
            continue
        whole, remainder = divmod(magnitude, scale)
        if remainder == 0:
            return f"{sign}{_group_thousands(whole)} {unit}"
        step = scale // 10**_MAX_VOICE_DECIMALS
        if remainder % step:
            # Not exactly expressible with two decimals: say the exact amount.
            return f"{sign}{exact}"
        decimals = f"{remainder // step:0{_MAX_VOICE_DECIMALS}d}".rstrip("0")
        return f"{sign}{_group_thousands(whole)},{decimals} {unit}"
    return f"{sign}{exact}"


def format_date(d: date, *, channel: Channel, as_of: date | None = None) -> str:
    """Render a calendar date.

    Text: "05/12/2026". Voice: "ngày 5 tháng 12", with " năm 2026" appended
    when ``as_of`` is given and falls in a different year.
    """
    if not isinstance(d, date):
        raise TypeError("d must be a datetime.date")
    _check_channel(channel)
    if channel == "text":
        return f"{d.day:02d}/{d.month:02d}/{d.year}"
    spoken = f"ngày {d.day} tháng {d.month}"
    if as_of is not None and as_of.year != d.year:
        spoken += f" năm {d.year}"
    return spoken


def format_ratio(r: float | Decimal, *, channel: Channel = "text") -> str:
    """Render a fraction as a percentage: ``0.125`` -> "12,5%".

    At most one decimal is shown (half-up), trailing zeros are dropped. Voice
    uses "phần trăm" instead of the "%" sign.
    """
    if isinstance(r, bool) or not isinstance(r, (int, float, Decimal)):
        raise TypeError("ratio must be a float or Decimal fraction")
    _check_channel(channel)
    fraction = Decimal(str(r))
    if not fraction.is_finite():
        raise ValueError("ratio must be finite")
    percent = (fraction * 100).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    rendered = format(percent.normalize(), "f")
    if rendered in ("-0", "-0.0"):
        rendered = "0"
    rendered = rendered.replace(".", ",")
    return f"{rendered}%" if channel == "text" else f"{rendered} phần trăm"
