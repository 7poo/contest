"""Vietnamese text helpers shared by the voice input pipeline and the ASR benchmark.

Two jobs, both pure Python (no third-party deps) so they can be unit-tested in CI:

* ``normalize_for_wer`` puts reference and hypothesis into the same spoken form before WER/CER:
  NFC, lowercase, one tone-mark placement, digits spelled out, punctuation removed and common
  spoken variants (``lăm``/``năm``, ``mốt``/``một`` ...) collapsed.
* ``parse_amounts`` extracts VND amounts from a transcript the way a Vietnamese speaker says
  them: "hai mươi lăm triệu", "hai lăm triệu", "2,5 triệu", "bốn triệu rưỡi", "ba củ",
  "năm trăm k", "25.500.000 đồng". An ambiguous "hai năm triệu" / "2 5 triệu" yields ``AMBIG``
  instead of a guess, matching the product rule that the assistant must clarify it.

Amounts found here are *candidates* lifted from an untrusted transcript (AGENTS.md): they are shown
back to the user or passed into a typed tool request that Pydantic validates again. Nothing here
decides a final money figure.
"""

from __future__ import annotations

import re
import unicodedata

AMBIG = "AMBIG"

DIGIT_WORDS = ["không", "một", "hai", "ba", "bốn", "năm", "sáu", "bảy", "tám", "chín"]
UNITS = {
    "không": 0, "một": 1, "mốt": 1, "hai": 2, "ba": 3, "bốn": 4, "tư": 4, "năm": 5,
    "lăm": 5, "nhăm": 5, "sáu": 6, "bảy": 7, "bẩy": 7, "tám": 8, "chín": 9,
}
# Forms that only occur as the last digit of a number ("hai mươi mốt", "hai lăm").
SECONDARY = {"mốt", "tư", "lăm", "nhăm"}
SCALES = {
    "tỷ": 10**9, "tỉ": 10**9, "triệu": 10**6, "củ": 10**6, "tr": 10**6,
    "nghìn": 1000, "ngàn": 1000, "k": 1000, "đồng": 1,
}
# How ASR spells a spoken "k" ("năm trăm ca"). Only a scale after a number >= 10, so that
# "làm hai ca" (two work shifts) is not read as 2,000 VND.
SPOKEN_K = {"ca", "ka"}
# A digit right after a scale is a shorthand ("hai triệu tư" = 2.4M) unless it counts a noun
# ("mười tám triệu một tháng" = 18M per month).
COUNTERS = {
    "tháng", "năm", "ngày", "tuần", "kỳ", "kì", "lần", "cái", "chiếc", "người", "buổi", "giờ",
    "phút", "món", "khoản", "quý", "đêm", "bữa",
}

_TONES = "̣̀́̉̃"
# Move the tone from the 2nd to the 1st vowel of open "oa/oe/uy" ("hoá" -> "hóa"), the
# traditional placement that FLEURS uses. "quý" is left alone because "qu" is a consonant.
_TONE_OA = re.compile(rf"([oO])([aAeE])([{_TONES}])(?![^\W\d_])")
_TONE_UY = re.compile(rf"(?<![qQ])([uU])([yY])([{_TONES}])(?![^\W\d_])")
_NUM = re.compile(r"\d+(?:[.,]\d+)*")
_TOKEN = re.compile(r"\d+(?:[.,]\d+)*|[^\W\d_]+")
_GROUPED = re.compile(r"\d{1,3}(?:\.\d{3})+")  # "2.500.000": Vietnamese thousands grouping


def fix_tones(text: str) -> str:
    nfd = unicodedata.normalize("NFD", text)
    nfd = _TONE_OA.sub(r"\1\3\2", nfd)
    nfd = _TONE_UY.sub(r"\1\3\2", nfd)
    return unicodedata.normalize("NFC", nfd)


def basic_clean(text: str) -> str:
    return fix_tones(unicodedata.normalize("NFC", text).lower())


def parse_digits(tok: str) -> float:
    """'25' -> 25, '25.500.000' -> 25500000, '2,5' -> 2.5, '2.5' -> 2.5, '2,500,000' -> 2500000."""
    if "," in tok and "." in tok:  # Vietnamese style: '.' thousands, ',' decimal
        return float(tok.replace(".", "").replace(",", "."))
    for sep in (".", ","):
        if sep in tok:
            head, *rest = tok.split(sep)
            thousands = all(len(g) == 3 for g in rest) and (sep == "." or len(rest) > 1)
            if thousands:
                return float(head + "".join(rest))
            if len(rest) == 1:
                return float(f"{head}.{rest[0]}")
            return float(tok.replace(sep, ""))
    return float(tok)


# ---------------------------------------------------------------- numbers -> words (for WER)

def _three(n: int, full: bool) -> list[str]:
    h, r = divmod(n, 100)
    t, u = divmod(r, 10)
    out: list[str] = []
    if h or full:
        out += [DIGIT_WORDS[h], "trăm"]
    if t == 0:
        if u:
            if h or full:
                out.append("linh")
            out.append(DIGIT_WORDS[u])
    elif t == 1:
        out.append("mười")
        if u:
            out.append(DIGIT_WORDS[u])
    else:
        out += [DIGIT_WORDS[t], "mươi"]
        if u:
            out.append(DIGIT_WORDS[u])
    return out


def int_to_words(n: int) -> str:
    if n == 0:
        return "không"
    ty, n = divmod(n, 10**9)
    parts: list[str] = []
    if ty:
        parts.append(f"{int_to_words(ty)} tỷ")
    started = bool(ty)
    for g, name in ((n // 10**6, "triệu"), (n // 1000 % 1000, "nghìn"), (n % 1000, "")):
        if g:
            words = " ".join(_three(g, full=started))
            parts.append(f"{words} {name}".strip())
            started = True
    return " ".join(parts)


def number_token_to_words(tok: str) -> str:
    value = parse_digits(tok)
    if value == int(value) and not ("," in tok and "." not in tok and len(tok.split(",")) == 2):
        return int_to_words(int(value))
    head, _, frac = f"{value:.10f}".rstrip("0").partition(".")
    if not frac:  # e.g. '2,0'
        return int_to_words(int(head))
    if frac.startswith("0"):
        frac_words = " ".join(DIGIT_WORDS[int(c)] for c in frac)
    else:
        frac_words = int_to_words(int(frac))
    return f"{int_to_words(int(head))} phẩy {frac_words}"


_VARIANTS = {"lăm": "năm", "nhăm": "năm", "ngàn": "nghìn", "lẻ": "linh", "tỉ": "tỷ", "bẩy": "bảy"}


def normalize_for_wer(text: str) -> str:
    text = basic_clean(text)
    text = text.replace("%", " phần trăm ")
    text = re.sub(r"(\d)\s*k\b", r"\1 nghìn", text)
    text = _NUM.sub(lambda m: f" {number_token_to_words(m.group())} ", text)
    text = re.sub(r"[^\w\s]|_", " ", text)
    out: list[str] = []
    for tok in text.split():
        tok = _VARIANTS.get(tok, tok)
        if tok in ("mốt", "tư") and out and out[-1] == "mươi":
            tok = "một" if tok == "mốt" else "bốn"
        out.append(tok)
    return " ".join(out)


# ---------------------------------------------------------------- words -> VND amounts

def tokenize(text: str) -> list[str]:
    return _TOKEN.findall(basic_clean(text))


class _Toks:
    def __init__(self, toks: list[str]):
        self.t = toks

    def __getitem__(self, i: int) -> str:
        return self.t[i] if 0 <= i < len(self.t) else ""

    def __len__(self) -> int:
        return len(self.t)


def _is_primary(tok: str) -> bool:
    return tok in UNITS and tok not in SECONDARY and tok != "không"


def _decimal_tail(t: _Toks, j: int) -> tuple[str, int]:
    digits = ""
    while t[j] in UNITS and t[j] not in ("mốt",) and len(digits) < 3:
        digits += str(UNITS[t[j]])
        j += 1
    if t[j].isdigit() and not digits:
        return t[j], j + 1
    return digits, j


def _parse_small(t: _Toks, i: int) -> tuple[float | str | None, int]:
    """Parse a number below 1000 (or a digit token) starting at ``i``."""
    tok = t[i]
    if _NUM.fullmatch(tok):
        value = parse_digits(tok)
        j = i + 1
        if t[j] == "phẩy" and t[j + 1].isdigit():
            return float(f"{int(value)}.{t[j + 1]}"), j + 2
        if len(tok) == 1 and len(t[j]) == 1 and t[j].isdigit() and t[j + 1] in SCALES:
            return AMBIG, j + 1  # "2 5 triệu": 2.5 or 25?
        return value, j

    start = i
    if tok == "không" and t[i + 1] == "trăm":
        pass
    elif not (_is_primary(tok) or tok == "mười"):
        return None, i

    j, val, had_h = i, 0.0, False
    if t[j] in UNITS and t[j + 1] == "trăm":
        val, j, had_h = UNITS[t[j]] * 100, j + 2, True
        if t[j] in ("linh", "lẻ") and t[j + 1] in UNITS:
            return val + UNITS[t[j + 1]], j + 2
        if _is_primary(t[j]) and t[j + 1] not in ("mươi", "trăm"):
            return val + UNITS[t[j]] * 10, j + 1  # "một trăm hai" = 120

    if t[j] == "mười":
        val += 10
        j += 1
        if t[j] in UNITS and t[j] != "không" and t[j + 1] not in ("mươi", "trăm"):
            val += UNITS[t[j]]
            j += 1
    elif _is_primary(t[j]) and t[j + 1] in ("mươi", "mười"):  # ASR often drops the tone
        val += UNITS[t[j]] * 10
        j += 2
        if t[j] in UNITS and t[j] != "không" and t[j + 1] not in ("mươi", "trăm"):
            val += UNITS[t[j]]
            j += 1
    elif not had_h and _is_primary(t[j]):
        u = UNITS[t[j]]
        j += 1
        if t[j] in SECONDARY and t[j] != "tư" or (t[j] == "tư" and t[j + 1] in SCALES):
            val = u * 10 + UNITS[t[j]]  # "hai lăm" = 25, "hai mốt" = 21
            j += 1
        elif _is_primary(t[j]) and t[j + 1] in SCALES:
            return AMBIG, j + 1  # "hai năm triệu": 2.5 or 25?
        else:
            val = u

    if j == start:
        return None, i
    if t[j] == "phẩy":
        frac, k = _decimal_tail(t, j + 1)
        if frac:
            return float(f"{int(val)}.{frac}"), k
    return val, j


def number_at(tokens: list[str], i: int) -> tuple[int | None, int]:
    """Read one plain number below 1000 at ``tokens[i]`` ("mười hai", "12", "hai mươi tư").

    Returns ``(value, end)``; ``(None, i)`` when there is no number or it is unclear/decimal.
    Used for counts and dates ("12 tháng", "ngày một tháng mười hai"), not money.
    """
    value, j = _parse_small(_Toks(tokens), i)
    if value is None or value == AMBIG or float(value) != int(value):
        if value is None and tokens[i:i + 1] in (["tư"], ["mốt"]):
            return UNITS[tokens[i]], i + 1  # "mồng tư", "tháng mốt" style day/count words
        return None, i
    if 2 <= value <= 9 and tokens[j:j + 1] == ["tư"]:
        return int(value) * 10 + 4, j + 1  # "bốn tư ngày" = 44 (colloquial, like "hai lăm")
    return int(value), j


def parse_amounts(text: str) -> list[int | str]:
    """Return every VND amount said in ``text`` in order; ``AMBIG`` for unclear ones."""
    t = _Toks(tokenize(text))
    out: list[int | str] = []
    i = 0
    while i < len(t):
        if re.fullmatch(r"\d+k", t[i]):  # defensive; tokenizer normally splits "500k"
            i += 1
            continue
        value, j = _parse_small(t, i)
        if value is None:
            i += 1
            continue
        if value == AMBIG:
            out.append(AMBIG)
            i = j + 1
            continue
        if t[j] in SPOKEN_K and float(value) >= 10:
            scale = 1000
        elif t[j] in SCALES:
            scale = SCALES[t[j]]
        elif (_GROUPED.fullmatch(t[i]) and t[j] not in COUNTERS and t[j] not in MEASURES
              and t[j] != "phần"):
            # "chi 2.500.000 hôm qua": dot-grouped thousands are written money even without
            # "đồng" (a provider that writes digits); "2.000 người" counts something else.
            out.append(round(value))
            i = j
            continue
        else:
            i = j if j > i else i + 1
            continue
        last = scale
        total = float(value) * last
        j += 1
        while last >= 1000:
            if t[j] in ("linh", "lẻ"):
                # "ba mươi triệu lẻ năm trăm nghìn" = 30.5M: the connector only joins a smaller
                # scale group; a bare "hai triệu lẻ năm" is left alone rather than guessed.
                v2, k = _parse_small(t, j + 1)
                if v2 is None or v2 == AMBIG or t[k] not in SCALES or SCALES[t[k]] >= last:
                    break
                j += 1
            if t[j] == "rưỡi":
                total += last / 2
                j += 1
                break
            if t[j] in SECONDARY and t[j + 1] not in COUNTERS and t[j + 1] not in SCALES:
                total += UNITS[t[j]] * last / 10  # "hai triệu tư" = 2.4M, "triệu mốt" = 1.1
                j += 1
                break
            v2, k = _parse_small(t, j)
            if v2 is None or v2 == AMBIG:
                break
            if t[k] in SCALES and SCALES[t[k]] < last:
                last = SCALES[t[k]]
                total += float(v2) * last
                j = k + 1
                continue
            if t[k] not in SCALES and t[k] not in COUNTERS:
                single = k - j == 1 and float(v2) < 10
                total += float(v2) * last / (10 if single else 1000)
                j = k
            break
        if t[j] == "đồng":
            j += 1
        out.append(round(total))
        i = j
    return out


# Non-money things a bare 100+ number can count or label (FLEURS false alarms: years, pages, km).
MEASURES = {"kilomet", "km", "ki", "mét", "cây", "số", "gam", "kg", "ký", "lít", "độ", "trang", "phòng",
            "điểm", "đô", "học", "sinh", "nhân", "viên", "căn", "hộ", "xe", "chương", "tầng", "mẫu", "héc"}
NUMBER_LABELS = {"năm", "trang", "số", "phòng", "mã", "tầng", "chương"}


def unit_missing(text: str) -> bool:
    """True if a spoken number >= 100 carries no money unit ("nạp điện thoại năm trăm").

    The scenario tests found the recognizer drops or garbles a sentence-final spoken "k"
    ("năm trăm k" -> "năm trăm" / "năm trăm cạn", 0/10), and hotword boosting did not fix it.
    100+ VND is never a real price, so ask instead of guessing nghìn. Counted nouns ("ba trăm
    người"), percentages and the tail after a scale ("hai triệu năm trăm") are not flagged.
    """
    t = _Toks(tokenize(text))
    i = 0
    while i < len(t):
        value, j = _parse_small(t, i)
        if value is None or j <= i:
            i += 1
            continue
        nxt, prev = t[j], t[i - 1] if i else ""
        if (not _NUM.fullmatch(t[i]) and value != AMBIG and float(value) >= 100
                and nxt not in SCALES and nxt not in SPOKEN_K and nxt not in COUNTERS
                and nxt != "phần" and nxt not in MEASURES and prev not in SCALES
                and prev not in ("linh", "lẻ") and prev not in NUMBER_LABELS):
            return True
        i = j
    return False


_TONE_MARKS = "̣̀́̃̉"
_NUMBER_WORDS = set(UNITS) | set(SCALES) | SPOKEN_K | {"mươi", "mười", "trăm", "rưỡi", "linh", "lẻ"}


def _toneless(word: str) -> str:
    nfd = unicodedata.normalize("NFD", word)
    return unicodedata.normalize("NFC", "".join(c for c in nfd if c not in _TONE_MARKS))


_BY_TONELESS: dict[str, set[str]] = {}
for _w in _NUMBER_WORDS:
    _BY_TONELESS.setdefault(_toneless(_w), set()).add(_w)


def tone_slip_amounts(text: str) -> list[int]:
    """Amounts the sentence would hold if a word next to a number had the wrong tone.

    The recognizer often gets the tone of a digit or scale wrong in noise ("sáu mươi bà ngàn",
    "bốn cụ", "sáu trăm cà", "bày tư"). Rewriting those words in the transcript would hide real
    phrases ("bà cụ"), so this only *reads* the toneless variant: a word becomes a number word
    when its toneless spelling matches exactly one number word and a neighbour is a number word.
    If that reading gives different amounts, they are returned as alternatives for the user to
    check. Dev set: caught 15/225 wrong amounts, 0/295 false; held-out: 17/98, 0/142 (D13).
    """
    toks = tokenize(text)
    folded = list(toks)
    for i, w in enumerate(toks):
        if w in _NUMBER_WORDS:
            continue
        cands = _BY_TONELESS.get(_toneless(w), set())
        near = (i > 0 and toks[i - 1] in _NUMBER_WORDS) or (i + 1 < len(toks) and toks[i + 1] in _NUMBER_WORDS)
        if len(cands) == 1 and near:
            folded[i] = next(iter(cands))
    if folded == toks:
        return []
    heard = [a for a in parse_amounts(" ".join(toks)) if isinstance(a, int)]
    other = [a for a in parse_amounts(" ".join(folded)) if isinstance(a, int)]
    return other if other and other != heard else []


def parse_expected(cell: str) -> list[int | str]:
    cell = (cell or "").strip()
    if not cell or cell == "-":
        return []
    return [AMBIG if c.strip() == AMBIG else int(c) for c in cell.split(";")]
