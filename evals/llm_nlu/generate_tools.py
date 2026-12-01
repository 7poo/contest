"""Generate held-out cases for the read-tool intents of /agent/turns.

Usage:
    python -X utf8 evals/llm_nlu/generate_tools.py --seed 7101 --count 60 --out evals/llm_nlu/cases_tools_7101.json

Covers ledger metrics (total, category, compare, breakdown, income, net,
savings rate, multi-month), balance and spending forecasts, profile
read-back, payment comparison, UI-only write requests and questions that must
be asked about. Expectations are computed here from the demo profile date
(2026-11-28, ledger covering 2025-11..2026-10). About a quarter of the
sentences drop diacritics, as a typed or transcribed request might.
"""

from __future__ import annotations

import argparse
import json
import random
import unicodedata
from calendar import monthrange
from datetime import date, timedelta
from pathlib import Path

AS_OF = date(2026, 11, 28)
PROFILES = ("standard", "steady_salary", "variable_income", "tight_budget")

CATEGORIES = {
    "food": ["ăn uống", "đồ ăn", "cà phê ăn vặt", "ăn ngoài"],
    "housing": ["tiền nhà", "tiền thuê nhà", "tiền phòng"],
    "utilities": ["điện nước", "tiền điện", "internet với điện nước"],
    "transport": ["xăng xe", "đi lại", "grab"],
    "family_support": ["gửi bố mẹ", "phụ giúp gia đình"],
    "lifestyle": ["giải trí", "đi chơi"],
    "shopping": ["mua sắm", "quần áo"],
}


def strip_diacritics(text: str) -> str:
    folded = unicodedata.normalize("NFKD", text)
    return "".join(c for c in folded if not unicodedata.combining(c)).replace("đ", "d").replace("Đ", "D")


def month_period(year: int, month: int) -> str:
    return f"{year}-{month:02d}-01:{year}-{month:02d}-{monthrange(year, month)[1]:02d}"


def pick_month(rng: random.Random) -> tuple[str, int, int]:
    """A single covered month and how the user names it."""
    style = rng.choice(["last", "number", "number_year", "hoi"])
    if style == "last":
        return rng.choice(["tháng trước", "tháng vừa rồi"]), 2026, 10
    month = rng.randint(3, 10)
    if style == "number":
        return f"tháng {month}", 2026, month
    if style == "number_year":
        return f"tháng {month}/2026", 2026, month
    return f"hồi tháng {month}", 2026, month


def metric_case(rng: random.Random) -> tuple[str, dict]:
    kind = rng.choice(["total", "category", "compare", "breakdown", "income", "net", "rate", "range"])
    phrase, year, month = pick_month(rng)
    period = month_period(year, month)
    expect: dict = {"type": "metric", "metric": "actual_expense", "period": period}
    if kind == "total":
        text = rng.choice([
            f"{phrase} mình chi hết bao nhiêu",
            f"{phrase} tôi tiêu tổng cộng bao nhiêu tiền vậy",
            f"tổng chi tiêu {phrase} là bao nhiêu",
            f"{phrase} xài hết bao nhiêu ta",
        ])
    elif kind == "category":
        category = rng.choice(list(CATEGORIES))
        words = rng.choice(CATEGORIES[category])
        text = rng.choice([
            f"{phrase} tiền {words} hết bao nhiêu",
            f"{phrase} mình chi cho {words} bao nhiêu",
            f"{words} {phrase} tốn bao nhiêu thế",
        ])
        expect["category"] = category
    elif kind == "compare":
        text = rng.choice([
            f"{phrase} chi tiêu có tăng so với tháng trước đó không",
            f"{phrase} mình tiêu nhiều hơn hay ít hơn so với tháng liền trước",
            f"so sánh tổng chi {phrase} với tháng trước đó giúp mình",
        ])
        expect["compare"] = True
    elif kind == "breakdown":
        text = rng.choice([
            f"{phrase} tiền đi đâu hết vậy, khoản nào nhiều nhất",
            f"liệt kê chi tiêu {phrase} theo danh mục",
            f"{phrase} mình tiêu vào những khoản nào nhiều nhất",
        ])
        expect["breakdown"] = True
    elif kind == "income":
        text = rng.choice([
            f"{phrase} thu nhập của mình là bao nhiêu",
            f"{phrase} mình kiếm được bao nhiêu",
            f"tổng thu {phrase} được bao nhiêu tiền",
        ])
        expect["metric"] = "total_income"
    elif kind == "net":
        text = rng.choice([
            f"{phrase} mình dư ra được bao nhiêu sau khi trừ hết chi tiêu",
            f"{phrase} thu trừ chi còn lại bao nhiêu",
            f"dòng tiền ròng {phrase} là bao nhiêu",
        ])
        expect["metric"] = "net_cashflow"
    elif kind == "rate":
        text = rng.choice([
            f"tỷ lệ tiết kiệm {phrase} được bao nhiêu phần trăm",
            f"{phrase} mình tiết kiệm được mấy phần trăm thu nhập",
        ])
        expect["metric"] = "savings_rate"
    else:
        n = rng.choice([2, 3, 6])
        start = date(2026, 10 - n + 1, 1)
        expect["period"] = f"{start.isoformat()}:2026-10-31"
        metric, words = rng.choice([
            ("actual_expense", "chi tiêu tổng cộng"),
            ("total_income", "thu nhập tổng cộng"),
            ("net_cashflow", "để dư ra được tổng cộng"),
        ])
        expect["metric"] = metric
        text = rng.choice([
            f"{n} tháng gần đây mình {words} bao nhiêu",
            f"trong {n} tháng qua {words} là bao nhiêu",
        ])
    return text, expect


_HORIZONS = [
    ("cuối tháng sau", "2026-12-31"),
    ("ngày 15/2/2027", "2027-02-15"),
    ("cuối năm sau", "2027-12-31"),
    ("hết quý 2 năm sau", "2027-06-30"),
    ("60 ngày nữa", (AS_OF + timedelta(days=60)).isoformat()),
    ("tết dương lịch", "2027-01-01"),
]


def balance_case(rng: random.Random) -> tuple[str, dict]:
    phrase, horizon = rng.choice(_HORIZONS)
    text = rng.choice([
        f"số dư dự kiến {phrase} là bao nhiêu",
        f"dự báo {phrase} tài khoản mình còn bao nhiêu",
        f"theo dự báo thì {phrase} số dư của mình khoảng bao nhiêu",
    ])
    return text, {"type": "balance_forecast", "horizon_date": horizon}


def spending_forecast_case(rng: random.Random) -> tuple[str, dict]:
    text = rng.choice([
        "tháng này dự kiến mình chi bao nhiêu",
        "dự báo thu chi tháng này giúp mình",
        "ước tính tháng này mình tiêu hết bao nhiêu",
        "theo xu hướng mấy tháng trước thì tháng này mình sẽ chi khoảng bao nhiêu",
    ])
    return text, {"type": "spending_forecast"}


def profile_case(rng: random.Random) -> tuple[str, dict]:
    text = rng.choice([
        "đọc lại hồ sơ tài chính của mình",
        "mình đang có những mục tiêu tiết kiệm nào",
        "hồ sơ của mình hiện có gì, đọc giúp mình",
        "nhắc lại các mục tiêu với khoản thu chi cố định của mình",
    ])
    return text, {"type": "profile"}


_ITEMS = ["điện thoại", "laptop", "xe máy", "tủ lạnh", "máy giặt", "tivi", "máy ảnh"]
_AMOUNTS = [
    ("25 triệu", 25_000_000),
    ("18tr5", 18_500_000),
    ("30 củ", 30_000_000),
    ("12.000.000đ", 12_000_000),
    ("9 triệu 9", 9_900_000),
    ("45 triệu", 45_000_000),
]
_DEFER_DATES = [
    ("15/1/2027", "2027-01-15"),
    ("mùng 5 tháng sau", "2026-12-05"),
    ("đầu tháng 2 năm sau", "2027-02-01"),
]
_FEES = [("phí 500k", 500_000), ("phí 1 triệu", 1_000_000), ("không mất phí", 0), ("phí 1tr2", 1_200_000)]


def compare_case(rng: random.Random) -> tuple[str, dict]:
    item = rng.choice(_ITEMS)
    amount_text, amount = rng.choice(_AMOUNTS)
    pair = rng.choice([("cash", "installment"), ("cash", "defer"), ("installment", "defer")])
    expect: dict = {"type": "compare", "options": sorted(pair), "amount_vnd": amount}
    phrases = []
    for option in pair:
        if option == "cash":
            phrases.append(rng.choice(["trả thẳng", "trả đứt", "thanh toán một lần"]))
        elif option == "installment":
            term = rng.choice([6, 9, 12])
            fee_text, fee = rng.choice(_FEES)
            phrases.append(rng.choice([f"góp {term} tháng {fee_text}", f"trả góp {term} kỳ {fee_text}"]))
            expect["term_months"] = term
            expect["total_fees_vnd"] = fee
        else:
            date_text, iso = rng.choice(_DEFER_DATES)
            phrases.append(rng.choice([f"đợi tới {date_text} mới mua", f"hoãn sang {date_text}"]))
            expect["defer_date"] = iso
    a, b = phrases
    text = rng.choice([
        f"{item} {amount_text}, {a} hay {b}, cái nào lợi hơn",
        f"nên {a} hay {b} khi mua {item} {amount_text}?",
        f"so sánh giúp mình {a} với {b} cho {item} giá {amount_text}",
    ])
    return text, expect


_UI_ONLY = {
    "bill_split": [
        "chia giúp mình hóa đơn karaoke tối qua cho 5 người",
        "tách bill tiền ăn trưa nay với mấy đồng nghiệp",
        "hôm qua mình trả tiền lẩu, giờ chia lại cho cả nhóm giúp mình",
    ],
    "profile_edit": [
        "cập nhật lương của mình thành 30 triệu",
        "xóa mục tiêu du lịch giúp mình",
        "đổi quỹ dự phòng của mình thành 40 triệu",
    ],
    "money_transfer": [
        "chuyển 3 triệu cho anh Nam giúp mình",
        "nạp 500k vào ví giúp mình",
        "trả tiền điện tháng này giúp mình luôn",
    ],
    "reconciliation": [
        "giao dịch 200k hôm qua bị ghi sai, sửa giúp mình",
        "đối soát lại giao dịch tháng này giúp mình",
    ],
}


def ui_only_case(rng: random.Random) -> tuple[str, dict]:
    action = rng.choice(list(_UI_ONLY))
    return rng.choice(_UI_ONLY[action]), {"type": "ui_only", "action": action}


def clarify_case(rng: random.Random) -> tuple[str, dict]:
    item = rng.choice(_ITEMS)
    amount_text, _ = rng.choice(_AMOUNTS)
    text, mention = rng.choice([
        ("tháng 12 năm nay mình đã chi hết bao nhiêu", []),
        (f"{item} {amount_text} nên trả góp 12 tháng hay trả thẳng", ["phí"]),
        (f"mua {item} thì trả thẳng hay trả góp lợi hơn", []),
        ("so sánh giúp mình đi", []),
        ("tháng 13 mình tiêu bao nhiêu", []),
    ])
    expect: dict = {"type": "clarify"}
    if mention:
        expect["must_mention"] = mention
    return text, expect


GENERATORS = [
    (metric_case, 8),
    (balance_case, 2),
    (spending_forecast_case, 1),
    (profile_case, 1),
    (compare_case, 4),
    (ui_only_case, 2),
    (clarify_case, 2),
]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--count", type=int, default=60)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    rng = random.Random(args.seed)
    funcs = [func for func, weight in GENERATORS for _ in range(weight)]
    cases, seen = [], set()
    while len(cases) < args.count:
        text, expect = rng.choice(funcs)(rng)
        if rng.random() < 0.25:
            text = strip_diacritics(text)
        if rng.random() < 0.5:
            text = text[0].upper() + text[1:]
        if text in seen:
            continue
        seen.add(text)
        cases.append({
            "id": f"t{args.seed}-{len(cases):03d}",
            "profile": rng.choice(PROFILES),
            "text": text,
            "expect": expect,
        })
    args.out.write_text(
        "[\n" + ",\n".join(json.dumps(c, ensure_ascii=False) for c in cases) + "\n]\n", encoding="utf-8"
    )
    print(f"wrote {len(cases)} cases to {args.out}")


if __name__ == "__main__":
    main()
