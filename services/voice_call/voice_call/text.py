"""Xử lý text cho giọng nói: chuẩn hóa tiếng lóng tiền, gom token LLM thành câu, so khớp vọng âm."""
from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from datetime import date
from difflib import SequenceMatcher

_SPACES = r" \u00a0\u202f"
_NUM = rf"[0-9](?:[0-9.,]|(?<=[0-9])[{_SPACES}](?=[0-9]))*?"
_AMOUNT = re.compile(
    rf"(?<![\w.,/+−-])(?P<sign>[+−-]?)(?P<number>{_NUM})[{_SPACES}]*"
    r"(?P<unit>đồng|VND|VNĐ|đ|₫|tỷ|tỉ|triệu|nghìn|ngàn|tr|củ|lít|k)(?!\w)",
    re.IGNORECASE,
)
_DATE = re.compile(
    r"(?<![\w/-])(?:ngày[ \t]+)?"
    r"(?:(?P<iso>[0-9]{4}-[0-9]{2}-[0-9]{2})|"
    r"(?P<day>[0-9]{1,2})(?P<sep>[-/])(?P<month>[0-9]{1,2})(?P=sep)(?P<year>[0-9]{4}))"
    r"(?![\w/-])",
    re.IGNORECASE,
)
_SCALES = {
    "đồng": 1, "vnd": 1, "vnđ": 1, "đ": 1, "₫": 1,
    "tỷ": 1_000_000_000, "tỉ": 1_000_000_000,
    "triệu": 1_000_000, "tr": 1_000_000, "củ": 1_000_000,
    "nghìn": 1_000, "ngàn": 1_000, "k": 1_000,
    "lít": 100_000,
}
_GROUPED = re.compile(rf"[0-9]{{1,3}}(?P<sep>[.{_SPACES}])[0-9]{{3}}(?:(?P=sep)[0-9]{{3}})*")


def vnd_words(amount: int) -> str:
    """Số tiền -> cụm đọc tự nhiên: 2250000 -> '2 triệu 250 nghìn' (chữ số để TTS tự đọc)."""
    if type(amount) is not int:
        raise TypeError("VND must be an integer")
    sign = "âm " if amount < 0 else ""
    amount = abs(amount)
    parts = []
    for unit, name in ((1_000_000_000, "tỷ"), (1_000_000, "triệu"), (1_000, "nghìn")):
        q, amount = divmod(amount, unit)
        if q:
            parts.append(f"{q} {name}")
    if amount:
        parts.append(str(amount))
    return sign + (" ".join(parts) or "0")


def _speak_amount(match: re.Match) -> str:
    unit = match["unit"].lower()
    scale = _SCALES[unit]
    number = match["number"]
    whole, mark, fraction = number.partition(",")
    if _GROUPED.fullmatch(whole):
        whole = re.sub(rf"[.{_SPACES}]", "", whole)
    elif not mark and scale > 1 and re.fullmatch(r"[0-9]+\.[0-9]+", whole):
        whole, mark, fraction = whole.partition(".")
    if not whole.isdecimal() or (mark and not fraction.isdecimal()):
        raise ValueError("invalid currency grouping")

    amount = int(whole) * scale
    if mark:
        extra, remainder = divmod(int(fraction) * scale, 10 ** len(fraction))
        if remainder:
            raise ValueError("fractional VND amount")
        amount += extra
    if match["sign"] in ("-", "−"):
        amount = -amount

    return vnd_words(amount) + (" đồng" if scale == 1 or amount == 0 or amount % 1000 else "")


def _speak_date(match: re.Match) -> str:
    if match["iso"]:
        value = date.fromisoformat(match["iso"])
    else:
        value = date(int(match["year"]), int(match["month"]), int(match["day"]))
    return f"ngày {value.day} tháng {value.month} năm {value.year}"


def prenormalize(text: str) -> str:
    """Sửa chỗ normalizer của VieNeu đọc sai: '260k' -> 'ca', 'VND' -> 'việt nam đồng'…"""
    text = _DATE.sub(_speak_date, text)
    text = _AMOUNT.sub(_speak_amount, text)
    text = re.sub(r"\bVN[DĐ]\b", "đồng", text, flags=re.IGNORECASE)
    text = re.sub(r"\s?/\s?(tháng|ngày|tuần|năm|người)\b", r" mỗi \1", text)
    return re.sub(r"[ \t]{2,}", " ", text).strip()


def norm(text: str) -> str:
    """Chữ thường, bỏ dấu câu và tag cảm xúc — để so sánh."""
    return " ".join(re.sub(r"\[[^\]]*\]|[^\w\s]", " ", text.lower()).split())


def similar(a: str, b: str) -> float:
    a_w, b_w = norm(a).split(), norm(b).split()
    if not a_w or not b_w:
        return 0.0
    return SequenceMatcher(None, a_w, b_w).ratio()


_HARD_END = re.compile(r"[.!?…:;]\s|\n")
_SOFT_END = re.compile(r",\s")


class SentenceChunker:
    """Gom token LLM đang stream thành câu để TTS đọc sớm.

    Câu đầu nhả sớm (dấu phẩy/chấm đầu tiên) để giảm thời gian chờ; các câu sau chờ dấu kết câu.
    Không cắt trong '[tag]' và không cắt '1.150.000'.
    """

    def __init__(self, first_min_chars: int = 12, min_chars: int = 30, max_chars: int = 180):
        self.buf = ""
        self.first = True
        self.first_min_chars, self.min_chars, self.max_chars = first_min_chars, min_chars, max_chars

    def _cut_index(self) -> int | None:
        b = self.buf
        if b.count("[") > b.count("]"):
            return None
        min_len = self.first_min_chars if self.first else self.min_chars
        cuts = []
        for m in _HARD_END.finditer(b):
            i = m.start()
            if b[i] == "." and 0 < i < len(b) - 1 and b[i - 1].isdigit() and b[i + 1].isdigit():
                continue
            if i + 1 >= min_len or self.first:
                cuts.append(m.end())
                break
        if self.first or len(b) >= self.max_chars:     # câu đầu: nhả ở dấu phẩy nếu đến sớm hơn
            cuts += [m.end() for m in _SOFT_END.finditer(b) if m.end() >= min_len][:1]
        return min(cuts) if cuts else None

    def feed(self, token: str) -> Iterator[str]:
        self.buf += token
        while (i := self._cut_index()) is not None:
            out, self.buf = self.buf[:i].strip(), self.buf[i:]
            if out:
                self.first = False
                yield out

    def flush(self) -> Iterator[str]:
        out, self.buf = self.buf.strip(), ""
        if out:
            yield out


def split_sentences(text: str) -> list[str]:
    c = SentenceChunker(max_chars=90)
    return [*c.feed(text), *c.flush()]


def chunk_stream(tokens: Iterable[str]) -> Iterator[str]:
    c = SentenceChunker()
    for t in tokens:
        yield from c.feed(t)
    yield from c.flush()
