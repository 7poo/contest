"""Deterministic local Vietnamese intent adapter for the text gateway.

This is a demo intent parser, not an LLM or a provider-backed agent. It only
returns typed fields extracted from explicitly supported Vietnamese phrasing;
it never computes financial results or chooses a session/tool identifier.
"""

from __future__ import annotations

import re
import unicodedata
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Literal

MAX_AMOUNT_VND = 100_000_000_000

_NUMBER = r"\d{1,3}(?:[.,]\d{3})+|\d+(?:[.,]\d+)?"
_AMOUNT_RE = re.compile(
    rf"(?<![\d_.-])(?P<number>{_NUMBER})\s*(?P<unit>triệu|trieu|tr|million|vnd|đồng|dong|đ)(?!\w)",
    re.IGNORECASE,
)
_DATE_RE = re.compile(r"(?<!\d)(?P<date>20\d{2}-\d{1,2}(?:-\d{1,2})?)(?!\d)")
_TERM_RE = re.compile(r"(?<![\d/.,-])(?P<months>\d{1,2})\s*(?:thang|ky|ki)(?!\w|\s+(?:toi|sau)\b)")
_TERM_CORRECTION = re.compile(r"\b(?:a khong|a thoi|nham|y la|sua lai|doi thanh)\b")
_TERM_RANGE = re.compile(r"\b\d{1,2}\s*(?:den|toi|hoac|hay|[-–/])\s*\d{1,2}\s*(?:thang|ky|ki)\b")
_SPOKEN_CALENDAR_DATE = re.compile(r"\b(?:ngay|mung|hom)\s+\d{1,2}\s+thang\s+\d{1,2}\b")
_FEE_RE = re.compile(
    rf"(?:phí|phi|lệ phí|le phi)\s*(?:là|la|:)?\s*(?P<number>{_NUMBER})\s*"
    r"(?P<unit>triệu|trieu|tr|million|vnd|đồng|dong|đ)(?!\w)",
    re.IGNORECASE,
)
_MONTH_YEAR_RE = re.compile(
    r"(?<!\d)(?P<month>0?[1-9]|1[0-2])\s*(?:[/.-]\s*|\s+nam\s+)"
    r"(?P<year>20\d{2})(?!\d)"
)

_SUMMARY_MARKERS = (
    "chi tieu an toan",
    "chi an toan",
    "chi bao nhieu an toan",
    "tieu an toan",
    "so du thap nhat",
    "con bao nhieu tien",
    "con bao nhieu",
    "tong quan an toan",
    "so du hien tai",
    "toi con bao nhieu",
)
_BEFORE_PAYDAY = re.compile(r"\btruoc (?:ngay (?:nhan |co )?luong|k[yi] luong|khi (?:nhan |co )?luong)\b")
_HISTORICAL_TOTAL_QUERY_RE = re.compile(
    r"^\s*(?:cho toi biet\s+)?tong chi tieu thuc te"
    r"(?:\s+thang\s+.+?)?\s+(?:la\s+)?bao nhieu[?!.]*\s*$"
)
_HISTORICAL_MONTH_SPENT_QUERY_RE = re.compile(
    r"^\s*thang\s+.+?\s+(?:toi\s+)?da chi bao nhieu[?!.]*\s*$"
)
_PURCHASE_MARKERS = (
    "mua",
    "mo phong",
    "tra gop",
    "tra thang",
    "tri hoan",
    "mua sau",
)
_DRAFT_MARKERS = (
    "tao ban nhap",
    "lap ban nhap",
    "luu ban nhap",
    "tao ke hoach",
    "lap ke hoach",
)
_GREETING_PHRASES = frozenset(
    {
        "hi",
        "hello",
        "hey",
        "xin chao",
        "chao",
        "chao ban",
        "chao ban nhe",
        "chao ban nha",
        "alo",
        "alo ban",
        "good morning",
        "good afternoon",
        "good evening",
        "hi fintwin",
        "hello fintwin",
        "chao fintwin",
    }
)


@dataclass(frozen=True)
class PurchaseArguments:
    amount_vnd: int | None
    payment_type: Literal["cash", "installment", "defer"] | None
    purchase_date: date | None
    horizon_date: date | None
    term_months: int | None
    total_fees_vnd: int | None
    first_due_date: date | None


MetricName = Literal["actual_expense", "total_income", "net_cashflow", "savings_rate", "cash_outflow"]
PaymentType = Literal["cash", "installment", "defer"]
UiAction = Literal["bill_split", "reconciliation", "profile_edit", "money_transfer"]
IntentKind = Literal[
    "greeting",
    "summary",
    "historical_expense",
    "purchase",
    "metric",
    "balance_forecast",
    "spending_forecast",
    "profile",
    "profile_overview",
    "counterparty_rank",
    "goal_advice",
    "compare_payment",
    "ui_only",
    "unknown",
]
ProfileFocus = Literal[
    "overview", "risk", "debt", "assets", "insurance", "reserve", "household", "upcoming", "cashflow", "funds"
]


@dataclass(frozen=True)
class MetricArguments:
    """A ledger metric question; the period is whole calendar months."""

    metric: MetricName
    period_start: date | None
    period_end: date | None
    category: str | None = None
    compare_previous: bool = False
    breakdown: bool = False
    group_by: Literal["month", "category"] | None = None
    ranking: Literal["max", "min"] | None = None


@dataclass(frozen=True)
class CounterpartyArguments:
    """Who received (expense) or paid (income) the most; the period is whole months or unset."""

    direction: Literal["expense", "income"] = "expense"
    period_start: date | None = None
    period_end: date | None = None
    category: str | None = None


@dataclass(frozen=True)
class GoalAdviceArguments:
    """What the person asked to fund. ``amount_vnd`` may be unknown (the answer then asks for it);
    a stated term outside 1-120 months is kept as ``rejected_target_months``, never defaulted."""

    amount_vnd: int | None
    target_months: int | None = None
    rejected_target_months: int | None = None


@dataclass(frozen=True)
class TextIntent:
    kind: IntentKind
    horizon_date: date | None = None
    period: str | None = None
    purchase: PurchaseArguments | None = None
    create_draft: bool = False
    invalid_fields: tuple[str, ...] = ()
    metric: MetricArguments | None = None
    # compare_payment: the payment types to compare and the later purchase
    # date a "defer" option uses. Shared fields live in ``purchase``.
    options: tuple[PaymentType, ...] = ()
    defer_date: date | None = None
    ui_action: UiAction | None = None
    before_payday: bool = False
    # profile_overview: which part of the profile context the person asked about.
    focus: ProfileFocus | None = None
    counterparty: CounterpartyArguments | None = None
    advice: GoalAdviceArguments | None = None


def _fold(value: str) -> str:
    folded = unicodedata.normalize("NFKD", value.casefold())
    return "".join(char for char in folded if not unicodedata.combining(char)).replace("đ", "d")


def _has_marker(text: str, markers: tuple[str, ...]) -> bool:
    return any(marker in text for marker in markers)


def read_installment_term(text: str) -> tuple[bool, int | None]:
    """Read an explicit term, distinguishing absence from conflicting terms."""
    folded = _SPOKEN_CALENDAR_DATE.sub(" ", _fold(text))
    if not (_TERM_RE.search(folded) or _TERM_RANGE.search(folded)):
        return False, None
    corrections = list(_TERM_CORRECTION.finditer(folded))
    if corrections:
        folded = folded[corrections[-1].end():]
    if _TERM_RANGE.search(folded):
        return True, None
    terms = {int(match.group("months")) for match in _TERM_RE.finditer(folded)}
    if len(terms) == 1:
        term = terms.pop()
        return True, term if 1 <= term <= 60 else None
    return True, None


def _parse_amount(number: str, unit: str) -> int | None:
    """Parse an explicitly unit-marked user amount; never infer a unit."""
    normalized_unit = _fold(unit)
    normalized_number = number
    if normalized_number.count(".") + normalized_number.count(",") > 1:
        # Only accept conventional three-digit grouping (e.g. 25.000.000).
        pieces = re.split(r"[.,]", normalized_number)
        if not pieces[0].isdigit() or not all(len(piece) == 3 and piece.isdigit() for piece in pieces[1:]):
            return None
        value = Decimal("".join(pieces))
    elif "." in normalized_number or "," in normalized_number:
        # A single separator is a decimal mark unless it separates 3 digits.
        separator = "." if "." in normalized_number else ","
        left, right = normalized_number.split(separator, maxsplit=1)
        if right.isdigit() and len(right) == 3:
            value = Decimal(left + right)
        else:
            try:
                value = Decimal(f"{left}.{right}")
            except InvalidOperation:
                return None
    else:
        value = Decimal(normalized_number)

    multiplier = 1_000_000 if normalized_unit in {"trieu", "tr", "million"} else 1
    amount = value * multiplier
    if amount != amount.to_integral_value():
        return None
    result = int(amount)
    return result if 0 < result <= MAX_AMOUNT_VND else None


def _amounts(text: str) -> list[tuple[int | None, int]]:
    matches: list[tuple[int | None, int]] = []
    for match in _AMOUNT_RE.finditer(text):
        value = _parse_amount(match.group("number"), match.group("unit"))
        matches.append((value, match.start("number")))
    return matches


def _dates(text: str) -> tuple[list[date], bool, bool, bool]:
    parsed: list[date] = []
    invalid_date_token = False
    for match in _DATE_RE.finditer(text):
        token = match.group("date")
        try:
            value = date.fromisoformat(token)
            if len(token) != 10 or value.isoformat() != token:
                invalid_date_token = True
            else:
                parsed.append(value)
        except ValueError:
            # Invalid ISO dates are not passed into a tool; callers clarify.
            invalid_date_token = True
    folded = _fold(text)
    says_today = "hom nay" in folded
    says_first_due = "ky dau" in folded or "den han dau" in folded or "ngay dong dau" in folded
    return parsed, says_today, says_first_due, invalid_date_token


def _add_months(day: date, months: int) -> date:
    month_index = day.month - 1 + months
    year = day.year + month_index // 12
    month = month_index % 12 + 1
    return date(year, month, min(day.day, monthrange(year, month)[1]))


def _summary_horizon(text: str, *, as_of: date) -> tuple[date | None, bool]:
    explicit_dates, says_today, _, invalid_date_token = _dates(text)
    if invalid_date_token:
        return None, True

    folded = _fold(text)
    candidates = [explicit_dates[-1]] if explicit_dates else []

    if says_today:
        candidates.append(as_of)
    if "ngay mai" in folded:
        candidates.append(as_of + timedelta(days=1))

    day_match = re.search(r"(?<!\d)(\d+)\s*ngay(?:\s*(?:toi|tiep|sau))?(?!\w)", folded)
    if day_match:
        days = int(day_match.group(1))
        if not 1 <= days <= 3_650:
            return None, True
        candidates.append(as_of + timedelta(days=days))

    month_match = re.search(
        r"(?<!\d)(\d+)\s*thang(?:\s*(?:toi|tiep|sau))?(?!\w)", folded
    )
    if month_match:
        months = int(month_match.group(1))
        if not 1 <= months <= 120:
            return None, True
        candidates.append(_add_months(as_of, months))

    if "thang nay" in folded:
        candidates.append(date(as_of.year, as_of.month, monthrange(as_of.year, as_of.month)[1]))
    if "het nam sau" in folded:
        candidates.append(date(as_of.year + 1, 12, 31))

    # A recognizable but unsupported period must be clarified rather than
    # silently collapsing to the snapshot date.
    unsupported_period = bool(re.search(r"\b(?:tuan|week|weeks)\b", folded))
    if re.search(r"\b(?:thang|month|months)\b", folded) and not (
        month_match or "thang nay" in folded
    ):
        unsupported_period = True
    if re.search(r"\b(?:nam|year|years)\b", folded) and "het nam sau" not in folded:
        unsupported_period = True
    if not explicit_dates and re.search(r"\bngay\b", folded) and not (
        says_today or "ngay mai" in folded or day_match
    ):
        unsupported_period = True
    if "tu nay" in folded and not explicit_dates and not (
        says_today
        or "ngay mai" in folded
        or day_match
        or month_match
        or "thang nay" in folded
        or "het nam sau" in folded
    ):
        unsupported_period = True
    if unsupported_period or len(set(candidates)) > 1:
        return None, True
    return (candidates[-1], False) if candidates else (None, False)


def parse_text_intent(text: str, *, as_of: date) -> TextIntent:
    """Classify greetings and a small allowlist of Vietnamese demo intents.

    Unknown and under-specified input deliberately becomes unknown or a
    typed purchase with missing fields; callers must clarify and skip tools.
    """
    folded = _fold(text)
    greeting = re.sub(r"[^a-z0-9]+", " ", folded).strip()
    if greeting in _GREETING_PHRASES:
        return TextIntent(kind="greeting")

    if (
        _HISTORICAL_TOTAL_QUERY_RE.fullmatch(folded)
        or _HISTORICAL_MONTH_SPENT_QUERY_RE.fullmatch(folded)
    ):
        month_matches = list(_MONTH_YEAR_RE.finditer(folded))
        if len(month_matches) != 1:
            return TextIntent(kind="historical_expense", invalid_fields=("period",))
        month_match = month_matches[0]
        year = int(month_match.group("year"))
        month = int(month_match.group("month"))
        period_start = date(year, month, 1)
        period_end = date(year, month, monthrange(year, month)[1])
        return TextIntent(
            kind="historical_expense",
            period=f"{period_start.isoformat()}:{period_end.isoformat()}",
        )

    if _has_marker(folded, _PURCHASE_MARKERS) or _has_marker(folded, _DRAFT_MARKERS):
        amount_candidates = _amounts(text)
        fee_match = _FEE_RE.search(text)
        fees = (
            _parse_amount(fee_match.group("number"), fee_match.group("unit"))
            if fee_match
            else None
        )
        if fee_match and fees is None and set(fee_match.group("number")) <= {"0", ".", ","}:
            # "phí 0 đồng" is an explicit zero fee; _parse_amount rejects 0
            # because a purchase amount must be positive.
            fees = 0
        amount = None
        fee_number_position = fee_match.start("number") if fee_match else None
        for value, position in amount_candidates:
            if value is not None and position != fee_number_position:
                amount = value
                break

        payment_type: Literal["cash", "installment", "defer"] | None
        if "tra gop" in folded or "gop hang thang" in folded:
            payment_type = "installment"
        elif "tri hoan" in folded or "mua sau" in folded:
            payment_type = "defer"
        elif "tra thang" in folded or "tien mat" in folded or "mot lan" in folded:
            payment_type = "cash"
        else:
            payment_type = None

        explicit_dates, says_today, says_first_due, invalid_date_token = _dates(text)
        purchase_date: date | None = as_of if says_today else None
        horizon_date: date | None = None
        first_due_date: date | None = None
        if says_today and explicit_dates:
            horizon_date = explicit_dates[-1]
        elif len(explicit_dates) >= 2:
            purchase_date = explicit_dates[0]
            horizon_date = explicit_dates[-1]
            if payment_type == "installment" and len(explicit_dates) >= 3:
                first_due_date = explicit_dates[1]
        elif len(explicit_dates) == 1:
            # A lone date is the stated purchase date; the horizon stays
            # missing unless the user also explicitly said “hôm nay”.
            purchase_date = purchase_date or explicit_dates[0]

        if payment_type == "installment" and says_first_due and len(explicit_dates) >= 2:
            first_due_date = explicit_dates[1]

        _, term_months = read_installment_term(text)
        invalid_fields: list[str] = []
        if invalid_date_token:
            invalid_fields.extend(("purchase_date", "horizon_date"))
        if _AMOUNT_RE.search(text) and amount is None:
            invalid_fields.append("amount_vnd")
        if purchase_date is not None and purchase_date < as_of:
            invalid_fields.append("purchase_date")
        if horizon_date is not None and purchase_date is not None and horizon_date < purchase_date:
            invalid_fields.append("horizon_date")

        purchase = PurchaseArguments(
            amount_vnd=amount,
            payment_type=payment_type,
            purchase_date=purchase_date,
            horizon_date=horizon_date,
            term_months=term_months,
            total_fees_vnd=fees,
            first_due_date=first_due_date,
        )
        return TextIntent(
            kind="purchase",
            purchase=purchase,
            create_draft=_has_marker(folded, _DRAFT_MARKERS),
            invalid_fields=tuple(dict.fromkeys(invalid_fields)),
        )

    before_payday = bool(_BEFORE_PAYDAY.search(folded))
    if _has_marker(folded, _SUMMARY_MARKERS) or (
        before_payday and re.search(r"\b(?:chi|tieu) (?:duoc )?bao nhieu\b", folded)
    ):
        horizon_date, invalid_horizon = _summary_horizon(text, as_of=as_of)
        explicit_dates, _, _, invalid_date_token = _dates(text)
        if invalid_horizon or invalid_date_token:
            return TextIntent(kind="summary", invalid_fields=("horizon_date",))
        if any(day < as_of for day in explicit_dates):
            return TextIntent(kind="summary", invalid_fields=("horizon_date",))
        if horizon_date is not None and horizon_date < as_of:
            return TextIntent(kind="summary", invalid_fields=("horizon_date",))
        if before_payday and horizon_date is not None:
            return TextIntent(kind="summary", invalid_fields=("horizon_date",))
        return TextIntent(kind="summary", horizon_date=horizon_date, before_payday=before_payday)

    return TextIntent(kind="unknown")


def missing_purchase_fields(intent: TextIntent) -> tuple[str, ...]:
    """Return a stable list of required input fields before any tool call."""
    if intent.purchase is None:
        return ("amount_vnd", "payment_type", "purchase_date", "horizon_date")
    purchase = intent.purchase
    missing = [
        field
        for field, value in (
            ("amount_vnd", purchase.amount_vnd),
            ("payment_type", purchase.payment_type),
            ("purchase_date", purchase.purchase_date),
            ("horizon_date", purchase.horizon_date),
        )
        if value is None
    ]
    if purchase.payment_type == "installment":
        missing.extend(
            field
            for field, value in (
                ("term_months", purchase.term_months),
                ("total_fees_vnd", purchase.total_fees_vnd),
                ("first_due_date", purchase.first_due_date),
            )
            if value is None
        )
    return tuple(dict.fromkeys((*intent.invalid_fields, *missing)))
