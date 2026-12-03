"""Spoken answers about the profile context (debt, assets, insurance, risk, household).

Input is the dict built by ``profile_context.build_profile_context``. Every figure and
every risk code comes from it; this module only chooses which part to describe and spells
it in Vietnamese. It never computes a financial result. The stored context is declared
synthetic demo data, and each answer says so.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from .text_router import ProfileFocus
from .vi_format import format_date, format_vnd

BASIS_NOTE = "Đây là dữ liệu hồ sơ khai báo mô phỏng, không phải số liệu ngân hàng thật."

RISK_LABELS = {
    "high_debt_service": "tiền trả nợ chiếm tỷ trọng lớn trong thu nhập",
    "high_interest_debt": "có khoản nợ lãi suất cao",
    "reserve_below_target": "quỹ dự phòng thấp hơn mức tham khảo",
    "no_health_insurance": "chưa có bảo hiểm y tế",
    "dependents_without_life_insurance": "có người phụ thuộc nhưng chưa có bảo hiểm nhân thọ",
    "irregular_income": "thu nhập không đều",
}
SEVERITY_LABELS = {"high": "cao", "medium": "trung bình", "low": "thấp"}
DEBT_KIND_LABELS = {
    "mortgage": "vay mua nhà",
    "personal_loan": "vay tiêu dùng",
    "credit_card": "thẻ tín dụng",
    "installment": "trả góp",
    "student_loan": "vay học phí",
}
ASSET_KIND_LABELS = {
    "savings_deposit": "tiết kiệm",
    "gold": "vàng",
    "securities": "chứng khoán/quỹ",
    "real_estate": "bất động sản",
    "other": "tài sản khác",
}
LIQUIDITY_LABELS = {"immediate": "rút ngay", "days": "rút trong vài ngày", "locked": "đang khóa"}
INSURANCE_KIND_LABELS = {
    "health": "y tế",
    "life": "nhân thọ",
    "accident": "tai nạn",
    "vehicle": "xe",
    "home": "nhà",
}
LIVING_LABELS = {"alone": "sống một mình", "with_partner": "sống cùng vợ/chồng", "with_family": "sống cùng gia đình"}
INCOME_STABILITY_LABELS = {"stable": "ổn định", "variable": "dao động", "irregular": "không đều"}
INCOME_TYPE_LABELS = {"salary": "lương", "freelance": "làm tự do", "mixed": "nhiều nguồn", "allowance": "trợ cấp"}
LIFE_EVENT_LABELS = {
    "home_purchase": "mua nhà",
    "marriage": "kết hôn",
    "child": "sinh con",
    "education": "học tập",
    "job_change": "đổi việc",
    "other": "việc khác",
}
GAP_LABELS = {
    "no_ledger_history": "phiên này chưa có lịch sử giao dịch nên mình dùng các khoản định kỳ trong hồ sơ",
    "declared_vs_actual_expense_differ": (
        "chi định kỳ khai báo trong hồ sơ lệch với chi thực tế trong giao dịch, mình dùng số thực tế"
    ),
    "no_recurring_items": "hồ sơ chưa có khoản thu chi định kỳ nào",
}


def _named(kind_label: str, label: str) -> str:
    """The item's own label, led by its kind only when the label does not already say it."""
    if not kind_label or kind_label.casefold() in label.casefold():
        return label
    return f"{kind_label} {label}"


def _vnd(value: int) -> str:
    return format_vnd(int(value), channel="text")


def profile_funds_text(profile: dict[str, Any]) -> str:
    """List recorded allocations without treating the reserve floor as another account."""
    parts = [
        (
            f"Hồ sơ đang đặt sàn quỹ dự phòng là {_vnd(profile['reserve_vnd'])}. "
            "Đây là mức cần giữ trong số dư, không phải một tài khoản tiền riêng."
        )
    ]
    goals = profile.get("goals") or []
    if goals:
        parts.append("Các mục tiêu đang ghi: " + "; ".join(
            f"{goal['name']} — đã dành {_vnd(goal['funded_vnd'])}, mục tiêu {_vnd(goal['target_vnd'])}"
            for goal in goals
        ) + ".")
    else:
        parts.append("Hồ sơ chưa ghi mục tiêu tích lũy nào.")
    parts.append("Thông tin này chưa cho biết bạn có tài khoản quỹ đầu tư riêng hay không.")
    return " ".join(parts) + " " + BASIS_NOTE


def _percent_bp(bp: int) -> str:
    whole, part = divmod(int(bp), 100)
    return f"{whole}%" if part == 0 else f"{whole},{part:02d}%"


def _months(value: float | None) -> str:
    return "chưa xác định" if value is None else f"{value:g} tháng".replace(".", ",")


def _verdict_sentence(assessment: dict[str, Any]) -> str:
    """One-line reading of the highest rule severity; the rules themselves are server-side."""
    risks = assessment["risks"]
    significant = [item for item in risks if item["severity"] in ("high", "medium")]
    if not risks:
        return "Kết luận: theo các quy tắc tham khảo, hồ sơ của bạn khá an toàn."
    if not significant:
        return "Kết luận: hồ sơ khá vững, chỉ có điểm rủi ro nhẹ."
    income = assessment["monthly_income_basis_vnd"]
    expense = assessment["monthly_expense_basis_vnd"]
    strengths = []
    if assessment["total_debt_vnd"] == 0:
        strengths.append("không có nợ")
    if income > expense:
        strengths.append("thu nhập đang lớn hơn chi tiêu")
    # A named strain on cash flow (spending above income, heavy or costly debt) is urgent; a thin
    # reserve or a missing cover is a priority, not an alarm, when the rest of the picture is sound.
    urgent = income < expense or any(
        item["code"] in ("high_debt_service", "high_interest_debt") and item["severity"] == "high"
        for item in significant
    )
    top = RISK_LABELS.get(significant[0]["code"], significant[0]["code"])
    others = f", ngoài ra còn {len(significant) - 1} điểm khác bên dưới" if len(significant) > 1 else ""
    if urgent or not strengths:
        return f"Kết luận: hồ sơ có điểm cần xử lý sớm: {top}{others}."
    return (
        f"Kết luận: nền tài chính khá ổn ({', '.join(strengths)}); điểm cần ưu tiên nhất là {top}{others}."
    )


def _risk_sentence(assessment: dict[str, Any]) -> str:
    risks = assessment["risks"]
    if not risks:
        return "Theo các quy tắc tham khảo, mình chưa thấy điểm rủi ro nổi bật nào."
    listed = "; ".join(
        f"{RISK_LABELS.get(item['code'], item['code'])} (mức {SEVERITY_LABELS[item['severity']]})"
        for item in risks
    )
    return f"Điểm đáng chú ý theo quy tắc tham khảo: {listed}."


def _gap_sentence(assessment: dict[str, Any]) -> str:
    gaps = [GAP_LABELS[gap] for gap in assessment["data_gaps"] if gap in GAP_LABELS]
    return f" Lưu ý: {'; '.join(gaps)}." if gaps else ""


def _cashflow_sentence(assessment: dict[str, Any]) -> str:
    months = assessment.get("actual_basis_months") or []
    basis = f"trung bình {len(months)} tháng gần nhất" if months else "theo các khoản định kỳ"
    return (
        f"Thu nhập {basis} khoảng {_vnd(assessment['monthly_income_basis_vnd'])}/tháng, "
        f"chi tiêu khoảng {_vnd(assessment['monthly_expense_basis_vnd'])}/tháng."
    )


def _reserve_sentence(context: dict[str, Any]) -> str:
    assessment = context["assessment"]
    covered = _months(assessment["reserve_months_covered"])
    text = (
        f"Quỹ dự phòng hiện đủ khoảng {covered} chi tiêu; mức tham khảo cho hoàn cảnh của bạn là "
        f"{assessment['reserve_target_months']} tháng ({_vnd(assessment['reserve_target_vnd'])})"
    )
    gap = assessment["reserve_gap_vnd"]
    return text + (f", còn thiếu {_vnd(gap)}." if gap > 0 else ", bạn đã đạt mức này.")


def _debt_sentence(context: dict[str, Any]) -> str:
    debts = context["debts"]
    assessment = context["assessment"]
    if not debts:
        return "Hồ sơ không ghi khoản nợ nào."
    parts = []
    for item in debts:
        extra = f", còn {item['remaining_months']} tháng" if item.get("remaining_months") else ""
        parts.append(
            f"{_named(DEBT_KIND_LABELS.get(item['kind'], item['kind']), item['label'])}: dư nợ "
            f"{_vnd(item['balance_vnd'])}, trả {_vnd(item['monthly_payment_vnd'])}/tháng, lãi "
            f"{_percent_bp(item['annual_rate_bp'])}/năm{extra}"
        )
    ratio = assessment["debt_service_ratio_bp"]
    tail = f" Tổng dư nợ {_vnd(assessment['total_debt_vnd'])}"
    if ratio is not None:
        tail += f", tiền trả nợ hằng tháng bằng {_percent_bp(ratio)} thu nhập"
    return "; ".join(parts) + "." + tail + "."


def _asset_sentence(context: dict[str, Any]) -> str:
    assessment = context["assessment"]
    assets = context["assets"]
    head = (
        f"Tài sản ròng khoảng {_vnd(assessment['net_worth_vnd'])} "
        f"(tài sản {_vnd(assessment['total_assets_vnd'])} gồm cả số dư tài khoản, trừ nợ "
        f"{_vnd(assessment['total_debt_vnd'])})."
    )
    if not assets:
        return head + " Ngoài số dư tài khoản, hồ sơ chưa ghi tài sản nào khác."
    listed = "; ".join(
        f"{_named(ASSET_KIND_LABELS.get(item['kind'], item['kind']), item['label'])} {_vnd(item['value_vnd'])}"
        f" ({LIQUIDITY_LABELS.get(item['liquidity'], item['liquidity'])})"
        for item in assets
    )
    return (
        f"{head} Ngoài số dư tài khoản có: {listed}. Phần rút được trong vài ngày, gồm cả số dư, "
        f"khoảng {_vnd(assessment['liquid_assets_vnd'])}."
    )


def _insurance_sentence(context: dict[str, Any]) -> str:
    insurance = context["insurance"]
    codes = {item["code"] for item in context["assessment"]["risks"]}
    if not insurance:
        text = "Hồ sơ chưa ghi bảo hiểm nào."
    else:
        listed = "; ".join(
            f"{_named('', item['label'])} "
            f"phí {_vnd(item['annual_premium_vnd'])}/năm"
            for item in insurance
        )
        text = f"Bảo hiểm đang ghi trong hồ sơ: {listed}."
    flags = [
        RISK_LABELS[code]
        for code in ("no_health_insurance", "dependents_without_life_insurance")
        if code in codes
    ]
    return text + (f" Cần chú ý: {'; '.join(flags)}." if flags else "")


def _household_sentence(context: dict[str, Any]) -> str:
    household = context["household"]
    dependents = household["dependent_children"] + household["dependent_parents"]
    text = (
        f"Hộ gia đình: {LIVING_LABELS.get(household['living_arrangement'], household['living_arrangement'])}, "
        f"{household['adults_with_income']} người có thu nhập, "
        f"{household['dependent_children']} con và {household['dependent_parents']} cha mẹ phụ thuộc. "
        f"Thu nhập {INCOME_TYPE_LABELS.get(household['income_type'], household['income_type'])}, "
        f"{INCOME_STABILITY_LABELS.get(household['income_stability'], household['income_stability'])}, "
        f"{household['income_sources']} nguồn."
    )
    if dependents > 0 or household["income_stability"] != "stable":
        text += " Vì vậy mức quỹ dự phòng tham khảo được nâng lên."
    return text


def _upcoming_sentence(context: dict[str, Any], as_of: date) -> str:
    parts = []
    obligations = sorted(
        context["annual_obligations"],
        key=lambda item: ((item["due_month"] - as_of.month) % 12, item["label"]),
    )
    if obligations:
        parts.append(
            "Khoản trả theo năm: "
            + "; ".join(
                f"{item['label']} {_vnd(item['amount_vnd'])} vào tháng {item['due_month']}"
                f"{' (thiết yếu)' if item['essential'] else ''}"
                for item in obligations
            )
        )
    events = [item for item in context["life_events"] if item["target_date"] >= as_of.isoformat()]
    if events:
        parts.append(
            "Việc dự kiến: "
            + "; ".join(
                f"{_named('' if item['kind'] == 'other' else LIFE_EVENT_LABELS.get(item['kind'], item['kind']), item['label'])} "
                f"vào {format_date(date.fromisoformat(item['target_date']), channel='text')}"
                + (f", ước tính {_vnd(item['estimated_cost_vnd'])}" if item.get("estimated_cost_vnd") else "")
                for item in events
            )
        )
    return ". ".join(parts) + "." if parts else "Hồ sơ chưa ghi khoản trả theo năm hay việc lớn sắp tới."


def overview_body(context: dict[str, Any]) -> str:
    """The fixed review used as the fallback of a model-phrased overview, verdict first."""
    assessment = context["assessment"]
    return "\n".join(
        (
            _verdict_sentence(assessment),
            (
                f"Tài sản ròng khoảng {_vnd(assessment['net_worth_vnd'])}, tổng dư nợ "
                f"{_vnd(assessment['total_debt_vnd'])}. {_cashflow_sentence(assessment)}"
            ),
            _reserve_sentence(context),
            _risk_sentence(assessment),
        )
    )


def overview_verdict(assessment: dict[str, Any]) -> str:
    """The calibrated verdict line without its "Kết luận:" lead."""
    return _verdict_sentence(assessment).removeprefix("Kết luận: ")


def overview_gap_sentence(assessment: dict[str, Any]) -> str:
    return _gap_sentence(assessment)


def profile_overview_text(context: dict[str, Any], focus: ProfileFocus | None) -> str:
    """Answer about one part of the profile context, or an overview when ``focus`` is general."""
    assessment = context["assessment"]
    as_of = date.fromisoformat(context["as_of"])
    if focus == "debt":
        body = _debt_sentence(context)
    elif focus == "assets":
        body = _asset_sentence(context)
    elif focus == "insurance":
        body = _insurance_sentence(context)
    elif focus == "reserve":
        body = _reserve_sentence(context)
    elif focus == "household":
        body = _household_sentence(context)
    elif focus == "upcoming":
        body = _upcoming_sentence(context, as_of)
    else:  # "risk" and the general overview share one review, verdict first
        return f"{overview_body(context)}{_gap_sentence(assessment)}\n{BASIS_NOTE}"
    return f"{body}{_gap_sentence(assessment)} {BASIS_NOTE}"
