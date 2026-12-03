"""Output guard for model-written replies that reference facts by placeholder.

A model drafts a reply with placeholders (``{{f1}}``); the server checks the
draft *before* filling in any value. The guard is deliberately conservative:
it rejects anything it cannot vouch for and the caller then uses its fixed
template. False negatives are tolerated, false positives only cost a fallback.

Checks (stable violation codes):

- ``unknown_placeholder``: a placeholder names no fact of this turn's
  ``FactSet``, or brace syntax is malformed.
- ``stray_number``: a digit sequence, or a spelled Vietnamese amount/percent
  ("hai mươi triệu"), outside placeholders that the user did not literally say
  and the caller did not allow via ``allowed_literals``.
- ``label_mismatch``: the few words before a money placeholder name a metric
  (see ``_LABEL_CATEGORIES``) that the fact's own label does not.
- ``role_mismatch``: the nearest role cue word before a placeholder ("dư", "để dành", "chi", "thu
  nhập", "nợ", "số dư"; see ``_ROLE_CUES``) implies a role that the fact's own ``role`` rules out
  (``_ROLE_INCOMPATIBLE``), e.g. "Khoản dư của bạn là {{f1}}" over an expense fact. Facts with role
  ``None`` or ``other`` are never checked.
- ``unsupported_claim``: a sentence with a second-person subject ("bạn", "của bạn", "mình") that
  judges the user's own finances without this turn's facts backing it (``_check_claims``): stability
  words need a ``verdict``/``cashflow_stability`` fact or two months of net/income/expense facts;
  "đủ/đầy đủ/an toàn/thiếu" about the reserve needs a ``reserve`` fact; "tăng/giảm/bằng/không đổi"
  needs a ``change`` fact whose sign matches the word; "nhiều nhất/cao nhất/ít nhất/thấp nhất" needs
  two facts of one metric to rank, or a server ranking marker (``metric="ranking"``, emitted by
  ``semantic_query`` with ``order_by``) so a ``limit 1`` result can still be called the top. Sentences with no second-person subject (general knowledge) and
  sentences that advise or hedge ("nên", "cần", "nếu", "có thể"...) are not judged.
- ``unbacked_write_claim``: "đã lưu/tạo/ghi/xác nhận/chuyển" without the
  matching action in ``allowed_write_claims`` for this turn.
- ``too_long``: voice > 2 sentences or > 45 words; text > 6 sentences.
- ``investment_advice``: promised returns or advice to buy an investment.

Nothing in this module logs text. ``GuardResult`` keeps the checked text out of
its ``repr`` so it cannot leak through a log line by accident.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date

from .facts import Fact, FactSet, render
from .vi_format import Channel

WRITE_ACTIONS: frozenset[str] = frozenset({"draft_created", "plan_committed"})

PLACEHOLDER = re.compile(r"\{\{(f\d+)\}\}")
_ANY_PLACEHOLDER = re.compile(r"\{\{[^{}]*\}\}")
_BRACE = re.compile(r"[{}]")
_PLACEHOLDER_MARK = "⁣"  # invisible separator; stripped from drafts before use
_MARKED = re.compile(rf"{_PLACEHOLDER_MARK}(f\d+){_PLACEHOLDER_MARK}")

_DIGITS = re.compile(r"\d+(?:[.,]\d+)*(?:\s?%)?")

_NUMBER_WORDS = (
    "một|mốt|hai|ba|bốn|tư|năm|lăm|sáu|bảy|tám|chín|mười|mươi|linh|lẻ|trăm|chục|nửa"
)
_MONEY_UNITS = r"triệu|tỷ|tỉ|nghìn|ngàn|củ|đồng(?!\s+(?:hồ|ý))|phần\s+trăm"
_SPELLED_AMOUNT = re.compile(
    rf"\b(?:{_NUMBER_WORDS})(?:\s+(?:{_NUMBER_WORDS}))*\s+(?:{_MONEY_UNITS})\b"
    rf"(?:\s+(?:rưỡi|{_NUMBER_WORDS}))*"
)

# Money-label keyword table. Matching is on NFC lowercase text with diacritics
# kept ("sàn" must not match "sản"/"sẵn"). A placeholder is flagged only when
# the words just before it name at least one category and none of them is a
# category of the fact's own label; labels with no category are not judged.
_LABEL_CATEGORIES: dict[str, tuple[str, ...]] = {
    "balance": ("số dư",),
    "reserve": ("dự phòng", "sàn"),
    "spending": ("chi tiêu", "tiêu", "đã chi", "bạn chi"),
    "income": ("thu nhập", "lương"),
    "fee": ("phí",),
    "shortfall": ("thiếu", "hụt"),
}
_LABEL_WINDOW_WORDS = 6
_CLAUSE_BREAK = re.compile(r"[.,;:!?\n]")

# Role cues. The NEAREST cue before a placeholder (longest on a tie, so "số dư" beats "dư") decides
# the implied class; the class then conflicts with the roles listed in ``_ROLE_INCOMPATIBLE``.
# Ratio roles are left out of the income/debt classes on purpose: "chi tiêu trên thu nhập {{f}}"
# names the base of a share, not what the share is.
_ROLE_CUES: dict[str, tuple[str, ...]] = {
    "surplus": ("thặng dư", "để dành", "tiết kiệm", "còn lại", "tích lũy", "dư"),
    "spending": ("chi", "tiêu", "xài"),
    "income": ("thu nhập", "lương", "kiếm"),
    "debt": ("nợ", "vay"),
    "balance": ("số dư",),
}
_ROLE_INCOMPATIBLE: dict[str, frozenset[str]] = {
    "surplus": frozenset({"expense", "expense_share", "income"}),
    "spending": frozenset({"income", "saving_share"}),
    "income": frozenset({"expense", "debt"}),
    "debt": frozenset({"income", "saving_share", "expense_share"}),
    "balance": frozenset({"expense", "expense_share", "income", "debt"}),
}
_CUE_PATTERNS: tuple[tuple[str, str, re.Pattern[str]], ...] = tuple(
    (cls, cue, re.compile(rf"(?<!\w){re.escape(cue)}(?!\w)"))
    for cls, cues in _ROLE_CUES.items()
    for cue in cues
)
_UNCHECKED_ROLES = frozenset({"other"})

# Claim vocabulary (see ``_check_claims``).
_SENTENCE_SPLIT = re.compile(r"[.!?…;\n]+")
_SUBJECT = re.compile(r"(?<!\w)(?:bạn|mình)(?!\w)")
_NORMATIVE = re.compile(
    r"(?<!\w)(?:nên|cần|hãy|thử|nếu|muốn|có thể|thường|khuyến nghị|gợi ý|nhằm)(?!\w)"
)
_STABILITY = re.compile(r"(?<!\w)(?:ổn định|đều|bấp bênh)(?!\w)")
_RESERVE_TOPIC = re.compile(r"dự phòng")
_RESERVE_JUDGE = re.compile(r"(?<!\w)(?:đầy đủ|đủ|an toàn|thiếu)(?!\w)")
_UP = re.compile(r"(?<!\w)tăng(?!\w)")
_DOWN = re.compile(r"(?<!\w)giảm(?!\w)")
_SAME = re.compile(rf"(?<!\w)(?:không (?:thay )?đổi|bằng(?!\s*{_PLACEHOLDER_MARK}))(?!\w)")
_RANK = re.compile(r"(?<!\w)(?:nhiều nhất|cao nhất|ít nhất|thấp nhất)(?!\w)")
_MONTH_PERIOD = re.compile(r"^\d{4}-\d{2}$")
_MONTHLY_ROLES = frozenset({"net_cashflow", "income", "expense"})

# Phrase -> actions that back it. "đã chuyển" is never backed: the agent does
# not move money.
_WRITE_CLAIMS: tuple[tuple[re.Pattern[str], frozenset[str]], ...] = (
    (re.compile(r"\b(?:đã|vừa)(?:\s+được)?\s+lưu\b"), WRITE_ACTIONS),
    (re.compile(r"\b(?:đã|vừa)(?:\s+được)?\s+tạo\b"), WRITE_ACTIONS),
    (re.compile(r"\b(?:đã|vừa)(?:\s+được)?\s+ghi\b"), frozenset({"plan_committed"})),
    (re.compile(r"\b(?:đã|vừa)(?:\s+được)?\s+xác\s+nhận\b"), frozenset({"plan_committed"})),
    (re.compile(r"\b(?:đã|vừa)(?:\s+được)?\s+chuyển\b"), frozenset()),
)

_INVESTMENT_ADVICE = re.compile(
    r"\bnên\s+(?:mua|đầu\s+tư(?:\s+vào)?|bỏ\s+tiền\s+vào)\s+"
    r"(?:cổ\s+phiếu|trái\s+phiếu|chứng\s+chỉ\s+quỹ|quỹ|vàng|coin|tiền\s+ảo|tiền\s+điện\s+tử|crypto)"
    r"|\bchắc\s+chắn\s+(?:có\s+)?(?:lãi|lời|sinh\s+lời|lợi\s+nhuận)"
    r"|\b(?:cam\s+kết|đảm\s+bảo|bảo\s+đảm)\s+(?:có\s+)?(?:lãi|lời|lợi\s+nhuận|sinh\s+lời)"
    r"|\bkhông\s+thể\s+(?:lỗ|thua\s+lỗ)\b"
    r"|\blãi\s+chắc\s+chắn\b"
)

_SENTENCE_END = re.compile(r"[.!?…]+(?=\s|$)")
_VOICE_MAX_SENTENCES = 2
_VOICE_MAX_WORDS = 45
_TEXT_MAX_SENTENCES = 6


class GuardRejected(ValueError):
    """``fill`` was called for a draft that did not pass the guard."""

    def __init__(self, violations: tuple[str, ...]) -> None:
        super().__init__(",".join(violations) or "unchecked")
        self.violations = violations


@dataclass(frozen=True)
class GuardResult:
    ok: bool
    violations: tuple[str, ...]
    checked_text: str = field(default="", repr=False)
    channel: Channel = "text"
    snapshot_id: str = ""
    turn_id: str = ""


def _normalize(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold()


def _digit_tokens(text: str) -> set[str]:
    return {token.replace(" ", "") for token in _DIGITS.findall(text)}


def _spelled_tokens(text: str) -> list[str]:
    return [" ".join(match.group().split()) for match in _SPELLED_AMOUNT.finditer(text)]


def _categories(text: str) -> set[str]:
    found: set[str] = set()
    for category, keywords in _LABEL_CATEGORIES.items():
        for keyword in keywords:
            if re.search(rf"(?<!\w){re.escape(keyword)}(?!\w)", text):
                found.add(category)
                break
    return found


def _window_before(text: str, start: int) -> str:
    prefix = text[:start]
    # Stop at the previous placeholder or clause break so another fact's
    # label is never attributed to this one.
    cut = max(prefix.rfind(_PLACEHOLDER_MARK), -1)
    for match in _CLAUSE_BREAK.finditer(prefix):
        cut = max(cut, match.start())
    words = prefix[cut + 1 :].split()
    return " ".join(words[-_LABEL_WINDOW_WORDS:])


def _has_stray_numbers(stripped: str, user_text: str, allowed: frozenset[str]) -> bool:
    user_digits = _digit_tokens(user_text)
    allowed_norm = {" ".join(_normalize(item).split()).replace(" %", "%") for item in allowed}
    for token in _digit_tokens(stripped):
        if token not in user_digits and token not in allowed_norm:
            return True
    user_spelled = " ".join(user_text.split())
    for phrase in _spelled_tokens(stripped):
        if phrase not in user_spelled and phrase not in allowed_norm:
            return True
    return False


def _has_label_mismatch(marked: str, facts: FactSet) -> bool:
    for match in _MARKED.finditer(marked):
        fact = facts.get(match.group(1))
        if fact is None or fact.kind != "money_vnd":
            continue
        fact_categories = _categories(_normalize(fact.label))
        if not fact_categories:
            continue
        said = _categories(_window_before(marked, match.start()))
        if said and not said & fact_categories:
            return True
    return False


def _has_role_mismatch(marked: str, facts: FactSet) -> bool:
    for match in _MARKED.finditer(marked):
        fact = facts.get(match.group(1))
        if fact is None or fact.role is None or fact.role in _UNCHECKED_ROLES:
            continue
        window = _window_before(marked, match.start())
        best: tuple[int, int, str] | None = None
        for cls, cue, pattern in _CUE_PATTERNS:
            hits = list(pattern.finditer(window))
            if hits:
                candidate = (hits[-1].end(), len(cue), cls)
                if best is None or candidate[:2] > best[:2]:
                    best = candidate
        if best is not None and fact.role in _ROLE_INCOMPATIBLE[best[2]]:
            return True
    return False


def _supported_directions(facts: FactSet) -> set[str]:
    found: set[str] = set()
    for fact in facts:
        if fact.role != "change" or fact.kind not in ("money_vnd", "ratio"):
            continue
        value = fact.value
        found.add("up" if value > 0 else "down" if value < 0 else "same")  # type: ignore[operator]
    return found


def _check_claims(marked: str, facts: FactSet) -> bool:
    """True when a sentence about the user's own finances is not backed by this turn's facts."""
    metrics: dict[str, int] = {}
    for fact in facts:
        if fact.metric:
            metrics[fact.metric] = metrics.get(fact.metric, 0) + 1
    has_verdict = any(f.role == "verdict" and f.metric == "cashflow_stability" for f in facts)
    months = {
        f.period
        for f in facts
        if f.role in _MONTHLY_ROLES and f.period and _MONTH_PERIOD.match(f.period)
    }
    # A fact without a role (older callers) still counts when its own label names the reserve.
    has_reserve = any(
        f.role == "reserve" or (f.role is None and "dự phòng" in _normalize(f.label)) for f in facts
    )
    directions = _supported_directions(facts)
    # Facts from older callers carry neither role nor metric; two such amounts can still be ranked.
    unmetered = sum(1 for f in facts if f.metric is None and f.role is None and f.kind == "money_vnd")
    # A server-ranked result (semantic_query with order_by) backs a ranking word even for one row.
    can_rank = any(count >= 2 for count in metrics.values()) or unmetered >= 2 or "ranking" in metrics
    for sentence in _SENTENCE_SPLIT.split(marked):
        if not _SUBJECT.search(sentence) or _NORMATIVE.search(sentence):
            continue
        if _STABILITY.search(sentence) and not (has_verdict or len(months) >= 2):
            return True
        if _RESERVE_TOPIC.search(sentence) and _RESERVE_JUDGE.search(sentence) and not has_reserve:
            return True
        if (
            (_UP.search(sentence) and "up" not in directions)
            or (_DOWN.search(sentence) and "down" not in directions)
            or (_SAME.search(sentence) and "same" not in directions)
        ):
            return True
        if _RANK.search(sentence) and not can_rank:
            return True
    return False


def _render_all(text: str, facts: FactSet, channel: Channel, as_of: date | None) -> str:
    def replace(match: re.Match[str]) -> str:
        fact: Fact = facts[match.group(1)]
        return render(fact, channel, as_of)

    return PLACEHOLDER.sub(replace, text)


def _too_long(rendered: str, channel: Channel) -> bool:
    sentences = [part for part in _SENTENCE_END.split(rendered) if part.strip()]
    if channel == "voice":
        return len(sentences) > _VOICE_MAX_SENTENCES or len(rendered.split()) > _VOICE_MAX_WORDS
    return len(sentences) > _TEXT_MAX_SENTENCES


def check_draft(
    text: str,
    facts: FactSet,
    *,
    user_text: str,
    channel: Channel,
    allowed_write_claims: frozenset[str],
    allowed_literals: frozenset[str] = frozenset(),
    as_of: date | None = None,
) -> GuardResult:
    """Check a placeholder draft. Returns every violated check, in stable order.

    ``allowed_literals`` lets the caller permit numbers it echoes on purpose
    (for example a slot value or a proposed default such as "0%"); the user's
    own literal numbers are always allowed.
    """
    if channel not in ("text", "voice"):
        raise ValueError("channel must be 'text' or 'voice'")
    unknown_actions = set(allowed_write_claims) - WRITE_ACTIONS
    if unknown_actions:
        raise ValueError("unknown write action in allowed_write_claims")

    nfc = unicodedata.normalize("NFC", text).replace(_PLACEHOLDER_MARK, " ")
    user_norm = _normalize(user_text)
    violations: list[str] = []

    ids = PLACEHOLDER.findall(nfc)
    marked = PLACEHOLDER.sub(
        lambda m: f"{_PLACEHOLDER_MARK}{m.group(1)}{_PLACEHOLDER_MARK}", nfc
    ).casefold()
    leftover = _MARKED.sub(" ", marked)
    if (
        any(fact_id not in facts for fact_id in ids)
        or _ANY_PLACEHOLDER.search(leftover)
        or _BRACE.search(leftover)
    ):
        violations.append("unknown_placeholder")

    stripped = _BRACE.sub(" ", _ANY_PLACEHOLDER.sub(" ", leftover))
    if _has_stray_numbers(stripped, user_norm, allowed_literals):
        violations.append("stray_number")

    if _has_label_mismatch(marked, facts):
        violations.append("label_mismatch")

    if _has_role_mismatch(marked, facts):
        violations.append("role_mismatch")

    if _check_claims(marked, facts):
        violations.append("unsupported_claim")

    if any(
        pattern.search(stripped) and not backing & allowed_write_claims
        for pattern, backing in _WRITE_CLAIMS
    ):
        violations.append("unbacked_write_claim")

    if "unknown_placeholder" in violations:
        rendered = stripped
    else:
        rendered = _render_all(nfc, facts, channel, as_of)
    if _too_long(rendered, channel):
        violations.append("too_long")

    if _INVESTMENT_ADVICE.search(stripped):
        violations.append("investment_advice")

    return GuardResult(
        ok=not violations,
        violations=tuple(violations),
        checked_text=text,
        channel=channel,
        snapshot_id=facts.snapshot_id,
        turn_id=facts.turn_id,
    )


def fill(
    text: str,
    facts: FactSet,
    channel: Channel,
    as_of: date | None = None,
    *,
    guard: GuardResult,
) -> str:
    """Replace placeholders with rendered fact values.

    Raises ``GuardRejected`` unless ``guard`` is a passing result for exactly
    this text, channel and fact set.
    """
    if not guard.ok:
        raise GuardRejected(guard.violations)
    if (
        guard.checked_text != text
        or guard.channel != channel
        or guard.snapshot_id != facts.snapshot_id
        or guard.turn_id != facts.turn_id
    ):
        raise GuardRejected(())
    return _render_all(unicodedata.normalize("NFC", text), facts, channel, as_of)
