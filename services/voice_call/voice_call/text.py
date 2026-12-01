"""Xử lý text cho giọng nói: chuẩn hóa tiếng lóng tiền, gom token LLM thành câu, so khớp vọng âm."""
from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from difflib import SequenceMatcher

_NUM = r"\d{1,3}(?:[.\s]\d{3})*(?:,\d+)?|\d+(?:,\d+)?"


def _to_float(s: str) -> float:
    """'1.150.000' -> 1150000 ; '2,25' -> 2.25 (định dạng VN: '.' nghìn, ',' thập phân)."""
    return float(s.replace(" ", "").replace(".", "").replace(",", "."))


def vnd_words(amount: float) -> str:
    """Số tiền -> cụm đọc tự nhiên: 2250000 -> '2 triệu 250 nghìn' (chữ số để TTS tự đọc)."""
    amount = round(amount)
    if amount == 0:
        return "0"
    parts = []
    for unit, name in ((1_000_000_000, "tỷ"), (1_000_000, "triệu"), (1_000, "nghìn")):
        q, amount = divmod(amount, unit)
        if q:
            parts.append(f"{q} {name}")
    if amount:
        parts.append(str(amount))
    return " ".join(parts)


_RULES: list[tuple[re.Pattern, object]] = [
    (re.compile(rf"(?<![\w.,])({_NUM})\s?[kK](?![\w])"), lambda m: vnd_words(_to_float(m[1]) * 1_000)),
    (re.compile(r"(?<![\w.,])(\d+[,.]\d+)\s?(triệu|tr|củ)(?![\w])"),
     lambda m: vnd_words(float(m[1].replace(",", ".")) * 1_000_000)),
    (re.compile(r"(?<![\w.,])(\d+)\s?(tr|củ)(?![\w])"), lambda m: f"{m[1]} triệu"),
    (re.compile(r"(?<![\w.,])(\d+)\s?lít(?![\w])"), lambda m: vnd_words(int(m[1]) * 100_000)),
    (re.compile(rf"(?<![\w.,])({_NUM})\s?(?:đ|₫|VND|VNĐ|vnđ|vnd|đồng)(?![\w])"),
     lambda m: f"{vnd_words(_to_float(m[1]))} đồng"),
    (re.compile(r"\bVN[DĐ]\b"), "đồng"),
    (re.compile(r"\s?/\s?(tháng|ngày|tuần|năm|người)\b"), r" mỗi \1"),
]


def prenormalize(text: str) -> str:
    """Sửa chỗ normalizer của VieNeu đọc sai: '260k' -> 'ca', 'VND' -> 'việt nam đồng'…"""
    for pat, repl in _RULES:
        text = pat.sub(repl, text)  # type: ignore[arg-type]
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
