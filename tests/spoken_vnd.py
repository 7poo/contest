"""Independent generator of how Vietnamese speakers say VND amounts (test helper, no parser code).

Used by ``test_voice_text_generated.py`` (random amounts -> spoken text -> parser must recover
them) and by ``evals/asr_bench/holdout.py`` (the same sentences spoken by TTS voices). It is
written from Vietnamese reading rules, not from ``vi_text``, so a parser fix that only special-cases
the hand-written examples does not pass it.

Every generated amount is a whole number of thousands: amounts with a 1–999 đồng tail need
"đồng" spelled out and are rare in speech, so they are covered by hand-written unit tests instead.
"""

from __future__ import annotations

import random

DIGITS = ["không", "một", "hai", "ba", "bốn", "năm", "sáu", "bảy", "tám", "chín"]


def _unit_after_tens(u: int, rng: random.Random) -> str:
    """Last digit after "X mươi" (X >= 2): 1 -> mốt, 4 -> tư/bốn, 5 -> lăm/nhăm."""
    if u == 1:
        return "mốt"
    if u == 4:
        return rng.choice(["tư", "bốn"])
    if u == 5:
        return rng.choice(["lăm", "lăm", "nhăm"])
    return DIGITS[u]


def say_below_1000(n: int, rng: random.Random, *, inner: bool) -> str:
    """0 < n < 1000. ``inner``: a group after a bigger scale, so "không trăm" / "linh" may appear."""
    h, r = divmod(n, 100)
    t, u = divmod(r, 10)
    out: list[str] = []
    if h:
        out += [DIGITS[h], "trăm"]
    elif inner and rng.random() < 0.5:
        out += ["không", "trăm"]
    if t == 0 and u:
        if out:
            out.append(rng.choice(["linh", "lẻ"]))
        out.append(DIGITS[u])
    elif t == 1:
        out.append("mười")
        if u:
            out.append("lăm" if u == 5 else DIGITS[u])
    elif t >= 2:
        if u in (1, 4, 5) and not out and not inner and rng.random() < 0.3:
            # "hai lăm", "ba mốt", "hai tư": only these forms are unambiguous without "mươi";
            # "sáu chín nghìn" may be 6.9 or 69 and the product rule is to ask (AMBIG).
            out += [DIGITS[t], {1: "mốt", 4: "tư", 5: "lăm"}[u]]
        else:
            out += [DIGITS[t], "mươi"]
            if u:
                out.append(_unit_after_tens(u, rng))
    return " ".join(out)


SCALE_WORDS = {
    10**9: ["tỷ", "tỷ", "tỉ"],
    10**6: ["triệu", "triệu", "triệu", "củ"],
    10**3: ["nghìn", "nghìn", "ngàn", "k"],
}


def say_amount(n: int, rng: random.Random) -> str:
    """One natural spoken form of ``n`` VND (n a positive multiple of 1000)."""
    assert n > 0 and n % 1000 == 0
    groups = [(10**9, n // 10**9), (10**6, n // 10**6 % 1000), (10**3, n // 1000 % 1000)]
    groups = [(s, g) for s, g in groups if g]
    top_scale, top = groups[0]
    rest = n - top * top_scale

    # Digit forms, as an ASR model sometimes writes them.
    roll = rng.random()
    if roll < 0.08:
        return f"{n:,}".replace(",", ".") + rng.choice([" đồng", ""])
    if roll < 0.16 and top_scale >= 10**6 and rest % (top_scale // 10) == 0 and top < 1000:
        tenth = rest // (top_scale // 10)
        word = SCALE_WORDS[top_scale][0]
        return f"{top},{tenth} {word}" if tenth else f"{top} {word}"

    top_word = rng.choice(SCALE_WORDS[top_scale])
    if top_scale == 10**6 and top_word == "củ" and top >= 100:
        top_word = "triệu"  # "ba trăm củ" is not said
    head = f"{say_below_1000(top, rng, inner=False)} {top_word}"
    if not rest:
        return head
    sub = top_scale // 1000
    # "hai triệu rưỡi" / "một tỷ hai" / "hai triệu tư": only the leading digit of the next group.
    if rest == top_scale // 2 and rng.random() < 0.6:
        return f"{head} rưỡi"
    if rest % (top_scale // 10) == 0 and rng.random() < 0.5:
        d = rest // (top_scale // 10)
        word = {1: "mốt", 4: "tư", 5: rng.choice(["rưỡi", "năm"])}.get(d, DIGITS[d])
        if d == 5 and word == "năm":
            word = "năm trăm" if top_scale == 10**6 else "năm"
        if word in ("mốt", "tư", "rưỡi") or top_scale > 10**6 or rng.random() < 0.5:
            return f"{head} {word}"
    parts = [head]
    for scale, g in groups[1:]:
        if scale >= sub:
            parts.append(f"{say_below_1000(g, rng, inner=True)} {rng.choice(SCALE_WORDS[scale])}")
    # A skipped group ("một tỷ không triệu ...") is just dropped, as people say it.
    return " ".join(parts)


TEMPLATES = [
    "{a}", "chuyển {a}", "chuyển cho chị lan {a} nhé", "tôi vừa chi {a} tiền chợ",
    "mua cái tủ lạnh {a} có được không", "tháng sau tôi có khoản thưởng {a}",
    "đóng học phí cho con {a} vào tuần sau", "trả nợ thẻ tín dụng {a}",
    "đặt cọc {a} cho chuyến du lịch", "sửa xe hết {a}", "biếu bố mẹ {a} dịp tết",
    "mỗi tháng tôi để riêng {a} cho quỹ khẩn cấp", "khoản vay còn {a}",
    "tiền điện nước tháng này khoảng {a}", "nếu tôi mua laptop {a} thì còn bao nhiêu",
    "ghi lại khoản chi {a} hôm qua", "tôi định trả góp {a} trong mười hai tháng",
    "mua quà sinh nhật {a} cho vợ", "nạp {a} vào ví", "đổi điện thoại cũ được {a}",
]


def money_sentence(rng: random.Random, n: int | None = None) -> tuple[str, int]:
    if n is None:
        n = random_amount(rng)
    return rng.choice(TEMPLATES).format(a=say_amount(n, rng)), n


def random_amount(rng: random.Random) -> int:
    """Amounts with the shapes people actually use: 2–3 significant digits, 10k–5 tỷ."""
    scale = rng.choice([10**4, 10**5, 10**6, 10**6, 10**7, 10**8, 10**9])
    sig = rng.choice([1, 1, 2, 2, 3])
    lead = rng.randint(1, 9) if sig == 1 else rng.randint(10, 99) if sig == 2 else rng.randint(100, 999)
    n = lead * scale // (10 ** (sig - 1))
    n -= n % 1000
    return max(n, 1000)


# Numbers that are not money: the parser must return nothing and must not ask for a unit.
NON_MONEY = [
    "tôi đi làm hai mươi hai ngày một tháng", "nhà tôi có bốn người", "căn hộ rộng tám mươi mét vuông",
    "lãi suất bảy phẩy năm phần trăm một năm", "tôi ba mươi hai tuổi", "trả góp trong hai mươi bốn tháng",
    "xe chạy được hai trăm cây số", "công ty có ba trăm nhân viên", "ngày mười lăm tháng tám",
    "năm hai nghìn không trăm hai mươi sáu", "chung cư tầng mười hai", "đọc xong ba trăm trang sách",
]
