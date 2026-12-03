"""Did the person name a period? Small, rule-only reads used to refuse a silent period swap.

The rule parser reads months; it does not read a whole year ("năm 2024"). Without this, a model
reading with no period would default to the latest month and answer for the wrong year. These
helpers only report what the text says; they never choose a period for the person.
"""

from __future__ import annotations

import re

from .planning import fold_text

_YEAR = re.compile(r"\bnam\s+((?:19|20)\d{2})\b")
_MONEY_PERIOD = re.compile(r"\b(chi|chi tieu|tieu|thu nhap|thu|tong chi|tong thu|dong tien|tiet kiem)\b")


def named_year(text: str) -> int | None:
    """A four-digit year after "năm", when no month is named with it (a month is read elsewhere)."""
    folded = fold_text(text)
    if re.search(r"\bthang\s+\d{1,2}\b", folded):
        return None
    match = _YEAR.search(folded)
    return int(match.group(1)) if match else None


def money_period_question(text: str) -> bool:
    """The text asks about spending, income or cash flow (so a named year is a period for it)."""
    return bool(_MONEY_PERIOD.search(fold_text(text)))
