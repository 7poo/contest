"""The advisor's answer for "how do I fund this goal with my cashflow".

Reads like a short financial review: a verdict first, then where the person stands, what the
goal needs, what can move, and in which order to act. Every figure comes from
``advice.goal_funding_brief`` or the profile context assessment; this module only chooses
sentences. It never computes money.
"""

from __future__ import annotations

from typing import Any

from .insights import CATEGORY_LABELS, period_label
from .profile_answers import BASIS_NOTE, RISK_LABELS, SEVERITY_LABELS
from .vi_format import format_vnd


def _vnd(value: int) -> str:
    return format_vnd(int(value), channel="text")


def _duration(months: int) -> str:
    if months < 24:
        return f"{months} tháng"
    years, rest = divmod(months, 12)
    return f"{months} tháng (khoảng {years} năm{f' {rest} tháng' if rest else ''})"


def _verdict(brief: dict[str, Any], assessment: dict[str, Any]) -> str:
    goal = _vnd(brief["goal_vnd"])
    gap = assessment["reserve_gap_vnd"]
    if brief["need_more_vnd"] == 0:
        if gap == 0:
            return f"Kết luận: bạn đủ tiền mua {goal} ngay mà vẫn giữ nguyên quỹ dự phòng."
        return (
            f"Kết luận: bạn đủ tiền mua {goal} ngay, nhưng quỹ dự phòng còn thiếu {_vnd(gap)} so với mức tham khảo, "
            "nên sau khi mua dòng tiền sẽ mỏng."
        )
    if brief["months_at_capacity"] is None:
        return (
            f"Kết luận: với dòng tiền hiện tại bạn chưa để dành được đồng nào cho {goal}; "
            "trước hết phải giảm chi hoặc tăng thu."
        )
    verdict = (
        f"Kết luận: với dòng tiền hiện tại, gom đủ {goal} cần khoảng {_duration(brief['months_at_capacity'])}"
    )
    if brief["months_with_trim"] is not None and brief["trim_per_month_vnd"] > 0:
        verdict += f", rút còn khoảng {_duration(brief['months_with_trim'])} nếu giảm một nửa khoản có thể chỉnh"
    verdict += "."
    if gap > 0:
        verdict += " Quỹ dự phòng đang thiếu nên mình đề nghị bù trước khi chi khoản lớn."
    return verdict


def goal_advice_text(
    brief: dict[str, Any],
    context: dict[str, Any],
    *,
    latest_month: tuple[Any, Any] | None,
    category_spend: dict[str, int] | None,
    forecast_month: str | None,
) -> str:
    """Compose the review, one short paragraph per line. ``context`` is ``build_profile_context`` output."""
    assessment = context["assessment"]
    lines = [_verdict(brief, assessment)]

    # Where the person stands.
    surplus = brief["surplus_basis_vnd"]
    months = assessment.get("actual_basis_months") or []
    basis = f"{len(months)} tháng gần nhất" if months else "theo các khoản định kỳ"
    standing = (
        f"Bức tranh hiện tại: thu trung bình {basis} khoảng {_vnd(assessment['monthly_income_basis_vnd'])}/tháng, "
        f"chi khoảng {_vnd(assessment['monthly_expense_basis_vnd'])}/tháng, "
        + (
            f"dư khoảng {_vnd(surplus)}/tháng"
            if surplus > 0
            else "không dư" if surplus == 0 else f"âm khoảng {_vnd(-surplus)}/tháng"
        )
    )
    if brief["forecast_net_vnd"] is not None and forecast_month:
        standing += (
            f"; dự báo tháng {forecast_month[5:]}/{forecast_month[:4]} dư {_vnd(brief['forecast_net_vnd'])}, "
            f"mình lấy mức thấp hơn ({_vnd(max(brief['monthly_capacity_vnd'], 0))}) làm khả năng để dành"
        )
    standing += "."
    if assessment["reserve_months_covered"] is not None:
        standing += f" Quỹ dự phòng đủ {assessment['reserve_months_covered']:g} tháng chi tiêu".replace(".", ",")
        standing += (
            f" (mức tham khảo {assessment['reserve_target_months']} tháng, thiếu {_vnd(assessment['reserve_gap_vnd'])})."
            if assessment["reserve_gap_vnd"] > 0
            else ", đã đạt mức tham khảo."
        )
    flagged = [
        f"{RISK_LABELS.get(item['code'], item['code'])} (mức {SEVERITY_LABELS[item['severity']]})"
        for item in assessment["risks"]
        if item["code"] != "reserve_below_target"
    ]
    if flagged:
        standing += " Cần để ý thêm: " + "; ".join(flagged) + "."
    lines.append(standing)

    # What the goal needs.
    if brief["need_more_vnd"] > 0:
        need = (
            f"Mục tiêu: tiền ngoài quỹ dự phòng hiện có {_vnd(brief['free_cash_vnd'])}, cần để dành thêm "
            f"{_vnd(brief['need_more_vnd'])}. "
        )
        if brief["target_feasible"]:
            need += (
                f"Muốn xong trong {brief['target_months']} tháng cần {_vnd(brief['required_per_month_vnd'])}/tháng, "
                "nằm trong khả năng hiện có."
            )
        else:
            need += (
                f"Muốn xong trong {brief['target_months']} tháng cần {_vnd(brief['required_per_month_vnd'])}/tháng, "
                f"tức thiếu {_vnd(brief['gap_per_month_vnd'])}/tháng so với khả năng hiện tại."
            )
        lines.append(need)

    # What can move.
    discretionary = brief["discretionary"]
    if brief["need_more_vnd"] > 0 and discretionary and latest_month is not None:
        listed = ", ".join(
            f"{CATEGORY_LABELS.get(code, code)} {_vnd(amount)}" for code, amount in discretionary.items()
        )
        move = (
            f"Khoản có thể chỉnh ({period_label(*latest_month)}): {listed}. Giảm một nửa để dành thêm "
            f"{_vnd(brief['trim_per_month_vnd'])}/tháng"
        )
        if brief["target_feasible"]:
            move += "."
        elif brief["trim_closes_gap"]:
            move += f", đủ lấp phần thiếu để xong trong {brief['target_months']} tháng."
        else:
            move += (
                f", chưa đủ để xong trong {brief['target_months']} tháng; cần thêm nguồn thu hoặc kéo dài thời hạn."
            )
        lines.append(move)
    elif brief["need_more_vnd"] > 0 and category_spend is not None and latest_month is not None:
        lines.append("Trong tháng gần nhất không có khoản giải trí hay mua sắm đáng kể để cắt giảm.")

    # Order of action.
    steps: list[str] = []
    if assessment["reserve_gap_vnd"] > 0:
        step = f"bù quỹ dự phòng trước (thiếu {_vnd(assessment['reserve_gap_vnd'])})"
        if brief["months_reserve_and_goal"] is not None and brief["need_more_vnd"] > 0:
            step += (
                f"; vừa đủ quỹ vừa đạt mục tiêu cần thêm {_vnd(brief['reserve_and_goal_vnd'])}, "
                f"khoảng {_duration(brief['months_reserve_and_goal'])} theo dòng tiền hiện tại"
            )
        steps.append(step)
    steps.append("trích khoản để dành ngay khi nhận thu nhập, đừng để dành phần còn lại cuối tháng")
    if brief["need_more_vnd"] > 0:
        steps.append("nếu phải mua sớm hơn lộ trình, hỏi mình \"so sánh trả góp 6 tháng\" để xem số dư thấp nhất của từng cách")
    lines.append("Thứ tự đề xuất: " + "; ".join(f"({i}) {step}" for i, step in enumerate(steps, start=1)) + ".")
    lines.append(
        "Mục tiêu này chưa lưu vào hồ sơ; muốn lưu hoặc lập kế hoạch chi tiết, thêm mục tiêu trong mục Hồ sơ rồi xác nhận. "
        + BASIS_NOTE
    )
    return "\n".join(lines)
