"""Shared pieces for replies the model phrases and the server vouches for.

A reply is built from a ``FactSet`` of server-computed values. The model sees fact *labels* and
qualitative flags only, never an amount, and writes a draft with ``{{fN}}`` placeholders.
``composer.compose`` then accepts the draft only if the output guard passes; otherwise the fixed
fallback text is returned unchanged. Nothing here logs the user's text, a draft or a fact value.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import date
from typing import Any

from .composer import ComposeResult, compose
from .facts import FactSet

Ask = Callable[[str, str], dict[str, Any] | None]

# The shared guard catches spelled-out money; a spelled-out count ("trong ba tháng") would slip
# through, and such counts are server facts, so a draft that spells one is not used.
_SPELLED_COUNT = re.compile(
    r"(?<![\wÀ-ỹ])(?:một|mốt|hai|ba|bốn|tư|năm|lăm|sáu|bảy|tám|chín|mười|mươi|linh|lẻ|trăm)"
    r"(?:\s+(?:một|mốt|hai|ba|bốn|tư|năm|lăm|sáu|bảy|tám|chín|mười|mươi|linh|lẻ|trăm))*"
    r"\s+(?:tháng|ngày|tuần|lần|năm)(?![\wÀ-ỹ])",
    re.IGNORECASE,
)


def fact_labels(facts: FactSet) -> list[dict[str, str]]:
    """What the model may see of the facts: id and label, never the value."""
    return [{"id": fact.id, "label": fact.label} for fact in facts]


def model_draft(ask: Ask | None, system: str, payload: dict[str, Any]) -> str | None:
    """One model call returning ``{"reply": "..."}``; ``None`` when unusable."""
    if ask is None:
        return None
    answer = ask(system, json.dumps(payload, ensure_ascii=False))
    reply = answer.get("reply") if isinstance(answer, dict) else None
    if not isinstance(reply, str) or _SPELLED_COUNT.search(reply):
        return None
    return " ".join(reply.split())


def compose_reply(
    draft: str | None, *, fallback: str, facts: FactSet, user_text: str, as_of: date
) -> ComposeResult:
    """Guarded draft, or the fixed fallback. No write is ever claimed by these replies."""
    return compose(
        draft,
        fallback=fallback,
        facts=facts,
        user_text=user_text,
        channel="text",
        as_of=as_of,
        allowed_write_claims=frozenset(),
    )
