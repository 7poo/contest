"""Conservative checks that a model-extracted purchase amount is in the text.

This module does not choose an amount. It recognizes a deliberately small set
of explicit Vietnamese money phrases and returns a value only when the text
contains one unambiguous purchase amount. Unparsed speech, corrections with no
supported final value, ranges, and multiple candidate amounts are left for
clarification.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from .planning import fold_text

_DIGIT_MENTION = re.compile(
    r"(?P<number>\d{1,3}(?:[.,]\d{3})+|\d+(?:[.,]\d+)?)\s*(?P<chuc>chuc\s*)?"
    r"(?P<unit>trieu|tr|cu|ty|ti|k|nghin|ngan|dong|vnd|d)(?![a-z])"
    r"(?:\s*(?P<tail>\d{1,3})(?!\d)(?![.,]\d)|\s*(?P<half>ruoi)(?![a-z]))?"
)
_TOKEN = re.compile(r"[A-Za-zÀ-ỹĐđ]+|\d+(?:[.,]\d+)*", re.IGNORECASE)
_CORRECTION = re.compile(
    r"(?:^|[\s,.;!?])(?:a khong|o khong|a ma khong|nham|y la|y minh la|khong phai|sua lai|doi lai|a quen)"
    r"(?=$|[\s,.;!?])"
)
_NEGATED_CORRECTION = re.compile(r"(?:^|[\s,.;!?])khong phai(?=$|[\s,.;!?])")
_FEE_CUE = re.compile(r"\b(?:phi|le phi|tien phi)\b")
_FEE_CLAUSE_END = re.compile(r"[;.!?]|\b(?:ky dau|den han dau|tinh den|xem toi|mua|gia)\b")
_RANGE = re.compile(
    r"(?<!\d)\d+(?:[.,]\d+)?\s*(?:-|–|den|toi|hoac|hay)\s*"
    r"\d+(?:[.,]\d+)?\s*(?:trieu|tr|cu|ty|ti|k|nghin|ngan)(?![a-z])"
)
_APPROXIMATE = re.compile(r"\b(?:khoang|tam|chung|xap xi|uoc tinh)\b")
_APPROXIMATE_AFTER = re.compile(r"^\s*(?:khoang|tam|chung|xap xi|gi do)\b")
_NON_MONEY_TAIL = re.compile(r"^\s*(?:thang|ky|ngay|nam)\b|^\s*[/.-]\s*\d{1,4}\b")
_ZERO_FEE = re.compile(
    r"\b(?:mien phi|khong(?: co| mat)? phi|phi\s+(?:(?:la|bang)\s+)?0"
    r"(?:\s+(?:dong|vnd|d))?|phi\s+(?:khong|mien phi)(?:\s+(?:dong|vnd))?)\b"
)
_UNIT_SCALE = {
    "trieu": 1_000_000,
    "tr": 1_000_000,
    "cu": 1_000_000,
    "ty": 1_000_000_000,
    "ti": 1_000_000_000,
    "k": 1_000,
    "nghin": 1_000,
    "ngan": 1_000,
    "dong": 1,
    "vnd": 1,
    "d": 1,
}
_WORD_UNIT_SCALE = {
    "trieu": 1_000_000,
    "ty": 1_000_000_000,
    "ti": 1_000_000_000,
    "nghin": 1_000,
    "ngan": 1_000,
}


@dataclass(frozen=True)
class _Token:
    raw: str
    start: int
    end: int


@dataclass(frozen=True)
class _Mention:
    amount: int
    scale: int
    start: int
    end: int


def supported_purchase_amount(text: str) -> int | None:
    """Return the one supported purchase amount, or ``None`` if uncertain.

    Fee mentions do not count as a purchase price. Spoken corrections discard
    all text before the last correction marker. Numeric ranges and conflicting
    amounts are never resolved here.
    """
    folded = fold_text(text)
    if _NEGATED_CORRECTION.search(folded):
        return None
    correction_matches = list(_CORRECTION.finditer(folded))
    active_start = correction_matches[-1].end() if correction_matches else 0
    active_text = text[active_start:]
    active_folded = folded[active_start:]

    mentions = _digit_mentions(active_text) + _word_mentions(active_text)
    mentions = _merge_compound_mentions(active_text, mentions)
    mentions = [mention for mention in mentions if mention.amount > 0]
    fee_mentions = _fee_mentions(active_folded, mentions)
    mentions = [mention for mention in mentions if mention.start not in fee_mentions]

    if any(_is_negative(active_folded, mention.start) for mention in mentions):
        return None
    if any(_is_approximate(active_folded, mention) for mention in mentions):
        return None

    # A numeric range may otherwise leave only its final number with a unit
    # (for example "20-25 triệu"). Keep fee ranges from blocking a separate
    # purchase price, but never treat a price range as a single amount.
    range_spans = [match.span() for match in _RANGE.finditer(active_folded)]
    range_spans.extend(_spoken_range_spans(active_text))
    fee_cues = list(_FEE_CUE.finditer(active_folded))
    for start, end in range_spans:
        is_fee_range = any(_is_in_fee_clause(active_folded, cue.end(), start) for cue in fee_cues)
        if not is_fee_range:
            return None

    values = {mention.amount for mention in mentions}
    return next(iter(values)) if len(values) == 1 else None


def supported_fee_amount(text: str) -> int | None:
    """Return one explicitly stated fee, including explicit zero, or ``None``.

    No fee amount is inferred from a payment method. This is intentionally
    separate from purchase-price extraction so a fee cannot support the item
    price or vice versa.
    """
    folded = fold_text(text)
    if _NEGATED_CORRECTION.search(folded):
        return None
    correction_matches = list(_CORRECTION.finditer(folded))
    active_start = correction_matches[-1].end() if correction_matches else 0
    active_text = text[active_start:]
    active_folded = folded[active_start:]
    if not _FEE_CUE.search(active_folded) and not _ZERO_FEE.search(active_folded):
        return None

    mentions = _merge_compound_mentions(
        active_text, _digit_mentions(active_text) + _word_mentions(active_text)
    )
    fee_starts = _fee_mentions(active_folded, mentions)
    fee_values = {mention.amount for mention in mentions if mention.start in fee_starts}

    range_spans = [match.span() for match in _RANGE.finditer(active_folded)]
    range_spans.extend(_spoken_range_spans(active_text))
    fee_cues = list(_FEE_CUE.finditer(active_folded))
    for start, _ in range_spans:
        if any(_is_in_fee_clause(active_folded, cue.end(), start) for cue in fee_cues):
            return None

    fee_mentions = [mention for mention in mentions if mention.start in fee_starts]
    if any(_is_negative(active_folded, mention.start) for mention in fee_mentions):
        return None
    if any(_is_approximate(active_folded, mention) for mention in fee_mentions):
        return None
    if len(fee_values) > 1:
        return None

    zero_fee = _ZERO_FEE.search(active_folded) is not None
    if zero_fee:
        return 0 if not fee_values or fee_values == {0} else None
    return next(iter(fee_values)) if len(fee_values) == 1 else None


def mentioned_amounts(text: str) -> frozenset[int]:
    """Every explicit money amount the text states, fee amounts and an explicit zero fee included.

    Used only to check that a model-supplied amount was really said by the user; it never picks
    an amount. Ranges and approximate amounts are kept because the user did say each number,
    and the tool still needs the exact figure to be one of them.
    """
    mentions = _merge_compound_mentions(text, _digit_mentions(text) + _word_mentions(text))
    amounts = {mention.amount for mention in mentions}
    fee = supported_fee_amount(text)
    if fee is not None:
        amounts.add(fee)
    return frozenset(amounts)


def _digit_mentions(text: str) -> list[_Mention]:
    folded = fold_text(text)
    mentions: list[_Mention] = []
    for match in _DIGIT_MENTION.finditer(folded):
        raw = match.group("number")
        unit = match.group("unit")
        try:
            if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", raw):
                number = Decimal(re.sub(r"[.,]", "", raw))
            else:
                number = Decimal(raw.replace(",", "."))
        except InvalidOperation:
            continue
        scale = _UNIT_SCALE[unit] * (10 if match.group("chuc") else 1)
        base = number * scale
        tail = match.group("tail")
        if tail and _NON_MONEY_TAIL.match(folded[match.end() :]):
            if base != base.to_integral_value():
                continue
            unit_end = match.start("unit") + len(unit)
            mentions.append(_Mention(int(base), scale, match.start(), unit_end))
            continue
        following_unit = re.match(
            r"\s*(?P<unit>trieu|tr|cu|ty|ti|k|nghin|ngan|dong|vnd|d)(?![a-z])",
            folded[match.end() :],
        ) if tail else None
        if following_unit is not None and tail is not None:
            # Treat "8 triệu 500 nghìn" as two unit groups that can be
            # combined, rather than reading 500 as a decimal tail (which
            # would incorrectly turn "8 triệu 500 đồng" into 8.5 million).
            if base != base.to_integral_value():
                continue
            primary_end = match.start("unit") + len(unit)
            mentions.append(_Mention(int(base), scale, match.start(), primary_end))
            tail_unit = following_unit.group("unit")
            tail_start = match.start("tail")
            tail_end = match.end() + following_unit.end()
            mentions.append(
                _Mention(int(tail) * _UNIT_SCALE[tail_unit], _UNIT_SCALE[tail_unit], tail_start, tail_end)
            )
            continue
        if tail and unit in ("trieu", "tr", "cu", "ty", "ti"):
            divisor = 10 ** len(tail)
            if scale % divisor:
                continue
            base += int(tail) * (scale // divisor)
        if match.group("half"):
            base += scale // 2
        if base != base.to_integral_value():
            continue
        amount = int(base)
        if amount >= 0:
            mentions.append(_Mention(amount, scale, match.start(), match.end()))
    return mentions


def _word_mentions(text: str) -> list[_Mention]:
    tokens = [_Token(match.group(), match.start(), match.end()) for match in _TOKEN.finditer(text)]
    mentions: list[_Mention] = []
    for index, token in enumerate(tokens):
        scale = _WORD_UNIT_SCALE.get(fold_text(token.raw))
        if scale is None:
            continue
        prefix = _word_prefix(text, tokens, index)
        if prefix is None:
            continue
        start_index, coefficient = prefix
        amount = scale // 2 if tokens[start_index].raw == "nửa" else coefficient * scale
        end_index = index

        # Common Vietnamese short forms: "triệu rưỡi", "triệu sáu" and
        # "triệu tám trăm". These are accepted only when immediately followed
        # by the phrase; an explicit lower currency unit is handled separately.
        suffix = _word_suffix(text, tokens, index)
        if suffix is not None:
            suffix_end, numerator, denominator = suffix
            amount += numerator * scale // denominator
            end_index = suffix_end

        mentions.append(
            _Mention(amount, scale, tokens[start_index].start, tokens[end_index].end)
        )
    return mentions


def _word_prefix(text: str, tokens: list[_Token], unit_index: int) -> tuple[int, int] | None:
    start_limit = max(0, unit_index - 8)
    options: list[tuple[int, int]] = []
    for start in range(start_limit, unit_index):
        phrase = tokens[start:unit_index]
        if not _adjacent_words(text, tokens, start, unit_index):
            continue
        coefficient = _parse_word_number([token.raw for token in phrase])
        if coefficient is not None:
            options.append((start, coefficient))
    return min(options, key=lambda value: value[0]) if options else None


def _word_suffix(text: str, tokens: list[_Token], unit_index: int) -> tuple[int, int, int] | None:
    next_index = unit_index + 1
    if next_index >= len(tokens) or not _tokens_touch(text, tokens, unit_index, next_index):
        return None
    raw = tokens[next_index].raw.casefold()
    if raw == "rưỡi":
        return next_index, 1, 2
    if raw == "nửa":
        return next_index, 1, 2

    # Do not consume the beginning of a larger explicit phrase such as
    # "một tỷ hai trăm triệu"; the next unit forms its own amount group.
    suffix_end = next_index
    if (
        next_index + 1 < len(tokens)
        and _tokens_touch(text, tokens, next_index, next_index + 1)
        and tokens[next_index + 1].raw.casefold() == "trăm"
    ):
        suffix_end = next_index + 1
    for lookahead in range(next_index + 1, min(len(tokens), next_index + 8)):
        if not _tokens_touch(text, tokens, lookahead - 1, lookahead):
            break
        if fold_text(tokens[lookahead].raw) in _WORD_UNIT_SCALE:
            return None
    if _NON_MONEY_TAIL.match(fold_text(text[tokens[suffix_end].end :])):
        return None

    values = [_word_atom(token.raw) for token in tokens[next_index : suffix_end + 1]]
    if len(values) == 1 and isinstance(values[0], int) and 1 <= values[0] <= 9:
        return suffix_end, values[0], 10
    if (
        len(values) == 2
        and isinstance(values[0], int)
        and 1 <= values[0] <= 9
        and values[1] == "hundred"
    ):
        return suffix_end, values[0] * 100, 1_000
    return None


def _spoken_range_spans(text: str) -> list[tuple[int, int]]:
    tokens = [_Token(match.group(), match.start(), match.end()) for match in _TOKEN.finditer(text)]
    spans: list[tuple[int, int]] = []
    for unit_index, unit in enumerate(tokens):
        if fold_text(unit.raw) not in _WORD_UNIT_SCALE:
            continue
        for separator_index in range(max(0, unit_index - 16), unit_index):
            if fold_text(tokens[separator_index].raw) not in {"den", "toi", "hoac", "hay"}:
                continue
            right = tokens[separator_index + 1 : unit_index]
            if not right or not _adjacent_words(text, tokens, separator_index + 1, unit_index):
                continue
            right_value = _parse_mixed_number([token.raw for token in right])
            if right_value is None:
                continue
            for left_start in range(max(0, separator_index - 8), separator_index):
                left = tokens[left_start:separator_index]
                if not _adjacent_words(text, tokens, left_start, separator_index):
                    continue
                if _parse_mixed_number([token.raw for token in left]) is not None:
                    spans.append((tokens[left_start].start, unit.end))
                    break
    return spans


def _parse_mixed_number(words: list[str]) -> int | None:
    if len(words) == 1 and words[0].isdigit():
        return int(words[0])
    return _parse_word_number(words)


def _is_negative(folded: str, start: int) -> bool:
    prefix = folded[:start].rstrip()
    return prefix.endswith("-") or re.search(r"\b(?:am|tru)\s*$", prefix) is not None


def _is_approximate(folded: str, mention: _Mention) -> bool:
    prefix = folded[max(0, mention.start - 40) : mention.start]
    qualifier = _APPROXIMATE.search(prefix)
    if qualifier is not None:
        gap = prefix[qualifier.end() :]
        if len(gap) <= 20 and not re.search(r"[.!?;]", gap):
            return True
    return _APPROXIMATE_AFTER.match(folded[mention.end :]) is not None


def _parse_word_number(words: list[str]) -> int | None:
    if len(words) == 1 and words[0] == "nửa":
        # The caller applies this as half of the following money unit.
        return 0
    atoms = [_word_atom(word) for word in words]
    if not atoms or any(atom is None for atom in atoms):
        return None
    if atoms[0] == "half" and len(atoms) == 1:
        return 0
    if atoms[0] == "half":
        return None
    if len(atoms) == 1 and isinstance(atoms[0], int):
        return atoms[0]

    # Values below 100: 15, 20, 25, 30, and so on.
    below_hundred = _parse_below_hundred(atoms)
    if below_hundred is not None:
        return below_hundred

    if len(atoms) >= 2 and isinstance(atoms[0], int) and atoms[1] == "hundred":
        if not 1 <= atoms[0] <= 9:
            return None
        remainder = atoms[2:]
        if not remainder:
            return atoms[0] * 100
        if remainder[0] == "and":
            remainder = remainder[1:]
            if len(remainder) != 1 or not isinstance(remainder[0], int) or not 1 <= remainder[0] <= 9:
                return None
            return atoms[0] * 100 + remainder[0]
        below = _parse_below_hundred(remainder)
        if below is not None:
            return atoms[0] * 100 + below
    return None


def _parse_below_hundred(atoms: list[int | str | None]) -> int | None:
    if len(atoms) == 1 and isinstance(atoms[0], int):
        return atoms[0]
    if len(atoms) == 1 and atoms[0] == "ten":
        return 10
    if len(atoms) == 2 and atoms[0] == "ten" and isinstance(atoms[1], int):
        return 10 + atoms[1] if 1 <= atoms[1] <= 9 else None
    if len(atoms) == 2 and isinstance(atoms[0], int) and atoms[1] in {"tens", "dozen"}:
        return atoms[0] * 10 if 1 <= atoms[0] <= 9 else None
    if (
        len(atoms) == 3
        and isinstance(atoms[0], int)
        and atoms[1] == "tens"
        and isinstance(atoms[2], int)
    ):
        return atoms[0] * 10 + atoms[2] if 1 <= atoms[0] <= 9 and 1 <= atoms[2] <= 9 else None
    return None


def _word_atom(word: str) -> int | str | None:
    forms: dict[str, int | str] = {
        "không": 0,
        "một": 1,
        "mốt": 1,
        "hai": 2,
        "ba": 3,
        "bốn": 4,
        "tư": 4,
        "năm": 5,
        "lăm": 5,
        "sáu": 6,
        "bảy": 7,
        "tám": 8,
        "chín": 9,
        "mười": "ten",
        "mươi": "tens",
        "chục": "dozen",
        "trăm": "hundred",
        "lẻ": "and",
        "linh": "and",
        "nửa": "half",
    }
    return forms.get(word)


def _merge_compound_mentions(text: str, mentions: list[_Mention]) -> list[_Mention]:
    ordered = sorted(mentions, key=lambda mention: (mention.start, mention.end))
    if not ordered:
        return []
    merged: list[_Mention] = []
    current = ordered[0]
    for mention in ordered[1:]:
        gap = text[current.end : mention.start]
        if gap.isspace() and mention.scale < current.scale:
            current = _Mention(
                current.amount + mention.amount,
                mention.scale,
                current.start,
                mention.end,
            )
        else:
            merged.append(current)
            current = mention
    merged.append(current)
    return merged


def _fee_mentions(folded: str, mentions: list[_Mention]) -> set[int]:
    fee_starts: set[int] = set()
    for cue in _FEE_CUE.finditer(folded):
        cue_end = cue.end()
        stop = len(folded)
        for boundary in _FEE_CLAUSE_END.finditer(folded[cue_end:]):
            stop = cue_end + boundary.start()
            break
        following = [
            mention
            for mention in mentions
            if cue_end <= mention.start < stop and mention.start - cue_end <= 100
        ]
        if following:
            fee_starts.add(min(following, key=lambda mention: mention.start).start)
    return fee_starts


def _is_in_fee_clause(folded: str, cue_end: int, candidate_start: int) -> bool:
    if candidate_start < cue_end or candidate_start - cue_end > 100:
        return False
    return _FEE_CLAUSE_END.search(folded[cue_end:candidate_start]) is None


def _adjacent_words(text: str, tokens: list[_Token], start: int, end: int) -> bool:
    return all(_tokens_touch(text, tokens, index, index + 1) for index in range(start, end - 1))


def _tokens_touch(text: str, tokens: list[_Token], left: int, right: int) -> bool:
    gap = text[tokens[left].end : tokens[right].start]
    return bool(gap) and gap.isspace()
