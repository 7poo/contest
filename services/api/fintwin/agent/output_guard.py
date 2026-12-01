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
