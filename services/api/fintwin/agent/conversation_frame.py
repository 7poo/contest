"""Short-lived purchase/compare frame so follow-up turns keep their context.

Outside the planning workflow every agent turn used to be read on its own, so
"mua laptop 25 triệu trả góp" followed by "12 tháng, phí 0 đồng" lost the
price. This module keeps one typed frame per session (see
``docs/agent-README.md`` section 4.1) and merges a follow-up into it.

Rules that keep money handling strict:

- The frame stores typed slots only, never raw user text.
- A slot comes from the user (verified in the turn it was said), or from an
  announced default. Amounts and fees come from ``supported_purchase_amount``
  / ``supported_fee_amount`` of the turn that stated them; a new amount the
  checker cannot confirm is asked for again, never replaced by the old one.
- A frame is bound to ``(snapshot_id, base_version)``; a profile change voids
  it. It also expires after a few unrelated turns or a short TTL.
- ``create_draft`` is never carried over: only the current text can ask for a
  draft.

The store is in-process (like ``TurnReplay``), so it only works for the
single-process demo gateway.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, replace
from datetime import date
from threading import Lock
from typing import Literal

from .amount_support import supported_fee_amount, supported_purchase_amount
from .insights import has_compare_cue
from .planning import fold_text
from .text_router import PaymentType, PurchaseArguments, TextIntent, read_installment_term
from .vi_format import format_date, format_vnd

SlotSource = Literal["user", "default"]

FRAME_TURNS = 4
_TTL_SECONDS = 900
_CAPACITY = 1024

_SLOT_FIELDS = (
    "amount_vnd",
    "payment_type",
    "purchase_date",
    "horizon_date",
    "term_months",
    "total_fees_vnd",
    "first_due_date",
    "options",
    "defer_date",
)


@dataclass(frozen=True)
class PurchaseFrame:
    """Typed slots of the purchase being discussed; ``options`` >= 2 means compare."""

    snapshot_id: str
    base_version: int
    amount_vnd: int | None = None
    payment_type: PaymentType | None = None
    purchase_date: date | None = None
    horizon_date: date | None = None
    term_months: int | None = None
    total_fees_vnd: int | None = None
    first_due_date: date | None = None
    options: tuple[PaymentType, ...] = ()
    defer_date: date | None = None
    turns_left: int = FRAME_TURNS
    sources: tuple[tuple[str, SlotSource], ...] = ()

    def source(self, field: str) -> SlotSource | None:
        return dict(self.sources).get(field)


@dataclass
class _Entry:
    frame: PurchaseFrame
    expires_at: float


class FrameStore:
    """One active purchase frame per session, bounded in time and size."""

    def __init__(self, *, ttl_seconds: float = _TTL_SECONDS, capacity: int = _CAPACITY) -> None:
        self._ttl = ttl_seconds
        self._capacity = capacity
        self._lock = Lock()
        self._frames: dict[str, _Entry] = {}

    def _purge(self, now: float) -> None:
        for key, entry in list(self._frames.items()):
            if entry.expires_at <= now:
                del self._frames[key]

    def get(self, session_id: str, *, snapshot_id: str, base_version: int) -> PurchaseFrame | None:
        """The live frame for this profile version; a stale one is dropped."""
        now = time.monotonic()
        with self._lock:
            self._purge(now)
            entry = self._frames.get(session_id)
            if entry is None:
                return None
            frame = entry.frame
            if (
                frame.snapshot_id != snapshot_id
                or frame.base_version != base_version
                or frame.turns_left <= 0
            ):
                del self._frames[session_id]
                return None
            return frame

    def save(self, session_id: str, frame: PurchaseFrame) -> None:
        now = time.monotonic()
        with self._lock:
            self._purge(now)
            if session_id not in self._frames and len(self._frames) >= self._capacity:
                # Memory is a convenience: evict the oldest frame, never fail a turn.
                oldest = min(self._frames, key=lambda key: self._frames[key].expires_at)
                del self._frames[oldest]
            self._frames[session_id] = _Entry(frame, now + self._ttl)

    def clear(self, session_id: str) -> None:
        with self._lock:
            self._frames.pop(session_id, None)

    def tick(self, session_id: str) -> None:
        """Count one turn that did not use the frame; drop it when used up."""
        with self._lock:
            entry = self._frames.get(session_id)
            if entry is None:
                return
            left = entry.frame.turns_left - 1
            if left <= 0:
                del self._frames[session_id]
            else:
                entry.frame = replace(entry.frame, turns_left=left)


# ---------------------------------------------------------------------------
# Deterministic slot reading for short follow-ups (folded text)
# ---------------------------------------------------------------------------

_TERM = re.compile(r"(?<!\d)(?P<months>\d{1,2})\s*(?:thang|ky)(?![a-z])")
_CASH = re.compile(
    r"tra thang|tra dut|tra het|tra luon|tien mat|(?:tra )?mot lan|thanh toan (?:het|luon|ngay|full)"
)
_INSTALLMENT = re.compile(r"(?:tra )?(?<![a-z])gop(?![a-z])(?: hang thang)?")
_DEFER = re.compile(r"tri hoan|(?<![a-z])hoan(?: mua)?(?![a-z])|mua sau")
_MONEY = re.compile(r"\d[\d.,]*\s*(?:trieu|tr|cu|k|nghin|ngan|ty|ti|vnd|dong|d)(?![a-z])")
_FEE_CUE = re.compile(r"(?<![a-z])phi(?![a-z])")
_FEE_CLAUSE = re.compile(
    r"(?:tong )?(?:le |tien )?phi(?: tra gop)?\s*(?:la |bang |: ?)?"
    r"(?:\d[\d.,]*\s*(?:trieu|tr|cu|k|nghin|ngan|vnd|dong|d)(?![a-z])|0(?![\d.,])|khong(?: dong)?)"
)
_ZERO_FEE = re.compile(r"mien phi|khong(?: co| mat| tinh)? phi|0 phi")
# "Thế còn X thì sao?", "so với X": weigh the new option against the frame's.
_COMPARE_FOLLOWUP = re.compile(
    r"so sanh|so voi|the con|con neu|thi sao|the nao|nao hon|loi hon|tot hon|hay hon|on hon"
)
_NEW_PURCHASE = re.compile(r"(?<![a-z])mua(?! sam| sau)(?![a-z])")
# Words that may surround slots in a follow-up without adding a request.
_FILLER = frozenset(
    {
        "the", "con", "thi", "sao", "vay", "neu", "nhu", "nao", "nhe", "nha", "a", "ah", "oi",
        "di", "voi", "va", "la", "minh", "toi", "em", "muon", "chon", "ok", "u", "um", "hay",
        "hoac", "thu", "doi", "sang", "thanh", "lai", "cung", "duoc", "khong", "trong", "tra",
        "han", "ky", "thoi", "luon", "nhi", "ha", "roi", "chu", "vi", "kieu", "theo", "cach",
        "phuong", "an",
        # Hedges around a price: kept so the price is read, then rejected as unconfirmed.
        "khoang", "tam", "chung", "xap", "xi", "gan",
    }
)
# Date wording the rule parser may not resolve; a date we could not read is
# asked for, never silently defaulted.
_DATE_CUE = re.compile(
    r"20\d{2}-\d{1,2}|tinh (?:den|toi)|xem (?:den|toi)|(?<![a-z])mung(?![a-z])|ngay \d|"
    r"(?:thang|tuan|nam) (?:sau|toi)|cuoi (?:thang|nam|tuan)|dau (?:thang|nam)|ngay mai"
)
_FIRST_DUE_CUE = re.compile(r"ky dau|den han dau|ngay dong dau")


def mentions_date(text: str) -> bool:
    """Whether the text has date wording the rule parser may misassign."""
    return bool(_DATE_CUE.search(fold_text(text)))


@dataclass(frozen=True)
class _Slots:
    term_months: int | None
    term_mentioned: bool
    types: tuple[PaymentType, ...]
    compare_cue: bool
    fee_mentioned: bool
    price_mentioned: bool
    only_slots: bool


def _read_slots(text: str) -> _Slots:
    folded = fold_text(text)
    rest = folded
    found = False

    def consume(pattern: re.Pattern[str]) -> list[re.Match[str]]:
        nonlocal rest, found
        matches = list(pattern.finditer(rest))
        if matches:
            found = True
            rest = pattern.sub(" ", rest)
        return matches

    fee_mentioned = bool(_FEE_CUE.search(folded) or _ZERO_FEE.search(folded))
    consume(_ZERO_FEE)
    consume(_FEE_CLAUSE)
    price_mentioned = bool(_MONEY.search(rest))
    consume(_MONEY)
    consume(_TERM)
    term_mentioned, term = read_installment_term(text)
    types: list[PaymentType] = []
    for pattern, kind in ((_CASH, "cash"), (_INSTALLMENT, "installment"), (_DEFER, "defer")):
        if consume(pattern):
            types.append(kind)  # type: ignore[arg-type]
    # Comparison wording alone ("thế nào?") is not a slot.
    compare_cue = bool(_COMPARE_FOLLOWUP.search(folded))
    rest = _COMPARE_FOLLOWUP.sub(" ", rest)
    words = re.findall(r"[a-z0-9]+", rest)
    return _Slots(
        term_months=term,
        term_mentioned=term_mentioned,
        types=tuple(types),
        compare_cue=compare_cue,
        fee_mentioned=fee_mentioned,
        price_mentioned=price_mentioned,
        only_slots=found and all(word in _FILLER for word in words),
    )


def _frame_types(frame: PurchaseFrame) -> tuple[PaymentType, ...]:
    if len(frame.options) >= 2:
        return frame.options
    return (frame.payment_type,) if frame.payment_type else ()


def merge_followup_with_sources(
    frame: PurchaseFrame | None, intent: TextIntent, text: str, as_of: date
) -> tuple[TextIntent, dict[str, SlotSource]] | None:
    """``merge_followup`` plus where each slot of the result came from."""
    if frame is None or frame.turns_left <= 0:
        return None
    if intent.kind not in ("unknown", "purchase", "compare_payment"):
        return None
    slots = _read_slots(text)
    if intent.kind == "unknown" and not slots.only_slots:
        return None
    folded = fold_text(text)
    current = intent.purchase or PurchaseArguments(None, None, None, None, None, None, None)
    stated_amount = supported_purchase_amount(text)
    # The simple intent parser can label a grouped, formatted fee as an
    # unparsed purchase amount. A fee-only follow-up must still keep the
    # supported purchase amount already stored in the frame.
    price_mentioned = slots.price_mentioned or (
        "amount_vnd" in intent.invalid_fields and not slots.fee_mentioned
    )
    if (
        intent.kind == "purchase"
        and stated_amount is not None
        and stated_amount != frame.amount_vnd
        and _NEW_PURCHASE.search(folded)
    ):
        # "Mua điện thoại 10 triệu ..." is a new purchase, not a follow-up.
        return None

    sources: dict[str, SlotSource] = {}

    def from_frame(field: str, value: object) -> object:
        source = frame.source(field)
        if value is not None and source is not None:
            sources[field] = source
        return value

    amount: int | None
    if stated_amount is not None:
        amount, sources["amount_vnd"] = stated_amount, "user"
    elif price_mentioned:
        amount = None  # an amount was said but not confirmed: ask again
    else:
        amount = from_frame("amount_vnd", frame.amount_vnd)  # type: ignore[assignment]

    mentioned: list[PaymentType] = list(slots.types)
    if current.payment_type is not None:
        mentioned.append(current.payment_type)
    mentioned.extend(intent.options)
    mentioned = list(dict.fromkeys(mentioned))
    compare_cue = slots.compare_cue or has_compare_cue(text) or intent.kind == "compare_payment"
    previous = _frame_types(frame)
    options: tuple[PaymentType, ...]
    if len(mentioned) >= 2:
        options = tuple(mentioned)
    elif mentioned:
        if compare_cue and previous:
            options = tuple(dict.fromkeys((*previous, mentioned[0])))
        else:
            options = (mentioned[0],)
    else:
        options = previous
    if mentioned:
        sources["payment_type"] = "user"
    elif options:
        sources["payment_type"] = frame.source("payment_type") or "user"
    installment = "installment" in options

    term = slots.term_months if slots.term_mentioned else current.term_months
    if term is not None:
        sources["term_months"] = "user"
    elif installment and not slots.term_mentioned:
        term = from_frame("term_months", frame.term_months)  # type: ignore[assignment]

    fee = supported_fee_amount(text)
    if fee is not None:
        sources["total_fees_vnd"] = "user"
    elif slots.fee_mentioned:
        fee = None  # a fee was said but not confirmed: ask again
    elif installment:
        fee = from_frame("total_fees_vnd", frame.total_fees_vnd)  # type: ignore[assignment]

    def pick_date(field: str, value: date | None, saved: date | None) -> date | None:
        if value is not None:
            sources[field] = "user"
            return value
        if saved is not None and saved >= as_of and frame.source(field) == "user":
            sources[field] = "user"
            return saved
        return None

    purchase_date = pick_date("purchase_date", current.purchase_date, frame.purchase_date)
    horizon_date = pick_date("horizon_date", current.horizon_date, frame.horizon_date)
    first_due = (
        pick_date("first_due_date", current.first_due_date, frame.first_due_date)
        if installment
        else None
    )
    defer_date = intent.defer_date or (
        frame.defer_date
        or (frame.purchase_date if frame.payment_type == "defer" else None)
    )

    if len(options) >= 2:
        if "defer" in options and defer_date is not None and purchase_date == defer_date:
            purchase_date = None
        merged = TextIntent(
            kind="compare_payment",
            purchase=PurchaseArguments(
                amount_vnd=amount,
                payment_type=None,
                purchase_date=purchase_date,
                horizon_date=horizon_date,
                term_months=term if installment else None,
                total_fees_vnd=fee if installment else None,
                first_due_date=first_due,
            ),
            options=options,
            defer_date=defer_date if "defer" in options else None,
            create_draft=False,
            invalid_fields=intent.invalid_fields,
        )
        return merged, sources
    payment_type = options[0] if options else None
    if payment_type == "defer" and purchase_date is None and defer_date is not None:
        purchase_date = defer_date
    merged = TextIntent(
        kind="purchase",
        purchase=PurchaseArguments(
            amount_vnd=amount,
            payment_type=payment_type,
            purchase_date=purchase_date,
            horizon_date=horizon_date,
            term_months=term if installment else None,
            total_fees_vnd=fee if installment else None,
            first_due_date=first_due,
        ),
        create_draft=intent.create_draft if intent.kind == "purchase" else False,
        invalid_fields=intent.invalid_fields,
    )
    return merged, sources


def merge_followup(
    frame: PurchaseFrame | None, intent: TextIntent, text: str, as_of: date
) -> TextIntent | None:
    """Read ``intent`` as a follow-up of ``frame``, or ``None`` if it is not one.

    (a) A purchase/compare intent gets its missing slots from the frame.
    (b) An ``unknown`` intent counts only when the text is nothing but slots
        (term, fee, payment type, price) and filler words.
    (c) A price in the text replaces the frame's only when
        ``supported_purchase_amount`` confirms it; an unconfirmed one clears it.
    (d) "Thế còn trả thẳng thì sao?" / "so với trả góp" compares the frame's
        payment type with the new one.
    """
    result = merge_followup_with_sources(frame, intent, text, as_of)
    return result[0] if result is not None else None


def frame_from_intent(
    intent: TextIntent,
    *,
    snapshot_id: str,
    base_version: int,
    sources: dict[str, SlotSource] | None = None,
) -> PurchaseFrame | None:
    """Remember the slots of the purchase/compare intent a turn actually used.

    Callers must only pass amounts and fees that were verified against a user
    turn; defaulted dates are not stored (they are recomputed next turn).
    """
    if intent.kind not in ("purchase", "compare_payment") or intent.purchase is None:
        return None
    purchase = intent.purchase
    sources = dict(sources or {})
    options = tuple(dict.fromkeys(intent.options)) if intent.kind == "compare_payment" else ()
    payment_type = None if options else purchase.payment_type

    def slot(field: str, value: object) -> object:
        if value is None:
            return None
        sources.setdefault(field, "user")
        return value

    def user_date(field: str, value: date | None) -> date | None:
        return value if value is not None and sources.get(field, "user") == "user" else None

    frame = PurchaseFrame(
        snapshot_id=snapshot_id,
        base_version=base_version,
        amount_vnd=slot("amount_vnd", purchase.amount_vnd),  # type: ignore[arg-type]
        payment_type=slot("payment_type", payment_type),  # type: ignore[arg-type]
        purchase_date=user_date("purchase_date", purchase.purchase_date),
        horizon_date=user_date("horizon_date", purchase.horizon_date),
        term_months=slot("term_months", purchase.term_months),  # type: ignore[arg-type]
        total_fees_vnd=slot("total_fees_vnd", purchase.total_fees_vnd),  # type: ignore[arg-type]
        first_due_date=user_date("first_due_date", purchase.first_due_date),
        options=options,
        defer_date=intent.defer_date,
        sources=tuple(
            (field, source) for field, source in sorted(sources.items()) if field in _SLOT_FIELDS
        ),
    )
    if frame.amount_vnd is None and frame.payment_type is None and not frame.options:
        return None
    return frame


# ---------------------------------------------------------------------------
# Defaults policy for a single purchase simulation
# ---------------------------------------------------------------------------


def _add_months(day: date, months: int) -> date:
    from calendar import monthrange

    index = day.year * 12 + day.month - 1 + months
    year, month = index // 12, index % 12 + 1
    return date(year, month, min(day.day, monthrange(year, month)[1]))


def apply_purchase_defaults(
    intent: TextIntent, text: str, *, as_of: date
) -> tuple[TextIntent, tuple[str, ...]]:
    """Fill the dates a purchase simulation needs when the user named none.

    Only for a purchase with an amount and a payment type. Purchase date is
    today, first due date one month after purchase, and the horizon six months
    after purchase (or the installment term, if longer). A date the user tried
    to say but the parser could not read (any date wording in the text, or an
    invalid field) is asked for instead. Amount, term and fees are never
    defaulted. Returns the intent and the defaulted fields, to be announced.
    """
    purchase = intent.purchase
    if (
        intent.kind != "purchase"
        or purchase is None
        or purchase.amount_vnd is None
        or purchase.payment_type is None
    ):
        return intent, ()
    folded = fold_text(text)
    date_cue = bool(_DATE_CUE.search(folded))
    assumed: list[str] = []
    purchase_date = purchase.purchase_date
    if (
        purchase_date is None
        and purchase.payment_type != "defer"
        and "purchase_date" not in intent.invalid_fields
        and not date_cue
    ):
        purchase_date = as_of
        assumed.append("purchase_date")
    first_due = purchase.first_due_date
    if (
        purchase.payment_type == "installment"
        and first_due is None
        and purchase_date is not None
        and not _FIRST_DUE_CUE.search(folded)
        and not date_cue
    ):
        first_due = _add_months(purchase_date, 1)
        assumed.append("first_due_date")
    horizon = purchase.horizon_date
    if (
        horizon is None
        and purchase_date is not None
        and "horizon_date" not in intent.invalid_fields
        and not date_cue
    ):
        months = max(6, purchase.term_months or 0) if purchase.payment_type == "installment" else 6
        horizon = _add_months(purchase_date, months)
        assumed.append("horizon_date")
    if not assumed:
        return intent, ()
    return (
        replace(
            intent,
            purchase=replace(
                purchase, purchase_date=purchase_date, horizon_date=horizon, first_due_date=first_due
            ),
        ),
        tuple(assumed),
    )


def assumptions_text(purchase: PurchaseArguments, assumed: tuple[str, ...]) -> str:
    """One sentence naming every defaulted slot and its value."""
    parts: list[str] = []
    for field in assumed:
        if field == "purchase_date" and purchase.purchase_date is not None:
            parts.append(f"mua hôm nay ({format_date(purchase.purchase_date, channel='text')})")
        elif field == "first_due_date" and purchase.first_due_date is not None:
            parts.append(f"kỳ góp đầu {format_date(purchase.first_due_date, channel='text')}")
        elif field == "horizon_date" and purchase.horizon_date is not None:
            parts.append(f"xem dòng tiền đến {format_date(purchase.horizon_date, channel='text')}")
        elif field == "term_months" and purchase.term_months is not None:
            parts.append(f"trả góp {purchase.term_months} tháng như lần trước")
        elif field == "total_fees_vnd" and purchase.total_fees_vnd is not None:
            parts.append(
                f"phí {format_vnd(purchase.total_fees_vnd, channel='text')} như lần trước"
            )
    if not parts:
        return ""
    return "Giả định minh bạch: " + ", ".join(parts) + "; bạn có thể nói lại nếu khác. "


_QUESTIONS = {
    "amount_vnd": "Món này giá bao nhiêu? Bạn nói giúp mình số tiền mua bằng VND, ví dụ 25 triệu.",
    "payment_type": "Bạn định trả thẳng, trả góp hay hoãn mua?",
    "purchase_date": "Bạn định mua vào ngày nào? Cho mình ngày mua, ví dụ 2026-12-15.",
    "horizon_date": "Bạn muốn mình tính dòng tiền đến ngày nào? Cho mình ngày tính đến, ví dụ 2027-05-31.",
    "term_months": "Bạn trả góp mấy tháng? Mình cần số tháng trả góp.",
    "total_fees_vnd": "Phí trả góp bao nhiêu, hay miễn phí? Mình cần tổng phí trả góp, tính bằng đồng.",
    "first_due_date": "Kỳ trả góp đầu tiên đến hạn ngày nào?",
}
_INVALID = {
    "amount_vnd": "Mình chưa đọc được số tiền mua bằng VND hợp lệ. ",
    "purchase_date": "Ngày mua chưa hợp lệ. ",
    "horizon_date": "Ngày tính đến chưa hợp lệ. ",
}


def next_purchase_question(missing: tuple[str, ...], invalid: tuple[str, ...] = ()) -> str:
    """Ask for the single most important missing field, in plain Vietnamese."""
    order = tuple(_QUESTIONS)
    ranked = sorted(missing, key=lambda field: order.index(field) if field in order else len(order))
    field = ranked[0]
    prefix = _INVALID.get(field, "") if field in invalid else ""
    return prefix + _QUESTIONS.get(field, f"Bạn cho mình biết thêm {field}.")
