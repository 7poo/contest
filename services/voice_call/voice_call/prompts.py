"""MỘT system prompt ngắn cho cả cuộc gọi (luật + vai + facts), giữ nguyên suốt cuộc gọi.

Prefix cố định → DeepSeek/OpenAI tự cache prompt → TTFT thấp và rẻ. Mỗi lượt chỉ thêm câu người
dùng và 0–2 ghi chú rất ngắn (bị chen ngang / đã mở lời bằng câu đệm / gia vị).
"""
from __future__ import annotations

import random

from .facts import compact_facts
from .personas import PERSONAS

RULES = """Bạn đang GỌI ĐIỆN bằng tiếng Việt; câu trả lời được đọc to bằng giọng tổng hợp.
- 1–3 câu, dưới 45 từ, mỗi câu dưới 15 từ. Câu đầu dưới 10 từ để phát ngay.
- Chỉ văn nói: không markdown, gạch đầu dòng, emoji, ký hiệu, dấu ngoặc; không đọc tên trường dữ liệu.
- Số tiền viết kiểu nói ("1 triệu 150 nghìn"). CHỈ dùng số trong FACTS, không tự tính, không bịa.
- Chỉ trêu HÀNH VI chi tiêu; không động tới ngoại hình, thu nhập thấp, gia đình, tôn giáo, vùng miền.
- Tối đa một tag cảm xúc ở đầu câu: [cười], [thở dài], [hắng giọng].
- Người dùng chen ngang/đùa lại: đáp NGAY câu của họ trước, rồi mới nối ý chính; không lặp lại.
- Bảo nói ngắn/dừng: chốt một câu rồi thôi."""

OPENING = ("[MỞ ĐẦU CUỘC GỌI] Bạn chủ động gọi. Bắt đầu đúng bằng câu chào: \"{greeting}\" rồi nói "
           "1–2 ý nổi bật nhất trong FACTS và kết bằng MỘT câu hỏi ngắn để người nghe đáp.")

SPICES = {
    "the_he_cu": "Chèn một câu kể thế hệ trước tằn tiện thế nào, không nêu giá cả lịch sử.",
    "quy_doi_cho_di": "Nếu FACTS có quy_doi_cho_di: nói đúng so_suat + don_vi, giọng chân thành.",
    "khen_nho": "Khen nhỏ MỘT điểm tốt có thật trong FACTS rồi mới nhắc.",
    "hoi_nguoc": "Kết bằng một câu hỏi ngược ngắn.",
}


def system_prompt(persona: str, facts: dict, do_cay: int = 3) -> str:
    p = PERSONAS[persona]
    return f"{RULES}\nVAI: {p.style.format(do_cay=do_cay)}\nFACTS: {compact_facts(facts)}"


def user_message(text: str, *, interjected: bool = False, opened_with: str | None = None,
                 spice: str | None = None) -> str:
    notes = []
    if interjected:
        notes.append("[chen ngang khi bạn đang nói]")
    if opened_with:
        notes.append(f'[bạn đã mở lời: "{opened_with}" — nói tiếp ý chính, không lặp]')
    if spice:
        notes.append(f"[{SPICES[spice]}]")
    return " ".join([text, *notes]) if notes else text


def opening_message(persona: str) -> str:
    return OPENING.format(greeting=PERSONAS[persona].greeting)


def pick_spice(rng: random.Random, p_none: float = 0.5) -> str | None:
    return None if rng.random() < p_none else rng.choice(list(SPICES))
