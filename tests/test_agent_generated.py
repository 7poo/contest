"""Generated (not hand-picked) requests for the conversation's understanding step.

Sentences are assembled at random from verbs, items, amounts spoken by ``spoken_vnd`` (an
independent generator that shares no code with the parser), terms and dates said in words or
digits, clauses in shuffled order and self-corrections. A rule that only fits the examples in
``test_agent.py`` fails here. Seeds are fixed so any failure is reproducible.
"""

import random
from datetime import date, timedelta

import pytest
from fintwin.agent.nlu import fold, understand
from spoken_vnd import random_amount, say_amount, say_below_1000

AS_OF = date(2026, 11, 28)
PAYDAY = date(2026, 12, 1)
SEEDS = range(6)
N = 300

VERBS = ["mua", "tôi muốn mua", "mình định mua", "em tính sắm", "nếu tôi mua", "cho mình hỏi mua",
         "tôi định tậu", "mua giúp tôi"]
ITEMS = ["điện thoại", "laptop", "xe máy", "tủ lạnh", "máy giặt", "cái tivi", "đôi giày", "bộ bàn ghế",
         "vé máy bay", "máy ảnh", ""]
TAILS = ["", " được không", " có ổn không", " thì sao", " nhé", " có kịp không"]
CORRECTIONS = ["à không", "à nhầm", "à thôi", "không phải, ", "nhầm rồi,", "khoan, đổi thành"]


def say_count(n, rng):
    return str(n) if rng.random() < 0.4 else say_below_1000(n, rng, inner=False)


def say_date(d, rng):
    day, month = say_count(d.day, rng), say_count(d.month, rng)
    lead = rng.choice(["ngày", "ngày", "mùng"]) if d.day <= 10 else "ngày"
    return f"{lead} {day} tháng {month}" if rng.random() < 0.85 else f"{d.day}/{d.month}"


def purchase_amount(rng):
    return max(random_amount(rng), 10_000)


def run(text):
    return understand(text, as_of=AS_OF, next_income=PAYDAY)


@pytest.mark.parametrize("seed", SEEDS)
def test_generated_purchase_requests(seed):
    rng = random.Random(seed)
    bad = []
    for _ in range(N):
        n = purchase_amount(rng)
        text = f"{rng.choice(VERBS)} {rng.choice(ITEMS)} {say_amount(n, rng)}{rng.choice(TAILS)}".replace("  ", " ")
        u = run(text)
        if u.amount_vnd != n or u.amount_issue or not u.purchase_words:
            bad.append((text, n, u.amount_vnd, u.amount_issue))
    assert not bad, bad[:5]


@pytest.mark.parametrize("seed", SEEDS)
def test_generated_installment_details_in_any_order(seed):
    rng = random.Random(100 + seed)
    bad = []
    for _ in range(N):
        term = rng.randint(2, 36)
        fees = rng.choice([0, rng.randint(1, 40) * 100_000])
        first_due = AS_OF + timedelta(days=rng.randint(1, 300))
        fee_clause = ("miễn phí" if fees == 0 and rng.random() < 0.5
                      else f"{rng.choice(['phí', 'tổng phí', 'phí trả góp là', 'phí chuyển đổi'])} "
                           f"{say_amount(fees, rng) if fees else 'không đồng'}")
        clauses = [f"trả góp {say_count(term, rng)} tháng", fee_clause,
                   f"{rng.choice(['kỳ đầu', 'kỳ đầu tiên', 'kỳ đầu trả'])} {say_date(first_due, rng)}"]
        rng.shuffle(clauses)
        text = rng.choice(["", "nếu ", "thế "]) + ", ".join(clauses) + rng.choice(["", " thì sao", " nhé"])
        u = run(text)
        got = (u.payment_type, u.term_months, u.fees_vnd, u.first_due_date)
        if got != ("installment", term, fees, first_due):
            bad.append((text, got, (term, fees, first_due)))
    assert not bad, bad[:5]


@pytest.mark.parametrize("seed", SEEDS)
def test_generated_self_corrections_keep_the_last_amount(seed):
    rng = random.Random(200 + seed)
    bad = []
    for _ in range(N):
        first, second = purchase_amount(rng), purchase_amount(rng)
        if first == second:
            continue
        text = (f"{rng.choice(VERBS)} {rng.choice(ITEMS)} {say_amount(first, rng)} "
                f"{rng.choice(CORRECTIONS)} {say_amount(second, rng)}").replace("  ", " ")
        u = run(text)
        if u.amount_vnd != second or not u.corrected:
            bad.append((text, second, u.amount_vnd))
    assert not bad, bad[:5]


@pytest.mark.parametrize("seed", SEEDS)
def test_generated_horizon_questions(seed):
    rng = random.Random(300 + seed)
    bad = []
    for _ in range(N):
        days = rng.randint(2, 200)
        unit, expected = rng.choice([("ngày", AS_OF + timedelta(days=days)),
                                     ("tuần", AS_OF + timedelta(days=7 * min(days, 40)))])
        count = days if unit == "ngày" else min(days, 40)
        ask = rng.choice(["tôi còn chi được bao nhiêu", "mình tiêu được bao nhiêu tiền",
                          "tình hình tài chính", "số dư thấp nhất là bao nhiêu"])
        text = f"{ask} trong {say_count(count, rng)} {unit} {rng.choice(['tới', 'nữa'])}"
        u = run(text)
        if not u.summary or u.horizon_date != expected or u.has_purchase_detail():
            bad.append((text, u.horizon_date, expected))
    assert not bad, bad[:5]


def test_generated_purchases_typed_without_tones():
    """Typed on a keyboard without Vietnamese input: number words still read, nothing invented.

    Known limit (measured, seed 400): an item whose last word is itself a digit word once the
    tones are gone ("vé máy bay" + "bay triệu") can be read into the amount. Every *wrong*
    amount must come from that case; the reply always says the amount it used, so the user sees it.
    """
    rng = random.Random(400)
    total, right, wrong = 0, 0, []
    digit_words = {"mot", "hai", "ba", "bon", "nam", "sau", "bay", "tam", "chin", "tu", "lam"}
    for _ in range(1500):
        n = purchase_amount(rng)
        item = rng.choice(ITEMS)
        text = fold(f"mua {item} {say_amount(n, rng)}")
        u = run(text)
        total += 1
        right += u.amount_vnd == n
        if u.amount_vnd not in (None, n):
            wrong.append((text, n, u.amount_vnd, fold(item).split()[-1] if item else ""))
    assert right / total > 0.95, right / total
    unexplained = [w for w in wrong if w[3] not in digit_words]
    assert not unexplained, unexplained[:5]


@pytest.mark.parametrize("text", [
    "hôm nay trời đẹp quá", "cảm ơn bạn nhiều", "tôi ba mươi hai tuổi", "nhà tôi có bốn người",
    "lãi suất bảy phẩy năm phần trăm một năm", "tôi đi làm hai mươi hai ngày một tháng",
])
def test_small_talk_and_non_money_numbers_are_not_purchases(text):
    u = run(text)
    assert u.amount_vnd is None and not u.purchase_words and u.payment_type is None
