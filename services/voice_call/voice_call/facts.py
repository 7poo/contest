"""Facts tất định cho cuộc gọi. LLM chỉ diễn đạt; mọi con số được tính ở đây.

`FactsProvider` là điểm nối: hiện có `SeedFactsProvider` (đọc seed demo của `fintwin`, chỉ đọc,
không ghi `__pycache__` vào API) và `StaticFactsProvider` (test). Khi tích hợp, thêm provider gọi
typed tools của API theo bearer của phiên (`metric.query`, `profile.read`…) mà không đổi phần còn lại.
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Protocol

from .text import vnd_words

API_SRC = Path(__file__).resolve().parents[2] / "api"

CATEGORY_VI = {
    "housing": "nhà ở", "food": "ăn uống", "utilities": "điện nước", "transport": "đi lại",
    "family_support": "hỗ trợ gia đình", "lifestyle": "chi tiêu linh hoạt", "shopping": "mua sắm",
    "medical": "sức khỏe", "education": "học tập",
}
GOAL_VI = {"Emergency fund": "quỹ khẩn cấp", "Annual travel": "du lịch hằng năm",
           "Tax buffer": "quỹ dự phòng thuế", "Tuition buffer": "quỹ học phí",
           "demo emergency top-up": "bổ sung quỹ khẩn cấp"}
DISCRETIONARY = {"food", "lifestyle", "shopping"}

# "Nghĩ đến người khác": quy đổi bằng số liệu có nguồn, không dùng hình ảnh định kiến.
# ⚠️ Xác minh đơn giá và kênh quyên góp chính thức trước demo.
GIVING_UNIT = {"unit_vnd": 10_000, "unit_vi": "suất ăn trưa bán trú cho học sinh vùng cao",
               "source": "Báo Văn Hóa: 7.000–10.000 đ/suất (lấy mức trên)", "verified": False}


class FactsProvider(Protocol):
    def facts(self, profile_id: str) -> dict: ...


class StaticFactsProvider:
    def __init__(self, data: dict[str, dict]):
        self.data = data

    def facts(self, profile_id: str) -> dict:
        return self.data[profile_id]


class SeedFactsProvider:
    """Tính facts tháng hoàn chỉnh gần nhất từ seed demo của API (chỉ đọc)."""

    def facts(self, profile_id: str) -> dict:
        return _seed_facts(profile_id)

    @staticmethod
    def profiles() -> list[str]:
        return list(_seed()._PROFILES_BY_ID)


def _seed():
    sys.dont_write_bytecode = True     # không tạo __pycache__ trong services/api
    if str(API_SRC) not in sys.path:
        sys.path.insert(0, str(API_SRC))
    from fintwin import seed
    return seed


@lru_cache(maxsize=8)
def _seed_facts(profile_id: str) -> dict:
    seed = _seed()
    p = seed._PROFILES_BY_ID[profile_id]
    _, _, months = seed._history_window(seed.DEMO_AS_OF_DATE)
    rows = seed._build_transactions(p, months)
    by_m: dict[str, dict] = defaultdict(lambda: {"spent": 0, "income": 0, "cat": defaultdict(int),
                                                 "cnt": defaultdict(int)})
    for r in rows:
        b = by_m[r["transaction_date"].strftime("%Y-%m")]
        if r["direction"] == "income":
            b["income"] += r["amount_vnd"]
        else:
            b["spent"] += r["amount_vnd"]
            b["cat"][r["category"]] += r["amount_vnd"]
            b["cnt"][r["category"]] += 1
    months_sorted = sorted(by_m)
    m = months_sorted[-1]
    cur, prev = by_m[m], by_m[months_sorted[-2]]
    cats = sorted(cur["cat"].items(), key=lambda kv: -kv[1])
    top_c, top_v = next(((c, v) for c, v in cats if c in DISCRETIONARY), cats[0])
    saved = cur["income"] - cur["spent"]
    upcoming = sorted(p.cashflow_items, key=lambda c: c.due_date)
    out = {
        "month": m,
        "income": cur["income"],
        "total_spent": cur["spent"],
        "saved_this_month": saved,
        "savings_rate_pct": round(100 * saved / cur["income"], 1) if cur["income"] else None,
        "vs_last_month_pct": round(100 * (cur["spent"] - prev["spent"]) / prev["spent"], 1),
        "top_flexible_category": {"name": CATEGORY_VI.get(top_c, top_c), "amount": top_v,
                                  "count": cur["cnt"][top_c]},
        "safe_to_spend": max(0, p.balance_vnd - p.reserve_vnd - sum(
            c.amount_vnd for c in upcoming if c.kind == "expense" and c.due_date < date(2026, 12, 1))),
        "reserve_floor": p.reserve_vnd,
        "next_income": next(({"date": c.due_date.isoformat(), "amount": c.amount_vnd}
                             for c in upcoming if c.kind == "income"), None),
        "goals": [{"name": g.name, "target": g.target_vnd, "funded": g.funded_vnd,
                   "remaining": g.target_vnd - g.funded_vnd, "deadline": g.deadline.isoformat()}
                  for g in p.goals],
    }
    out["budget_score"] = max(1, min(10, round((out["savings_rate_pct"] or 9) / 3)))
    overspend = max(0, cur["cat"].get("lifestyle", 0) - 1_000_000)
    if overspend:
        out["giving_compare"] = {"overspend": overspend, "units": overspend // GIVING_UNIT["unit_vnd"],
                                 "unit_vi": GIVING_UNIT["unit_vi"]}
    return out


# ── Facts cho prompt: số tiền/ngày ở DẠNG NÓI, khóa tiếng Việt (LLM không đếm nhầm số 0,
#    không đọc tên trường tiếng Anh như "safe to spend").
MONEY_KEYS = {"income", "total_spent", "saved_this_month", "amount", "safe_to_spend", "reserve_floor",
              "target", "funded", "remaining", "overspend"}
KEY_VI = {
    "month": "thang", "income": "thu_nhap_thang", "total_spent": "tong_chi_thang",
    "saved_this_month": "de_danh_duoc_thang", "savings_rate_pct": "ty_le_de_danh_pct",
    "vs_last_month_pct": "chi_so_voi_thang_truoc_pct", "top_flexible_category": "danh_muc_linh_hoat_lon_nhat",
    "safe_to_spend": "con_tieu_duoc_an_toan", "reserve_floor": "san_du_phong", "next_income": "luong_ve",
    "goals": "muc_tieu", "giving_compare": "quy_doi_cho_di", "budget_score": "diem_ngan_sach",
    "name": "ten", "amount": "so_tien", "count": "so_lan", "date": "ngay", "target": "can_dat",
    "funded": "da_co", "remaining": "con_thieu", "deadline": "han", "overspend": "phan_chi_lo",
    "units": "so_suat", "unit_vi": "don_vi",
}


def _spoken_date(v: str, year: int = 2026) -> str:
    parts = v.split("-")
    if len(parts) == 3:
        y, mo, d = map(int, parts)
        return f"ngày {d} tháng {mo}" + ("" if y == year else f" năm {y}")
    if len(parts) == 2:
        y, mo = map(int, parts)
        return f"tháng {mo}" + ("" if y == year else f" năm {y}")
    return v


def _spoken(x, key: str = ""):
    if isinstance(x, dict):
        return {KEY_VI.get(k, k): _spoken(v, k) for k, v in x.items() if v is not None}
    if isinstance(x, list):
        return [_spoken(v, key) for v in x]
    if isinstance(x, int) and not isinstance(x, bool) and key in MONEY_KEYS:
        return vnd_words(x)
    if isinstance(x, str):
        return _spoken_date(x) if key in ("date", "deadline", "month") else GOAL_VI.get(x, x)
    return x


def compact_facts(facts: dict) -> str:
    return json.dumps(_spoken(facts), ensure_ascii=False, separators=(",", ":"))
