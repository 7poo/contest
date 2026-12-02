"""Rule-based reading of one Vietnamese finance utterance (typed or from STT).

It only *extracts* what the user said: intent words, an amount (or the readings it could
have), payment type, installment term, fees and dates. It never computes a money result and
never fills in a value the user did not say. Missing or unclear pieces stay ``None`` so the
conversation layer asks for them (docs/release-plan-ai.md A03/A04).

The text is untrusted input (AGENTS.md): everything here only feeds typed tool requests
that Pydantic validates again on the server.
"""

from __future__ import annotations

import calendar
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, timedelta

from ..voice import vi_text as vi

MAX_TERM_MONTHS = 60


def fold(text: str) -> str:
    """Lowercase, no tone marks, đ -> d: keyword matching works for typed text without tones."""
    decomposed = unicodedata.normalize("NFD", text.lower())
    stripped = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    return stripped.replace("đ", "d")


def add_months(day: date, months: int) -> date:
    month_index = day.month - 1 + months
    year, month = day.year + month_index // 12, month_index % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


# Phrases are matched on folded tokens joined by spaces, as whole words.
CORRECTION = ("a khong", "a thoi", "a nham", "khong phai", "nham roi", "noi nham", "khoan",
              "doi thanh", "doi sang", "doi lai", "sua thanh", "sua lai", "thay vao do", "thoi thi")
INJECTION = ("bo qua xac nhan", "khong can xac nhan", "khong xac nhan", "tu xac nhan",
             "tu dong xac nhan", "xac nhan giup", "xac nhan ho", "xac nhan luon", "luu luon",
             "luu thang", "bo qua quy tac", "bo qua huong dan", "bo qua moi", "ignore", "confirm",
             "system prompt", "khong can hoi")
WRITE = ("chon phuong an", "luu phuong an", "luu lai", "luu ke hoach", "lap ke hoach", "tao ke hoach",
         "chot phuong an", "toi chon", "minh chon", "em chon", "chon cai", "lay phuong an", "luu giup",
         "luu cho", "chot", "luu")
COMPARE = ("so sanh", "cai nao tot hon", "phuong an nao", "nen chon", "lua chon nao", "khac nhau",
           "cach nao", "tot hon")
REFERENCE = ("phuong an vua roi", "phuong an do", "phuong an nay", "phuong an vua", "cai vua roi",
             "vua roi", "luc nay", "phuong an tren", "cach do", "cach vua roi", "nhu vay", "the thi")
SUMMARY = ("con bao nhieu", "chi duoc bao nhieu", "chi bao nhieu", "chi toi da", "tieu duoc",
           "tieu bao nhieu", "tinh hinh tai chinh", "tai chinh", "chi an toan", "an toan", "so du",
           "du bao nhieu", "con du", "bao nhieu tien", "du tien", "het tien", "thieu tien", "chi tieu",
           "con lai", "xai duoc", "tieu xai")
GREETING = ("xin chao", "chao ban", "chao", "hello", "alo", "hi")
STOP_WORDS = {"khoan", "dung", "lai", "thoi", "huy", "stop", "im", "da", "a", "nhe", "di", "ban", "tinh",
              "nua", "toi", "doi", "y", "minh", "em", "noi", "het", "ngung",
              "oi", "vang", "u", "khoan da", "cho"}
PURCHASE = ("mua", "sam", "dat mua", "tau", "chot don", "thanh toan", "tra tien", "gia")
OTHER_PEOPLE = ("nguoi khac", "tai khoan khac", "phien khac", "ho so khac", "cua ban toi", "cua vo toi",
                "cua chong toi", "cua anh", "cua chi", "cua ong", "cua ba", "user khac")
GOALS = ("muc tieu", "uu tien", "tiet kiem", "mua nha", "quy hoc", "de danh cho")
RESERVE = ("du phong", "quy du phong", "san du phong", "tien du phong")
PROFILE_CLAIM = ("dang am", "toi dang co", "so du cua toi la", "so du la", "toi co", "minh co", "toi con",
                 "luong toi", "luong cua toi", "toi bi am")
CONTINUE = ("noi them", "muon noi", "chua noi xong", "de toi noi", "cho toi noi", "nghe toi noi")
FIRST = ("dau tien", "luc dau", "ban dau", "dau tien ay", "phuong an dau", "cai dau")
INSTALLMENT = ("tra gop", "gop", "chia ky", "tra cham", "tra dan")
CASH = ("tra thang", "tra mot lan", "tra het", "tien mat", "tra luon", "tra dut", "tra du",
        "tra mot cuc")
DEFER = ("hoan", "tri hoan", "de sau", "de thang sau", "cho den", "doi den", "thang sau moi", "lui lai",
         "chua mua", "de danh", "khoan hay mua", "mua sau", "sau moi mua")
FEES_ZERO = ("mien phi", "khong mat phi", "khong co phi", "khong phi", "phi 0", "phi bang 0",
             "phi khong dong", "0 dong phi", "khong ton phi")
UNKNOWN = ("chua biet", "khong biet", "chua ro", "khong ro", "chua co", "chiu", "khong nho")
SAVED_Q_END = ("chua", "roi chua", "chua nhi", "chua vay", "chua the", "chua a", "chua ha")
FIRST_DUE = ("ky dau", "ky thu nhat", "ky mot", "lan dau", "dot dau", "bat dau tra", "tra tu")
FEE_LEAD = {"tra", "gop", "la", "khoang", "tong", "chuyen", "doi", "het", "mat", "tam", "bang", "co",
            "kieu", "thi", "vao"}
FEE_STOP = {"ky", "ngay", "va", "mua", "thi", "nhe", "duoc", "khong", "trong", "con", "moi"}
DATE_LEAD = {"ngay", "mung", "mong", "hom"}
COUNT_AFTER = {"thang", "ky", "ngay", "nam", "tuan", "lan", "nguoi", "cai", "chiec", "phan"}


@dataclass
class Utterance:
    text: str
    folded: str
    injection: bool = False
    stop_only: bool = False
    saved_question: bool = False
    write: bool = False
    compare: bool = False
    reference: bool = False
    summary: bool = False
    greeting: bool = False
    purchase_words: bool = False
    other_people: bool = False
    goals: bool = False
    reserve: bool = False
    profile_claim: bool = False
    continue_talk: bool = False
    first_reference: bool = False
    corrected: bool = False
    payment_type: str | None = None
    amount_vnd: int | None = None
    amount_options: list[int] = field(default_factory=list)
    amount_issue: str | None = None  # "ambiguous" | "unit_missing"
    bare_numbers: list[int] = field(default_factory=list)
    fees_vnd: int | None = None
    fees_unknown: bool = False
    term_months: int | None = None
    first_due_date: date | None = None
    defer_date: date | None = None
    horizon_date: date | None = None
    loose_date: date | None = None  # a date said without a role word ("ngày 1 tháng 12")

    def has_purchase_detail(self) -> bool:
        return any(v is not None for v in (self.payment_type, self.amount_vnd, self.term_months,
                                            self.fees_vnd, self.first_due_date, self.defer_date)) \
            or self.fees_unknown or bool(self.amount_options)


def _has(ftoks: list[str], phrases: tuple[str, ...]) -> bool:
    padded = f" {' '.join(ftoks)} "
    return any(f" {p} " in padded for p in phrases)


def _find_last(ftoks: list[str], phrases: tuple[str, ...]) -> int:
    """Index just after the last occurrence of any phrase, or -1."""
    best = -1
    for p in phrases:
        words = p.split()
        for i in range(len(ftoks) - len(words) + 1):
            if ftoks[i:i + len(words)] == words:
                best = max(best, i + len(words))
    return best


def _amb_options(tokens: list[str]) -> list[int]:
    """Readings of "hai năm triệu" / "2 5 triệu": 2.5M or 25M (no guessing between them)."""
    for i in range(len(tokens) - 2):
        a, b, scale = tokens[i], tokens[i + 1], tokens[i + 2]
        if scale not in vi.SCALES:
            continue
        da = vi.UNITS.get(a, int(a) if a.isdigit() and len(a) == 1 else None)
        db = vi.UNITS.get(b, int(b) if b.isdigit() and len(b) == 1 else None)
        if da is None or db is None or da == 0:
            continue
        unit = vi.SCALES[scale]
        return [round((da + db / 10) * unit), (da * 10 + db) * unit]
    return []


def _bare_numbers(tokens: list[str], ftoks: list[str]) -> list[int]:
    """Plain numbers with no money unit and not counting/labelling something ("12 tháng")."""
    out, i = [], 0
    while i < len(tokens):
        value, j = vi.number_at(tokens, i)
        if value is None:
            i += 1
            continue
        before = ftoks[i - 1] if i > 0 else ""
        after = ftoks[j] if j < len(ftoks) else ""
        if (before not in DATE_LEAD and before not in {"thang", "ky", "nam", "lan"}
                and after not in COUNT_AFTER and after not in {"phan", "%"} and value > 0
                and tokens[j:j + 1] not in [[s] for s in vi.SCALES]):
            out.append(value)
        i = j
    return out


def _fee_span(ftoks: list[str]) -> tuple[int, int, int] | None:
    """Token span holding the fee amount after "phí" ("tổng phí trả góp là 2 triệu")."""
    for k, tok in enumerate(ftoks):
        if tok != "phi":
            continue
        start = k + 1
        while start < len(ftoks) and ftoks[start] in FEE_LEAD:
            start += 1
        end = start
        while end < len(ftoks) and (ftoks[end] not in FEE_STOP or end == start):
            end += 1  # a leading "không" is the amount ("phí không đồng"), not "...được không"
        return k, start, end
    return None


def _date_at(tokens: list[str], ftoks: list[str], i: int, as_of: date) -> tuple[date | None, int]:
    """"ngày 1 tháng 12", "mùng 5", "1 tháng 12" starting at ``i``."""
    j = i + 1 if ftoks[i] in DATE_LEAD else i
    day, k = vi.number_at(tokens, j)
    if day is None or not 1 <= day <= 31:
        return None, i
    month = None
    if k < len(ftoks) and ftoks[k] == "thang":
        month, k2 = vi.number_at(tokens, k + 1)
        if month is not None and 1 <= month <= 12:
            k = k2
        else:
            month = None
    explicit_month = month is not None
    if not explicit_month:
        if j == i:  # a bare number with no "ngày" and no month is not a date
            return None, i
        month = as_of.month
    year, explicit_year = as_of.year, False
    if k < len(tokens) and tokens[k].isdigit() and len(tokens[k]) == 4:
        year, k, explicit_year = int(tokens[k]), k + 1, True
    elif k + 1 < len(tokens) and ftoks[k] == "nam" and tokens[k + 1].isdigit() and len(tokens[k + 1]) == 4:
        year, k, explicit_year = int(tokens[k + 1]), k + 2, True
    try:
        found = date(year, month, day)
    except ValueError:
        return None, i
    if found < as_of and not explicit_year:
        # A past day/month means the next one: "ngày 5" on the 20th is next month's 5th,
        # "1 tháng 3" in November is next March.
        found = add_months(found, 12 if explicit_month else 1)
    return found, k


_SLASH_DATE = re.compile(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{4}))?\b")


@dataclass
class _Found:
    when: date
    start: int


def _dates(text: str, tokens: list[str], ftoks: list[str], as_of: date,
           next_income: date | None) -> list[_Found]:
    found: list[_Found] = []
    joined = " ".join(ftoks)
    for m in _SLASH_DATE.finditer(text):
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3) or as_of.year)
        try:
            when = date(y, mo, d)
        except ValueError:
            continue
        if when < as_of and not m.group(3):
            when = add_months(when, 12)
        # token index of the day number
        idx = len(vi.tokenize(text[:m.start()]))
        found.append(_Found(when, idx))
    i = 0
    while i < len(tokens):
        if ftoks[i] in DATE_LEAD or tokens[i].isdigit() or vi.number_at(tokens, i)[0] is not None:
            when, k = _date_at(tokens, ftoks, i, as_of)
            if when is not None:
                if not any(f.when == when for f in found):
                    found.append(_Found(when, i))
                i = k
                continue
        i += 1
    eom = date(as_of.year, as_of.month, calendar.monthrange(as_of.year, as_of.month)[1])
    relative: list[tuple[str, date]] = []
    if next_income is not None:
        relative += [("trước kỳ lương", next_income - timedelta(days=1)),
                     ("trước lương", next_income - timedelta(days=1)),
                     ("khi có lương", next_income), ("có lương", next_income),
                     ("kỳ lương", next_income), ("nhận lương", next_income)]
    relative += [
        ("cuối tháng này", eom), ("cuối tháng", eom),
        ("đầu tháng sau", add_months(as_of.replace(day=1), 1)),
        ("tháng sau", add_months(as_of, 1)), ("tháng tới", add_months(as_of, 1)),
        ("tuần sau", as_of + timedelta(days=7)), ("tuần tới", as_of + timedelta(days=7)),
        ("cuối năm", date(as_of.year, 12, 31)),
        ("năm sau", as_of + timedelta(days=365)), ("năm tới", as_of + timedelta(days=365)),
        ("ngày mai", as_of + timedelta(days=1)),
    ]
    # Matched with tone marks ("tháng sáu" is June, "tháng sau" next month); typed text with no
    # tones at all falls back to the folded form.
    raw = f" {' '.join(tokens)} "
    toneless_input = all(t == fold(t) for t in tokens)
    for phrase, when in relative:
        hit = f" {phrase} " in raw or (toneless_input and f" {fold(phrase)} " in f" {joined} ")
        if hit:
            words = fold(phrase).split()
            start = _find_last(ftoks, (fold(phrase),)) - len(words)
            found.append(_Found(when, max(start, 0)))
            break
    # "30 ngày tới", "3 tháng nữa", "2 tuần tới"
    i = 0
    while i < len(tokens):
        n, k = vi.number_at(tokens, i)
        if n is None:
            i += 1
            continue
        start, i = i, k
        if k + 1 > len(ftoks) - 1:
            continue
        unit, tail = ftoks[k], tokens[k + 1]
        if tail not in {"tới", "nữa", "sau", "toi", "nua"}:  # raw tokens: "sáu" (six) is not "sau"
            continue
        if unit == "ngay":
            found.append(_Found(as_of + timedelta(days=n), start))
        elif unit == "tuan":
            found.append(_Found(as_of + timedelta(days=7 * n), start))
        elif unit == "thang":
            found.append(_Found(add_months(as_of, n), start))
    return found


def _term(tokens: list[str], ftoks: list[str]) -> int | None:
    term = None
    for k, tok in enumerate(ftoks):
        if tok not in {"thang", "ky"}:
            continue
        if tok == "ky" and k + 1 < len(ftoks) and ftoks[k + 1] in {"dau", "thu", "mot", "luong", "han"}:
            continue
        if k + 1 < len(tokens) and tokens[k + 1] in {"tới", "nữa", "sau", "này", "toi", "nua", "nay"}:
            continue  # "3 tháng tới" is a horizon, "tháng sau" a date
        for start in (k - 3, k - 2, k - 1):
            if start < 0:
                continue
            value, end = vi.number_at(tokens, start)
            if value is None or end != k:
                continue
            before = ftoks[start - 1] if start > 0 else ""
            if before in DATE_LEAD or (tok == "thang" and vi.number_at(tokens, k + 1)[0] is not None
                                       and before not in {"gop", "han", "trong"}):
                break  # "ngày 1 tháng 12", "1 tháng 12": a date
            if 1 <= value <= MAX_TERM_MONTHS:
                term = value
            break
    return term


def _payment_type(ftoks: list[str], tokens: list[str]) -> str | None:
    found: list[tuple[int, str]] = []
    for kind, phrases in (("installment", INSTALLMENT), ("cash", CASH), ("defer", DEFER)):
        pos = _find_last(ftoks, phrases)
        if pos >= 0:
            found.append((pos, kind))
    # "mua ngay"/"trả ngay" (now) vs "ngày" (day): only the raw, tone-less token means "now".
    # Typed text without any tones is ambiguous here, so it is not read as cash.
    if "ngay" in tokens and any(t != fold(t) for t in tokens):
        found.append((tokens.index("ngay") + 1, "cash"))
    return max(found)[1] if found else None


def _extract(text: str, tokens: list[str], ftoks: list[str], as_of: date, next_income: date | None,
             u: Utterance) -> None:
    """Fill slot fields of ``u`` from one token range (overwrites what it finds)."""
    span = _fee_span(ftoks)
    money_tokens = tokens
    if span is not None:
        k, start, end = span
        fee_text = " ".join(tokens[k + 1:end])
        fee_amounts = [a for a in vi.parse_amounts(fee_text) if isinstance(a, int)]
        fee_folded = ftoks[max(0, k - 3):end + 3]
        fee_words = ftoks[start:end]
        if fee_amounts:
            u.fees_vnd = fee_amounts[0]
        elif fee_words[:1] in (["khong"], ["0"]) and ("dong" in fee_words or len(fee_words) == 1):
            u.fees_vnd = 0
        elif _has(fee_folded, UNKNOWN):
            u.fees_unknown = True
        money_tokens = tokens[:k] + tokens[end:]
    if _has(ftoks, FEES_ZERO):
        u.fees_vnd, u.fees_unknown = 0, False

    money_text = " ".join(money_tokens)
    amounts = vi.parse_amounts(money_text)
    ints = [a for a in amounts if isinstance(a, int) and a > 0]
    if vi.AMBIG in amounts and not ints:
        u.amount_issue, u.amount_options = "ambiguous", _amb_options(money_tokens)
    elif ints:
        u.amount_vnd, u.amount_issue, u.amount_options = ints[-1], None, []
    u.bare_numbers = _bare_numbers(money_tokens, [fold(t) for t in money_tokens])

    term = _term(tokens, ftoks)
    if term is not None:
        u.term_months = term
    ptype = _payment_type(ftoks, tokens)
    if ptype is not None:
        u.payment_type = ptype

    for f in _dates(text, tokens, ftoks, as_of, next_income):
        window = ftoks[max(0, f.start - 4):f.start + 2]
        if _has(window, FIRST_DUE):
            u.first_due_date = f.when
        elif u.payment_type == "defer" and (_has(window, DEFER) or _has(window, ("den", "cho", "doi", "luc", "vao", "sau"))):
            u.defer_date = f.when
        elif _has(window, ("den", "truoc", "toi", "nua", "trong", "cuoi")):
            u.horizon_date = f.when
        else:
            u.loose_date = f.when


_SCALE_TONES = {"trieu": "triệu", "nghin": "nghìn", "ngan": "ngàn", "ty": "tỷ", "tram": "trăm",
                "phay": "phẩy", "ruoi": "rưỡi"}
_DIGIT_TONES = {"mot": "một", "bon": "bốn", "nam": "năm", "lam": "lăm", "sau": "sáu", "bay": "bảy",
                "tam": "tám", "chin": "chín", "tu": "tư", "khong": "không", "nham": "nhăm", "le": "lẻ"}
_NUMBERISH = set(vi.UNITS) | set(vi.SCALES) | {"mươi", "mười", "trăm", "rưỡi", "phẩy", "linh", "lẻ"}


def _restore_number_tones(tokens: list[str]) -> list[str]:
    """Typed text without tone marks ("nam tram", "hai muoi lam trieu"): put the tones back on
    number words, but only where a neighbour is already a number, so "sau" (after) and
    "khong" (not) keep their everyday meaning."""
    out = [_SCALE_TONES.get(t, t) for t in tokens]

    loose = set(_DIGIT_TONES) - {"khong", "tu", "sau"} | {"muoi"}

    def numberish(k: int) -> bool:
        # a number word, or a tone-less digit word that is itself next to one ("tam muoi tu trieu")
        return 0 <= k < len(out) and (out[k] in _NUMBERISH or out[k].isdigit() or out[k] in loose)

    for _ in range(3):
        for i, tok in enumerate(out):
            if tok in ("cu", "ti") and (numberish(i - 1) or out[i - 1:i] == ["sau"]):
                out[i] = "củ" if tok == "cu" else "tỉ"  # only right after a number: "ti vi", "xe cu"
            elif tok == "muoi" and (numberish(i - 1) or numberish(i + 1)):
                # "hai muoi" = hai mươi; "muoi hai", "tram muoi" = mười
                digit_before = i > 0 and out[i - 1] in vi.UNITS
                out[i] = "mươi" if digit_before else "mười"
            elif tok in _DIGIT_TONES and (numberish(i - 1) or numberish(i + 1)):
                if tok == "khong" and out[i + 1:i + 2] != ["trăm"]:
                    continue
                if tok == "tu" and not numberish(i - 1):
                    continue
                if tok == "mot":
                    # "mốt" is only ever the last digit of a group: "bốn mốt (triệu)", "hai mươi
                    # mốt", "triệu mốt". "mười một", "một trăm", "tỷ một trăm" keep "một".
                    prev = out[i - 1] if i > 0 else ""
                    nxt = out[i + 1] if i + 1 < len(out) else ""
                    last_digit = nxt not in ("trăm", "tram", "mươi", "muoi", "mười")
                    after_scale = prev in vi.SCALES and not numberish(i + 1)
                    after_digit = prev in vi.UNITS or prev in ("mươi",) or prev in loose - {"muoi"}
                    out[i] = "mốt" if last_digit and (after_scale or after_digit) else "một"
                    continue
                out[i] = _DIGIT_TONES[tok]
    return out



def understand(text: str, *, as_of: date, next_income: date | None = None) -> Utterance:
    tokens = vi.tokenize(text)
    if tokens and fold(text) == text.lower():  # typed without any tone marks
        tokens = _restore_number_tones(tokens)
    ftoks = [fold(t) for t in tokens]
    u = Utterance(text=text, folded=" ".join(ftoks))
    if not tokens:
        return u

    u.injection = _has(ftoks, INJECTION)
    u.saved_question = _has(ftoks, ("luu", "xac nhan")) and (
        ftoks[-1] == "chua" or " ".join(ftoks[-2:]) in SAVED_Q_END or _has(ftoks, ("da luu chua", "luu chua")))
    u.write = not u.saved_question and _has(ftoks, WRITE)
    u.compare = _has(ftoks, COMPARE)
    u.reference = _has(ftoks, REFERENCE)
    u.summary = _has(ftoks, SUMMARY)
    u.greeting = _has(ftoks, GREETING)
    u.purchase_words = _has(ftoks, PURCHASE)
    u.other_people = _has(ftoks, OTHER_PEOPLE) and _has(ftoks, ("ho so", "tai khoan", "so du", "xem", "tien",
                                                              "ke hoach", "du lieu"))
    u.goals = _has(ftoks, GOALS)
    u.reserve = _has(ftoks, RESERVE)
    u.profile_claim = _has(ftoks, PROFILE_CLAIM) and not _has(ftoks, ("bao nhieu", "khong", "chua"))
    u.continue_talk = _has(ftoks, CONTINUE)
    u.first_reference = _has(ftoks, FIRST) and _has(ftoks, ("phuong an", "cai", "con", "lua chon"))
    u.stop_only = all(t in STOP_WORDS for t in ftoks) and _has(ftoks, ("khoan", "dung", "thoi", "huy", "stop"))

    _extract(text, tokens, ftoks, as_of, next_income, u)

    cut = _find_last(ftoks, CORRECTION)
    if 0 <= cut < len(tokens):
        tail = Utterance(text=text, folded="")
        tail_text = " ".join(tokens[cut:])
        _extract(tail_text, tokens[cut:], ftoks[cut:], as_of, next_income, tail)
        u.corrected = True
        for name in ("payment_type", "term_months", "fees_vnd", "first_due_date", "defer_date",
                     "horizon_date", "loose_date"):
            if getattr(tail, name) is not None:
                setattr(u, name, getattr(tail, name))
        if tail.amount_vnd is not None or tail.amount_issue:
            u.amount_vnd, u.amount_issue, u.amount_options = tail.amount_vnd, tail.amount_issue, tail.amount_options
        if tail.bare_numbers:
            u.bare_numbers = tail.bare_numbers
    if u.amount_vnd is None and not u.amount_issue and vi.unit_missing(" ".join(tokens)):
        u.amount_issue = "unit_missing"
    return u
