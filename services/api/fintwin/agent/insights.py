"""Read-only question intents for the text gateway, and their spoken answers.

Covers ledger metrics (spending, income, net cashflow, savings rate, by
category, compared with the previous period, broken down by category), the
monthly ledger forecast, the projected balance, a profile read-back, comparing
payment options for one purchase, and write requests that only the UI flows
may perform (bill split, reconciliation, profile edit, money transfer).

The rule parser here only recognizes plain, unambiguous phrasings; anything
else is left to the LLM fallback. Formatting functions only print numbers the
typed tools returned (a difference of two returned integers at most); they
never compute a financial result themselves.
"""

from __future__ import annotations

import re
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta

from ..semantic.query import SemanticQuery
from .amount_support import supported_purchase_amount
from .planning import fold_text
from .text_router import (
    CounterpartyArguments,
    GoalAdviceArguments,
    MetricArguments,
    MetricName,
    PaymentType,
    ProfileFocus,
    PurchaseArguments,
    TextIntent,
    UiAction,
)
from .vi_format import format_date, format_vnd

LEDGER_EXPENSE_CATEGORIES = (
    "housing",
    "food",
    "utilities",
    "transport",
    "family_support",
    "education",
    "lifestyle",
    "medical",
    "shopping",
)

CATEGORY_LABELS = {
    "housing": "nhà ở",
    "food": "ăn uống",
    "utilities": "điện nước, tiện ích",
    "transport": "đi lại",
    "family_support": "hỗ trợ gia đình",
    "education": "học tập",
    "lifestyle": "giải trí, sinh hoạt",
    "medical": "y tế",
    "shopping": "mua sắm",
    "salary": "lương",
    "freelance": "thu nhập tự do",
    "allowance": "trợ cấp",
}

METRIC_LABELS: dict[MetricName, str] = {
    "actual_expense": "tổng chi tiêu thực tế",
    "total_income": "tổng thu nhập",
    "net_cashflow": "dòng tiền ròng (thu trừ chi)",
    "savings_rate": "tỷ lệ tiết kiệm",
    "cash_outflow": "tổng tiền ra",
}

PAYMENT_LABELS: dict[str, str] = {
    "cash": "trả thẳng",
    "installment": "trả góp",
    "defer": "hoãn mua",
}

# Folded phrase -> ledger category. Longer phrases first so "tien nha" is not
# read as something shorter.
_CATEGORY_WORDS: tuple[tuple[str, str], ...] = (
    ("an uong", "food"),
    ("do an", "food"),
    ("an ngoai", "food"),
    ("an tiem", "food"),
    ("ca phe", "food"),
    ("tien nha", "housing"),
    ("thue nha", "housing"),
    ("nha o", "housing"),
    ("tien phong", "housing"),
    ("dien nuoc", "utilities"),
    ("tien dien", "utilities"),
    ("tien nuoc", "utilities"),
    ("internet", "utilities"),
    ("di lai", "transport"),
    ("xang xe", "transport"),
    ("tien xang", "transport"),
    ("gia dinh", "family_support"),
    ("bo me", "family_support"),
    ("hoc phi", "education"),
    ("hoc tap", "education"),
    ("giao duc", "education"),
    ("giai tri", "lifestyle"),
    ("vui choi", "lifestyle"),
    ("y te", "medical"),
    ("tien thuoc", "medical"),
    ("kham benh", "medical"),
    ("mua sam", "shopping"),
    ("quan ao", "shopping"),
)

_QUESTION = re.compile(r"bao nhieu|nhieu nhat|thang nao|nhu the nao|ra sao|vao dau|vao gi|the nao")
_MONEY = re.compile(r"\d[\d.,]*\s*(?:trieu|tr|cu|k|nghin|ngan|ty|ti|vnd|dong|d)(?![a-z])")
# A purchase being described: payment wording such as "chuyển khoản một lần"
# is then the payment method, not a transfer request.
_PURCHASE_HINT = re.compile(
    r"(?<![a-z])mua(?! sam)(?![a-z])|chot don|xuong tien|tra thang|tra gop|mot lan|tra dut|(?<![a-z])gia (?:la )?\d"
)
# Safe-to-spend questions belong to the summary intent.
_SUMMARY_CUE = re.compile(r"an toan|co the (?:chi|tieu|xai)|duoc (?:phep )?(?:chi|tieu|xai)|nen (?:chi|tieu)")
_FORECAST_CUE = re.compile(r"du bao|du kien|uoc tinh|uoc luong|se con|se chi|se tieu")
_COMPARE_PREVIOUS = re.compile(r"so (?:voi )?(?:thang|ky) truoc(?: do)?|tang hay giam|giam hay tang")
_BREAKDOWN = re.compile(
    r"theo (?:danh muc|tung muc|tung khoan|loai)|vao dau|vao gi|"
    r"(?:khoan|muc|danh muc) nao (?:nhieu|ton|cao) nhat|nhung khoan nao|nhung muc nao"
)
_MONTH_YEAR = re.compile(
    r"thang\s+(?P<month>0?[1-9]|1[0-2])\s*(?:[/.-]\s*|\s+nam\s+)(?P<year>20\d{2})(?!\d)"
)
_COUNT_CUE = re.compile(r"\b(?:bao\s+nhieu|may)\s+giao\s+dich\b")
_COUNT_PERIOD = re.compile(rf"\b(?:{_MONTH_YEAR.pattern}|thang nay|thang truoc)\b")
_COUNT_CATEGORY = "|".join(re.escape(phrase) for phrase, _ in _CATEGORY_WORDS)
_COUNT_QUESTION = re.compile(
    rf"(?:co\s+)?{_COUNT_CUE.pattern}(?:\s+(?P<direction>chi|thu))?"
    rf"(?:\s+(?:danh muc\s+)?(?P<category>{_COUNT_CATEGORY}))?"
)
_LAST_N_MONTHS = re.compile(r"(?P<n>\d{1,2})\s+thang\s+(?:gan day|gan nhat|qua|vua qua|vua roi|truoc)")
_EXPENSE_CUE = re.compile(r"(?<![a-z])(?:chi|tieu|xai|chi tieu|tieu xai)(?![a-z])")
_PROFILE_CUE = re.compile(
    r"muc tieu (?:cua )?(?:toi|minh|em|tao)\b|(?:toi|minh|em) (?:dang )?co (?:nhung |cac |may )?muc tieu\b|"
    r"ho so (?:tai chinh )?(?:cua )?(?:toi|minh|em)\b|thong tin tai chinh (?:cua )?(?:toi|minh|em)\b|"
    r"xem (?:lai )?ho so\b|quy du phong (?:cua )?(?:toi|minh) (?:la )?bao nhieu\b|quy du tru (?:cua )?(?:toi|minh)\b"
)
_PROFILE_EDIT = re.compile(
    r"(?:sua|cap nhat|doi|thay doi) (?:lai )?(?:ho so|so du|luong|thu nhap|quy du (?:phong|tru))"
    r"|them muc tieu|xoa muc tieu|bo muc tieu"
    r"|\b(?:them|tao|lap|luu|sua|cap nhat|xoa|bo|doi) (?:lai |mot |cai )?quy\b"
)
_PROFILE_OVERVIEW = re.compile(r"\b(?:tinh hinh|tong quan|tom tat|buc tranh) tai chinh\b")
_OWN_FUNDS = re.compile(
    r"\b(?:toi|minh|em) (?:dang |hien )?co (?:nhung |cac )?quy\b|"
    r"\b(?:cac |nhung )?quy (?:hien co|dang co|cua (?:toi|minh|em))\b"
)
_WHO = r"(?:ai|nguoi nao|ben nao|noi nao|doi tuong nao)(?![a-z])"
# Who received the most money: "chuyển nhiều nhất cho ai", "tôi trả tiền cho ai nhiều nhất".
_COUNTERPARTY_PAID = re.compile(
    rf"(?<![a-z])(?:chuyen|tra|gui|chi|tieu|xai|dua)(?![a-z]).*(?<![a-z])(?:cho|vao|den|toi)\s+{_WHO}"
    r"|(?:nguoi|ben|doi tuong) nhan (?:tien )?nhieu nhat"
)
# Who paid the user the most: "tôi nhận tiền nhiều nhất từ ai".
_COUNTERPARTY_EARNED = re.compile(
    rf"(?<![a-z])(?:nhan|kiem|thu)(?![a-z]).*(?<![a-z])tu\s+{_WHO}"
    rf"|(?<![a-z]){_WHO}\s+(?:tra|gui|chuyen)(?: tien)?(?: cho)?(?: (?:toi|minh))?\s+nhieu nhat"
    r"|nguon thu nao nhieu nhat"
)
# Parts of the profile context (debt, assets, insurance, risk...). Order matters: the first
# focus whose pattern matches wins, most specific first.
_PROFILE_FOCUS: tuple[tuple[ProfileFocus, re.Pattern[str]], ...] = (
    ("insurance", re.compile(r"bao hiem")),
    (
        "debt",
        re.compile(
            r"khoan no|du no|(?<![a-z])(?:toi|minh|em|gia dinh)(?: dang)?(?: con)? no(?![a-z])|tien no|"
            r"khoan vay|dang vay|(?<!bao nhieu )tien vay|the tin dung|lai suat|tra no|gap no"
        ),
    ),
    (
        "reserve",
        re.compile(
            r"quy du (?:phong|tru|khan cap).*(?:du chua|co du|du khong|bao nhieu thang|thieu|on khong|an toan)|"
            r"(?:du chua|co du|du khong|thieu).*quy du (?:phong|tru)"
        ),
    ),
    ("assets", re.compile(r"tai san|so tiet kiem|bat dong san|chung khoan|(?<![a-z])vang(?![a-z])|net worth")),
    ("household", re.compile(r"nguoi phu thuoc|tinh trang gia dinh|hoan canh gia dinh|nuoi (?:bo me|con)")),
    (
        "upcoming",
        re.compile(
            r"khoan chi lon|chi phi lon|khoan phai tra (?:trong|sap)|nghia vu tai chinh|su kien (?:lon|sap)|ke hoach lon"
        ),
    ),
    (
        "cashflow",
        re.compile(
            r"(?<!de )dong tien(?![a-z])[^.?]*?(?<![a-z])(?:on dinh|on khong|co on|deu|hut|thieu|bap benh|am)(?![a-z])|"
            r"(?:thu chi|thu nhap|chi tieu)(?![a-z])[^.?]*?(?<![a-z])(?:on dinh|deu|bap benh)(?![a-z])|"
            r"thang nao (?:toi |minh )?(?:hut|am|thieu|chi nhieu hon thu)|"
            r"(?:chi tieu|tieu xai|tieu tien)(?![a-z])[^.?]*?(?<![a-z])(?:qua da|qua tay|qua tran|hoang|vuot thu)(?![a-z])|"
            r"(?<![a-z])(?:tieu hoang|tieu qua tay|chi qua tay)(?![a-z])"
        ),
    ),
    (
        "risk",
        re.compile(
            r"rui ro|suc khoe tai chinh|diem yeu|tai chinh (?:cua )?(?:toi|minh|em)?\s*(?:co |dang )?(?:on|tot|vung|lanh manh|an toan)|"
            r"can (?:chu y|luu y|lo)|dang lo"
        ),
    ),
)
# "Is my financial profile safe?" asks for the risk review; "how much can I safely spend" is the
# summary intent, which has its own cue and a horizon.
_PROFILE_SAFE = re.compile(r"(?:ho so|tai chinh|suc khoe tai chinh)\b.*\ban toan\b")
_SAFE_TO_SPEND = re.compile(r"(?:chi|tieu|xai|mua|dung)\s+(?:bao nhieu\s+)?an toan|muc (?:chi|tieu) an toan|an toan de")
_UI_ONLY: tuple[tuple[re.Pattern[str], UiAction], ...] = (
    (re.compile(r"chia (?:hoa don|bill|tien|tien an|tien nha)"), "bill_split"),
    (re.compile(r"doi soat|khop giao dich|sua giao dich|them giao dich"), "reconciliation"),
    (_PROFILE_EDIT, "profile_edit"),
    (
        re.compile(
            r"chuyen (?:tien|khoan) (?:cho|toi|den|sang|ve)|chuyen \d[\d.,]*\s*(?:trieu|tr|k|cu|nghin)?\s*(?:cho|toi|den|sang)"
            r"|thanh toan (?:hoa don|giup)|nap tien|rut tien"
        ),
        "money_transfer",
    ),
)

# Cues that a sentence the summary rule accepted may really be another read
# question, so the rule reading is not trusted on its own.
_OTHER_READ_CUE = re.compile(
    r"du bao|du kien|uoc tinh|so voi|thu nhap|tiet kiem|danh muc|thang truoc|"
    r"an uong|mua sam|so du du|muc tieu|ho so"
)


def month_bounds(year: int, month: int) -> tuple[date, date]:
    return date(year, month, 1), date(year, month, monthrange(year, month)[1])


def shift_month(day: date, months: int) -> date:
    index = day.year * 12 + day.month - 1 + months
    return date(index // 12, index % 12 + 1, 1)


def previous_period(start: date, end: date) -> tuple[date, date]:
    """The same number of whole months immediately before ``start``."""
    months = (end.year * 12 + end.month) - (start.year * 12 + start.month) + 1
    prev_start = shift_month(start, -months)
    return prev_start, start - timedelta(days=1)


def _metric_name(folded: str) -> MetricName | None:
    if re.search(r"t[iy] le tiet kiem|phan tram tiet kiem|tiet kiem (?:duoc )?bao nhieu phan tram", folded):
        return "savings_rate"
    if re.search(r"dong tien rong|tiet kiem duoc bao nhieu|du ra bao nhieu|con du bao nhieu|thu tru chi", folded):
        return "net_cashflow"
    if re.search(r"thu nhap|kiem duoc|tien vao|thu ve", folded):
        return "total_income"
    if re.search(r"tong tien ra|dong tien ra|tien ra", folded):
        return "cash_outflow"
    if _EXPENSE_CUE.search(folded) or "het bao nhieu" in folded or "ton bao nhieu" in folded:
        return "actual_expense"
    return None


def _category(folded: str) -> str | None:
    found = {code for phrase, code in _CATEGORY_WORDS if phrase in folded}
    return found.pop() if len(found) == 1 else None


def _period(folded: str, *, as_of: date) -> tuple[date, date] | None:
    """Exactly one recognizable whole-month period, else ``None``."""
    found: list[tuple[date, date]] = []
    for match in _MONTH_YEAR.finditer(folded):
        found.append(month_bounds(int(match.group("year")), int(match.group("month"))))
    last_n = _LAST_N_MONTHS.search(folded)
    if last_n:
        n = int(last_n.group("n"))
        if not 1 <= n <= 12:
            return None
        start = shift_month(as_of, -n)
        found.append((start, as_of.replace(day=1) - timedelta(days=1)))
    else:
        if re.search(r"thang truoc(?! nua)", folded):
            previous = shift_month(as_of, -1)
            found.append(month_bounds(previous.year, previous.month))
        if "thang nay" in folded:
            found.append(month_bounds(as_of.year, as_of.month))
    return found[0] if len(set(found)) == 1 else None


def asks_transaction_count(text: str) -> bool:
    return bool(_COUNT_CUE.search(fold_text(text)))


def can_plan_transaction_count(text: str) -> bool:
    """Leave colloquial periods to the planner when no category filter is at risk."""
    folded = fold_text(text)
    return not any(phrase in folded for phrase, _ in _CATEGORY_WORDS)


def parse_transaction_count(text: str, *, as_of: date) -> SemanticQuery | None:
    """Translate a whole-month count without dropping unrecognized filters."""
    folded = " ".join(fold_text(text).strip().rstrip("?.!").split())
    date_match = _COUNT_PERIOD.search(folded)
    if date_match is None or (date_match.start() != 0 and date_match.end() != len(folded)):
        return None
    question = folded[:date_match.start()].strip(" ,") or folded[date_match.end():].strip(" ,")
    match = _COUNT_QUESTION.fullmatch(question)
    period = _period(date_match[0], as_of=as_of)
    if match is None or period is None:
        return None
    direction = match["direction"]
    return SemanticQuery(
        operation="count",
        start_date=period[0].isoformat(),
        end_date=period[1].isoformat(),
        category=_category(match["category"]) if match["category"] else None,
        direction="expense" if direction == "chi" else "income" if direction == "thu" else None,
    )


def parse_insight_intent(text: str, *, as_of: date) -> TextIntent | None:
    """Recognize plain read-only questions; ``None`` leaves the text to other parsers."""
    folded = fold_text(text)
    if not _PURCHASE_HINT.search(folded):
        for pattern, action in _UI_ONLY:
            if pattern.search(folded) and not _QUESTION.search(folded):
                return TextIntent(kind="ui_only", ui_action=action)
    if (
        _PROFILE_SAFE.search(folded)
        and not _SAFE_TO_SPEND.search(folded)
        and not _MONEY.search(folded)
        and not re.search(r"\d", folded)
        and not _PROFILE_EDIT.search(folded)
    ):
        return TextIntent(kind="profile_overview", focus="risk")
    advice = parse_goal_advice(text)
    if advice is not None:
        return TextIntent(kind="goal_advice", advice=advice)
    if _MONEY.search(folded) or _SUMMARY_CUE.search(folded):
        return None
    if re.search(r"(?<![a-z])mua(?! sam)(?![a-z])", folded):
        return None
    if not _PROFILE_EDIT.search(folded):
        paid = bool(_COUNTERPARTY_PAID.search(folded))
        earned = bool(_COUNTERPARTY_EARNED.search(folded))
        if paid != earned:
            period = _period(folded, as_of=as_of)
            return TextIntent(
                kind="counterparty_rank",
                counterparty=CounterpartyArguments(
                    direction="expense" if paid else "income",
                    period_start=period[0] if period else None,
                    period_end=period[1] if period else None,
                    category=_category(folded) if paid else None,
                ),
            )
        for focus, pattern in _PROFILE_FOCUS:
            if pattern.search(folded):
                return TextIntent(kind="profile_overview", focus=focus)
    if _PROFILE_CUE.search(folded) and not _PROFILE_EDIT.search(folded):
        return TextIntent(kind="profile")
    if not _PROFILE_EDIT.search(folded):
        if _OWN_FUNDS.search(folded):
            return TextIntent(kind="profile_overview", focus="funds")
        if _PROFILE_OVERVIEW.search(folded):
            return TextIntent(kind="profile_overview", focus="overview")
    if not _QUESTION.search(folded):
        return None
    if _FORECAST_CUE.search(folded):
        if "so du" in folded:
            return TextIntent(kind="balance_forecast")
        if re.search(r"chi tieu|tieu|chi|thu nhap", folded):
            return TextIntent(kind="spending_forecast")
        return None
    metric = _metric_name(folded)
    if metric is None:
        return None
    compare = bool(_COMPARE_PREVIOUS.search(folded))
    period_text = _COMPARE_PREVIOUS.sub(" ", folded)
    period = _period(period_text, as_of=as_of)
    # Preserve the requested dimension independently of the metric/category.
    monthly = bool(re.search(r"thang nao|(?:theo|tung|moi) thang", folded))
    ranking = None
    if monthly:
        if re.search(r"(?:nhieu|cao|lon|ton(?: tien)?) nhat", folded):
            ranking = "max"
        elif re.search(r"(?:it|thap|nho) nhat", folded):
            ranking = "min"
        years = {int(year) for year in re.findall(r"\bnam (20\d{2})\b", folded)}
        if "nam nay" in folded:
            years.add(as_of.year)
        if "nam truoc" in folded:
            years.add(as_of.year - 1)
        if len(years) == 1 and period is None:
            year = years.pop()
            period = (date(year, 1, 1), date(year, 12, 31))
    if period is None and not monthly:
        return None
    category = _category(folded) if metric == "actual_expense" else None
    breakdown = not monthly and metric == "actual_expense" and category is None and bool(_BREAKDOWN.search(folded))
    return TextIntent(
        kind="metric",
        metric=MetricArguments(
            metric=metric,
            period_start=period[0] if period else None,
            period_end=period[1] if period else None,
            category=category,
            compare_previous=compare and not breakdown and not monthly,
            breakdown=breakdown,
            group_by="month" if monthly else None,
            ranking=ranking,
        ),
    )


def has_other_read_cue(text: str) -> bool:
    return bool(_OTHER_READ_CUE.search(fold_text(text)))


_OPTION_FAMILIES = (
    re.compile(r"tra thang|tra dut|tien mat|mot lan|thanh toan (?:het|luon|ngay|full)|mua (?:luon|ngay)"),
    re.compile(r"(?<![a-z])gop(?![a-z])"),
    re.compile(r"(?<![a-z])hoan|(?<![a-z])doi (?:toi|den|sang|qua)|de (?:sau|thang|den|toi)|lui (?:lai|sang|toi)|cho (?:toi|den)"),
)


def has_compare_cue(text: str) -> bool:
    """A purchase sentence that weighs payment options against each other."""
    folded = fold_text(text)
    if re.search(r"so sanh|loi hon|nen chon|tot hon|cai nao|phuong an nao|cach nao|on hon|on nhat", folded):
        return True
    families = sum(1 for family in _OPTION_FAMILIES if family.search(folded))
    return " hay " in f" {folded} " and families >= 2


# ---------------------------------------------------------------------------
# compare_payment
# ---------------------------------------------------------------------------


def _add_months(day: date, months: int) -> date:
    index = day.year * 12 + day.month - 1 + months
    year, month = index // 12, index % 12 + 1
    return date(year, month, min(day.day, monthrange(year, month)[1]))


@dataclass(frozen=True)
class CompareInputs:
    """Resolved inputs for comparing payment options of one purchase.

    ``assumed`` lists the fields the server defaulted, so the reply can say so.
    """

    options: tuple[PaymentType, ...]
    amount_vnd: int
    purchase_date: date
    horizon_date: date
    term_months: int | None
    total_fees_vnd: int | None
    first_due_date: date | None
    defer_date: date | None
    assumed: tuple[str, ...]


def resolve_compare_inputs(
    intent: TextIntent, *, as_of: date
) -> tuple[CompareInputs | None, tuple[str, ...]]:
    """Return the inputs, or the fields the user still has to state.

    Amount, installment term and fees, and the defer date must come from the
    user. The purchase date (today), first due date (one month after purchase)
    and horizon (the later of three months and the installment term after
    purchase, and at least a month after a deferred purchase) are defaulted and
    reported, because a comparison only needs a common window.
    """
    purchase = intent.purchase or PurchaseArguments(None, None, None, None, None, None, None)
    options = tuple(dict.fromkeys(intent.options))
    missing: list[str] = []
    if len(options) < 2:
        missing.append("options")
    if purchase.amount_vnd is None:
        missing.append("amount_vnd")
    if "installment" in options:
        if purchase.term_months is None:
            missing.append("term_months")
        if purchase.total_fees_vnd is None:
            missing.append("total_fees_vnd")
    if "defer" in options and intent.defer_date is None:
        missing.append("defer_date")
    if missing:
        return None, tuple(missing)
    assert purchase.amount_vnd is not None
    assumed: list[str] = []
    purchase_date = purchase.purchase_date
    if purchase_date is None:
        purchase_date = as_of
        assumed.append("purchase_date")
    first_due = purchase.first_due_date
    if "installment" in options and first_due is None:
        first_due = _add_months(purchase_date, 1)
        assumed.append("first_due_date")
    horizon = purchase.horizon_date
    if horizon is None:
        months = max(3, purchase.term_months or 0) if "installment" in options else 3
        horizon = _add_months(purchase_date, months)
        if intent.defer_date is not None:
            horizon = max(horizon, _add_months(intent.defer_date, 1))
        assumed.append("horizon_date")
    return (
        CompareInputs(
            options=options,
            amount_vnd=purchase.amount_vnd,
            purchase_date=purchase_date,
            horizon_date=horizon,
            term_months=purchase.term_months if "installment" in options else None,
            total_fees_vnd=purchase.total_fees_vnd if "installment" in options else None,
            first_due_date=first_due if "installment" in options else None,
            defer_date=intent.defer_date if "defer" in options else None,
            assumed=tuple(assumed),
        ),
        (),
    )


def compare_request_data(inputs: CompareInputs, option: PaymentType) -> dict[str, object]:
    data: dict[str, object] = {
        "amount_vnd": inputs.amount_vnd,
        "payment_type": option,
        "purchase_date": inputs.defer_date if option == "defer" else inputs.purchase_date,
        "horizon_date": inputs.horizon_date,
    }
    if option == "installment":
        data.update(
            term_months=inputs.term_months,
            total_fees_vnd=inputs.total_fees_vnd,
            first_due_date=inputs.first_due_date,
        )
    return data


_COMPARE_FIELD_LABELS = {
    "options": "hai cách trả muốn so sánh (trả thẳng, trả góp hoặc hoãn mua)",
    "amount_vnd": "giá món đồ bằng VND",
    "term_months": "số tháng trả góp",
    "total_fees_vnd": "tổng phí trả góp (nói 0 nếu không mất phí)",
    "defer_date": "ngày định hoãn mua tới",
}


def compare_missing_text(missing: tuple[str, ...]) -> str:
    fields = ", ".join(_COMPARE_FIELD_LABELS.get(field, field) for field in missing)
    return f"Để so sánh các cách trả, bạn cho mình biết thêm {fields}. Mình chưa mô phỏng gì."


def compare_inputs_text(inputs: CompareInputs) -> str:
    parts = [
        f"giá {format_vnd(inputs.amount_vnd, channel='text')}",
        "so sánh " + " với ".join(PAYMENT_LABELS[o] for o in inputs.options),
    ]
    parts.append(f"ngày mua {format_date(inputs.purchase_date, channel='text')}")
    if inputs.term_months is not None:
        assert inputs.total_fees_vnd is not None
        parts.append(
            f"góp {inputs.term_months} tháng, tổng phí "
            f"{format_vnd(inputs.total_fees_vnd, channel='text')}"
        )
    if inputs.first_due_date is not None:
        parts.append(f"kỳ đầu {format_date(inputs.first_due_date, channel='text')}")
    if inputs.defer_date is not None:
        parts.append(f"hoãn tới {format_date(inputs.defer_date, channel='text')}")
    parts.append(f"tính đến {format_date(inputs.horizon_date, channel='text')}")
    text = "Mình hiểu yêu cầu là: " + ", ".join(parts) + ". "
    if inputs.assumed:
        labels = {
            "purchase_date": "ngày mua là hôm nay",
            "first_due_date": "kỳ góp đầu sau ngày mua một tháng",
            "horizon_date": "mốc tính đến như trên",
        }
        text += "Mình tạm giả định " + ", ".join(labels[field] for field in inputs.assumed) + "; bạn có thể nói lại nếu khác. "
    return text


def compare_result_text(options: list[dict[str, object]]) -> str:
    """Describe stored simulation results; only ranks the returned integers."""
    lines = []
    for option in options:
        result = option["result"]
        assert isinstance(result, dict)
        lines.append(
            f"{PAYMENT_LABELS.get(str(result['payment_type']), str(result['payment_type']))}: "
            f"tổng chi phí {format_vnd(result['total_cost_vnd'], channel='text')}, số dư thấp nhất "
            f"{format_vnd(result['minimum_balance_vnd'], channel='text')}, thiếu so với quỹ dự trữ "
            f"{format_vnd(result['reserve_shortfall_vnd'], channel='text')}"
        )
    results = [option["result"] for option in options]
    cheapest = min(results, key=lambda r: r["total_cost_vnd"])  # type: ignore[index]
    safest = max(results, key=lambda r: r["minimum_balance_vnd"])  # type: ignore[index]
    text = "Theo mô phỏng: " + "; ".join(lines) + ". "
    cheapest_label = PAYMENT_LABELS.get(str(cheapest["payment_type"]))  # type: ignore[index]
    safest_label = PAYMENT_LABELS.get(str(safest["payment_type"]))  # type: ignore[index]
    if sum(1 for r in results if r["total_cost_vnd"] == cheapest["total_cost_vnd"]) == 1:  # type: ignore[index]
        text += f"Tốn ít tiền nhất là {cheapest_label}. "
    if sum(1 for r in results if r["minimum_balance_vnd"] == safest["minimum_balance_vnd"]) == 1:  # type: ignore[index]
        text += f"Để lại khoản đệm an toàn hơn (số dư lúc thấp nhất cao hơn) là {safest_label}. "
    return text + "Mình chưa tạo bản nháp nào."


# ---------------------------------------------------------------------------
# Metric answers
# ---------------------------------------------------------------------------


def period_label(start: date, end: date) -> str:
    if start.day == 1 and (start.year, start.month) == (end.year, end.month):
        return f"tháng {start.month:02d}/{start.year}"
    return f"giai đoạn từ {start.month:02d}/{start.year} đến {end.month:02d}/{end.year}"


def _value_text(metric: MetricName, value: float | None) -> str:
    if metric == "savings_rate":
        if value is None:
            return "không xác định (không có thu nhập trong kỳ)"
        return f"{round(float(value) * 100, 1):g}%"
    return f"{int(value or 0):,} VND"


def metric_subject(arguments: MetricArguments) -> str:
    subject = METRIC_LABELS[arguments.metric]
    if arguments.category is not None:
        subject += f" cho {CATEGORY_LABELS.get(arguments.category, arguments.category)}"
    return subject


def metric_answer_text(
    arguments: MetricArguments,
    value: float | None,
    *,
    previous: tuple[date, date, int | float | None] | None = None,
    groups: list[tuple[str, int]] | None = None,
) -> str:
    assert arguments.period_start is not None and arguments.period_end is not None
    label = period_label(arguments.period_start, arguments.period_end)
    if arguments.group_by == "month":
        if not groups:
            return f"Chưa có dữ liệu theo tháng trong {label} để so sánh."
        if arguments.ranking:
            extreme = (max if arguments.ranking == "max" else min)(amount for _, amount in groups)
            winners = [key for key, amount in groups if amount == extreme]
            months = ", ".join(f"{key[5:7]}/{key[:4]}" for key in winners)
            rank_label = "cao nhất" if arguments.ranking == "max" else "thấp nhất"
            if len(winners) == len(groups) and len(groups) > 1:
                answer = (
                    f"Các tháng {months} đều có {metric_subject(arguments)} bằng nhau: "
                    f"{_value_text(arguments.metric, extreme)} mỗi tháng; không có một tháng {rank_label} riêng."
                )
            else:
                answer = (
                    f"Tháng {months} có {metric_subject(arguments)} {rank_label}: "
                    f"{_value_text(arguments.metric, extreme)}"
                    + (" mỗi tháng (đồng hạng)." if len(winners) > 1 else ".")
                )
        else:
            answer = f"{metric_subject(arguments).capitalize()} theo tháng: " + "; ".join(
                f"{key[5:7]}/{key[:4]}: {_value_text(arguments.metric, amount)}" for key, amount in groups
            ) + "."
        return f"Trong {label}, {answer[0].lower() + answer[1:]} Đây là dữ liệu giao dịch tổng hợp mô phỏng."
    text = (
        f"Trong {label}, {metric_subject(arguments)} ghi nhận trong dữ liệu giao dịch tổng hợp "
        f"mô phỏng là {_value_text(arguments.metric, value)}."
    )
    if previous is not None:
        prev_start, prev_end, prev_value = previous
        prev_label = period_label(prev_start, prev_end)
        text += f" Kỳ trước ({prev_label}) là {_value_text(arguments.metric, prev_value)}"
        if arguments.metric != "savings_rate" and value is not None and prev_value is not None:
            delta = int(value) - int(prev_value)
            if delta == 0:
                text += ", không đổi."
            else:
                text += f", {'tăng' if delta > 0 else 'giảm'} {abs(delta):,} VND."
        else:
            text += "."
    if groups:
        top = sorted(groups, key=lambda item: item[1], reverse=True)[:3]
        listed = ", ".join(f"{CATEGORY_LABELS.get(key, key)} {amount:,} VND" for key, amount in top)
        text += f" Nhiều nhất là: {listed}."
    return text


def ui_only_text(action: UiAction | None) -> str:
    if action == "bill_split":
        return (
            "Chia hóa đơn cần chọn đúng giao dịch và từng phần của mỗi người, nên bạn làm ở mục "
            "Chia hóa đơn trên màn hình rồi bấm xác nhận. Mình không tạo hay lưu gì qua lời nói."
        )
    if action == "reconciliation":
        return (
            "Đối soát hoặc sửa giao dịch được làm ở mục Đối soát trên màn hình và chỉ lưu khi bạn "
            "bấm xác nhận. Mình không tạo hay lưu gì qua lời nói."
        )
    if action == "profile_edit":
        return (
            "Để sửa hồ sơ (số dư, thu chi định kỳ, mục tiêu), bạn mở mục Hồ sơ trên màn hình, sửa "
            "rồi bấm xác nhận. Mình không đổi hồ sơ qua lời nói."
        )
    return (
        "FinTwin chỉ mô phỏng và lập kế hoạch, không chuyển tiền hay thanh toán. "
        "Mình không thực hiện giao dịch nào."
    )


# ---------------------------------------------------------------------------
# Counterparty answers
# ---------------------------------------------------------------------------

COUNTERPARTY_KIND_LABELS = {
    "person": "cá nhân",
    "merchant": "cửa hàng",
    "utility": "tiện ích",
    "bank": "ngân hàng",
    "employer": "nơi làm việc",
    "client": "khách hàng",
    "institution": "tổ chức",
}


def _share_text(share_bp: int) -> str:
    """Basis points as a percent, copied from the server figure (no new arithmetic)."""
    return f"{share_bp // 100},{share_bp % 100:02d}%".replace(",00%", "%")


def counterparty_answer_text(result: dict[str, object], *, label: str, note: str = "") -> str:
    """Describe a ``top_counterparties`` result; prints only the figures the tool returned."""
    income = result["direction"] == "income"
    groups = result["groups"]
    assert isinstance(groups, list)
    if not groups:
        return (
            f"{note}Trong {label}, mình không thấy khoản {'thu' if income else 'chi'} nào "
            "gắn với một bên nhận trong dữ liệu giao dịch mô phỏng."
        )
    lines = "; ".join(
        f"{item['alias']} ({COUNTERPARTY_KIND_LABELS.get(str(item['kind']), item['kind'])}) "
        f"{format_vnd(int(item['amount_vnd']), channel='text')}, {_share_text(int(item['share_bp']))} "
        f"tổng {'thu' if income else 'chi'}, {item['transactions']} giao dịch"
        for item in groups
    )
    head = "nguồn thu nhiều nhất" if income else "bạn chi nhiều nhất cho"
    text = (
        f"{note}Trong {label}, {head}: {lines}. "
        f"Tổng {'thu' if income else 'chi'} trong kỳ là {format_vnd(int(result['total_vnd']), channel='text')}"
    )
    unattributed = int(result["unattributed_vnd"])
    if unattributed > 0:
        text += f", trong đó {format_vnd(unattributed, channel='text')} chưa rõ bên nhận"
    return (
        text
        + ". Số tiền là tổng gộp theo giao dịch (chưa trừ hoàn tiền), không tính chuyển giữa các "
        "tài khoản của bạn; tên bên nhận là bí danh mô phỏng."
    )


# ---------------------------------------------------------------------------
# Goal advice ("làm sao để dòng tiền đủ mạnh để mua X giá Y")
# ---------------------------------------------------------------------------


_ADVICE_CUE = re.compile(
    r"lam sao|lam the nao|lam cach nao|nen lam gi|can lam gi|co chiu noi|co kham noi|co du suc|"
    r"co du tien|can chuan bi|(?:can|phai) (?:de danh|tiet kiem|gom|danh dum) bao nhieu|moi thang can|"
    r"de (?:dong tien |tai chinh )?(?:manh|vung|on dinh|khoe|an toan)|thuc su (?:manh|vung|on)"
)
_GOAL_SUBJECT = re.compile(r"(?<![a-z])(?:mua|muc tieu|tiet kiem|danh dum|gom)(?![a-z])")
_TARGET_MONTHS = re.compile(r"(?:trong|sau|trong vong)\s+(\d{1,3})\s+thang(?! truoc| qua| gan)")
# Payment wording means a concrete purchase: the purchase and compare flows own those.
_PAYMENT_WORDING = re.compile(r"tra gop|tra thang|tra dut|so sanh|mot lan|hoan (?:mua|lai)|loi hon")


# Verbs that ask for a write: advice never answers those, the profile editor or planning does.
_SAVE_REQUEST = re.compile(
    r"(?<![a-z])luu(?![a-z])|ghi (?:lai|nhan|vao)|vao ho so|"
    r"(?:tao|lap|them) (?:vao )?(?:muc tieu|ban nhap|ke hoach)|(?:xac nhan|dong y)(?![a-z])"
)
# Extra phrasings that make a stated amount a request for advice, used to send the turn to the model.
_ADVICE_PHRASING = re.compile(r"ganh noi|ra sao|thay sao|co on khong|co kip khong")


def has_advice_cue(text: str) -> bool:
    folded = fold_text(text)
    return bool(_ADVICE_CUE.search(folded) or _ADVICE_PHRASING.search(folded))


def parse_term_months(text: str) -> tuple[int | None, int | None]:
    """``(valid term, rejected term)`` from "trong N tháng"; an out-of-range N is rejected, not defaulted."""
    match = _TARGET_MONTHS.search(fold_text(text))
    if match is None:
        return None, None
    value = int(match.group(1))
    return (value, None) if 1 <= value <= 120 else (None, value)


def parse_goal_advice(text: str) -> GoalAdviceArguments | None:
    """Rule reading of a question about funding one amount with the person's cashflow.

    This is only the fallback and a hint: the model reading takes precedence when available.
    """
    folded = fold_text(text)
    if not _ADVICE_CUE.search(folded) or not _GOAL_SUBJECT.search(folded):
        return None
    if _PAYMENT_WORDING.search(folded) or _PROFILE_EDIT.search(folded) or _SAVE_REQUEST.search(folded):
        return None
    amount = supported_purchase_amount(text)
    if amount is None:
        return None
    target, rejected = parse_term_months(text)
    return GoalAdviceArguments(amount_vnd=amount, target_months=target, rejected_target_months=rejected)
