"""Bounded, unconfirmed image context; never a ledger or a financial write."""

from .tools.base import ToolFact
from .vi_format import format_vnd


def image_facts(document: dict) -> tuple[ToolFact, ...]:
    facts = [ToolFact("nội dung OCR của ảnh (chưa xác nhận)", "text", document["text"])]
    amounts = []
    for index, item in enumerate(document["items"], 1):
        amount = item["amount_vnd"]
        if amount is not None:
            amounts.append(amount)
            facts.append(ToolFact(
                f"thành tiền dòng ảnh {index}: {item['name']} (OCR chưa xác nhận)", "money_vnd", amount,
            ))
    if amounts:
        facts.append(ToolFact("tổng các dòng đọc rõ từ ảnh (không phải tổng hóa đơn đã xác nhận)", "money_vnd", sum(amounts)))
    if document["total_vnd"] is not None:
        facts.append(ToolFact("tổng thanh toán ghi trên ảnh (OCR chưa xác nhận)", "money_vnd", document["total_vnd"]))
    for index, item in enumerate(document["items"], 1):
        if item["name"]:
            facts.append(ToolFact(f"tên món dòng ảnh {index}", "text", item["name"]))
    return tuple(facts)


def image_fallback(document: dict) -> str:
    text = "Mình đọc được từ ảnh (chưa xác nhận): " + document["text"]
    if document["total_vnd"] is not None:
        text += " Tổng thanh toán đọc trên ảnh: " + format_vnd(document["total_vnd"], channel="text") + "."
    return text + " Nội dung có thể đọc sai; bạn kiểm tra lại giúp mình. Chưa ghi vào hồ sơ hay chi tiêu."
