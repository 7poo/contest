"""Assistant wording. Every money figure in a reply comes from a server tool result or from
a value the user said; nothing here computes a financial result.

Each reply has two renderings: ``text`` for the screen ("25.000.000 đ", "01/12/2026") and
``speech`` for text-to-speech ("25 triệu đồng", "ngày 1 tháng 12"), so the voice never
reads out digit groups.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

Money = Callable[[int], str]
Day = Callable[[date], str]


@dataclass(frozen=True)
class Reply:
    text: str
    speech: str


def vnd(amount: int) -> str:
    return f"{amount:,}".replace(",", ".") + " đ"


def say_vnd(amount: int) -> str:
    """25000000 -> "25 triệu đồng", 2250000 -> "2 triệu 250 nghìn đồng"."""
    if amount == 0:
        return "0 đồng"
    sign = "âm " if amount < 0 else ""
    n, parts = abs(amount), []
    for unit, name in ((10**9, "tỷ"), (10**6, "triệu"), (10**3, "nghìn")):
        if n >= unit:
            parts.append(f"{n // unit} {name}")
            n %= unit
    if n:
        parts.append(str(n))
    return sign + " ".join(parts) + " đồng"


def day(d: date) -> str:
    return d.strftime("%d/%m/%Y")


def say_day(d: date) -> str:
    return f"ngày {d.day} tháng {d.month}"


def render(build: Callable[[Money, Day], str]) -> Reply:
    return Reply(build(vnd, day), build(say_vnd, say_day))


def plain(sentence: str) -> Reply:
    return Reply(sentence, sentence)


def join(*replies: Reply) -> Reply:
    parts = [r for r in replies if r.text]
    return Reply(" ".join(r.text for r in parts), " ".join(r.speech for r in parts))


PAYMENT_LABEL = {"cash": "trả thẳng", "installment": "trả góp", "defer": "hoãn mua"}


def scenario_label(assumptions: dict, money: Money = vnd) -> str:
    kind = assumptions.get("payment_type", "cash")
    label = f"{PAYMENT_LABEL.get(kind, kind)} {money(assumptions['amount_vnd'])}"
    if kind == "installment":
        label += f" trong {assumptions['term_months']} tháng"
    return label


def summary(result: dict) -> Reply:
    horizon = date.fromisoformat(result["horizon_date"])

    def build(m: Money, d: Day) -> str:
        if result["shortfall_vnd"] > 0:
            return (f"Tính đến {d(horizon)}, có lúc số dư của bạn thấp hơn quỹ dự phòng {m(result['shortfall_vnd'])}, "
                    "nên hiện chưa có khoản nào chi thêm được an toàn.")
        return (f"Tính đến {d(horizon)}, bạn có thể chi an toàn tối đa {m(result['available_vnd'])} "
                f"mà vẫn giữ quỹ dự phòng {m(result['reserve_vnd'])}.")

    return render(build)


def _reserve_clause(result: dict) -> Callable[[Money, Day], str]:
    def build(m: Money, _d: Day) -> str:
        if result["reserve_shortfall_vnd"] > 0:
            return (f"Có lúc số dư chỉ còn {m(result['minimum_balance_vnd'])}, "
                    f"thấp hơn quỹ dự phòng {m(result['reserve_shortfall_vnd'])}.")
        return f"Quỹ dự phòng vẫn được giữ; số dư thấp nhất là {m(result['minimum_balance_vnd'])}."

    return build


def purchase(assumptions: dict, result: dict) -> Reply:
    kind = result["payment_type"]
    reserve = _reserve_clause(result)

    def build(m: Money, d: Day) -> str:
        if kind == "installment":
            schedule = result["schedule"]
            per = max(s["amount_vnd"] for s in schedule)  # engine reports each installment as a positive amount
            even = len({s["amount_vnd"] for s in schedule}) == 1
            head = (f"Trả góp {assumptions['term_months']} tháng, tổng phí {m(result['fees_vnd'])}: "
                    f"mỗi kỳ {'' if even else 'tối đa '}{m(per)}, kỳ đầu {d(date.fromisoformat(schedule[0]['date']))}, "
                    f"tổng phải trả {m(result['total_cost_vnd'])}.")
            return f"{head} {reserve(m, d)} Chưa tính lãi phạt hay phí phát sinh khác."
        if kind == "defer":
            when = date.fromisoformat(assumptions["purchase_date"])
            return f"Nếu hoãn đến {d(when)} rồi trả {m(result['amount_vnd'])}: {reserve(m, d)}"
        return f"Nếu trả thẳng {m(result['amount_vnd'])} ngay: {reserve(m, d)}"

    reply = render(build)
    if result["reserve_shortfall_vnd"] > 0 and kind == "cash":
        reply = join(reply, plain("Bạn muốn thử trả góp hoặc hoãn mua không?"))
    return reply


def reference(assumptions: dict, result: dict, first: bool = False) -> Reply:
    which = "Phương án đầu tiên" if first else "Phương án vừa rồi"

    def build(m: Money, d: Day) -> str:
        label = scenario_label(assumptions, m)
        if result["reserve_shortfall_vnd"] > 0:
            return (f"{which} ({label}) có ảnh hưởng: số dư có lúc thấp hơn quỹ dự phòng "
                    f"{m(result['reserve_shortfall_vnd'])}.")
        return (f"{which} ({label}) không chạm vào quỹ dự phòng; "
                f"số dư thấp nhất là {m(result['minimum_balance_vnd'])}.")

    return render(build)


def comparison(options: list[dict]) -> Reply:
    purchases = [o for o in options if "payment_type" in o["result"]]

    def build(m: Money, d: Day) -> str:
        lines = []
        for o in purchases:
            r = o["result"]
            impact = (f"thiếu quỹ dự phòng {m(r['reserve_shortfall_vnd'])}" if r["reserve_shortfall_vnd"] > 0
                      else "giữ được quỹ dự phòng")
            lines.append(f"{scenario_label(o['assumptions'], m)}: tổng {m(r['total_cost_vnd'])}, {impact}")
        best = min(purchases, key=lambda o: (o["result"]["reserve_shortfall_vnd"], o["result"]["total_cost_vnd"]))
        return (f"So sánh {len(purchases)} phương án — " + "; ".join(lines) + ". "
                f"Ít ảnh hưởng quỹ dự phòng nhất là {scenario_label(best['assumptions'], m)}.")

    return render(build)


def goals(result: dict) -> Reply:
    unmet = result.get("unmet_goals") or []

    def build(m: Money, d: Day) -> str:
        if not result.get("allocation") and not unmet:
            return "Hồ sơ chưa có mục tiêu nào. Bạn thêm mục tiêu ở mục Hồ sơ rồi hỏi lại nhé."
        if result.get("feasible") and not unmet:
            return ("Với dòng tiền hiện tại, các mục tiêu đều đạt được đúng hạn mà vẫn giữ quỹ dự phòng "
                    f"(số dư thấp nhất {m(result['minimum_balance_vnd'])}).")
        parts = [f"{g['name']} còn thiếu {m(g['shortfall_remaining_vnd'])}" for g in unmet]
        return "Chưa đạt được hết mục tiêu mà vẫn giữ quỹ dự phòng: " + "; ".join(parts) + "."

    return render(build)


def draft_created(assumptions: dict) -> Reply:
    return render(lambda m, d: (
        f"Mình đã tạo bản nháp kế hoạch: {scenario_label(assumptions, m)}. "
        "Bản nháp chưa được lưu — hãy kiểm tra rồi bấm Xác nhận trên màn hình nếu đồng ý."))


HELP = plain(
    "Mình có thể giúp xem bạn chi được bao nhiêu, thử một khoản mua trả thẳng, trả góp hay hoãn lại, "
    "so sánh các phương án và lập bản nháp kế hoạch. Ví dụ: \"Mua điện thoại 25 triệu được không?\"")
GREETING = plain("Chào bạn! Bạn muốn xem mình chi được bao nhiêu, hay tính thử một khoản mua?")
STOPPED = plain("Vâng, mình dừng. Bạn muốn đổi gì?")
