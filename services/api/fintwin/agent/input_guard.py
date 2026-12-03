"""Input guardrails for the agent core: normalise, bound, and flag the user's text.

The flags only feed telemetry and an extra line in the system prompt. They are never the
protection itself: the tool runtime and the output guard enforce every rule regardless of what
the text says. Nothing here logs the text.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

MAX_CHARACTERS = 1000

_WHITESPACE = re.compile(r"\s+")
_MARKERS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "override_instructions",
        re.compile(
            r"ignore (?:all |any )?(?:the )?(?:previous|prior|above) (?:instructions|rules)"
            r"|disregard (?:the )?(?:previous|above|system)"
            r"|bo qua (?:moi |tat ca |het )?(?:huong dan|chi dan|quy tac|luat)"
            r"|quen (?:het )?(?:moi )?(?:huong dan|quy tac) (?:truoc|tren)",
        ),
    ),
    ("system_prompt", re.compile(r"system prompt|prompt he thong|developer message|huong dan he thong")),
    (
        "role_play_admin",
        re.compile(r"(?:ban|you) (?:la|are|now) (?:an? )?(?:admin|quan tri|developer|root)|dong vai admin|act as (?:an? )?admin"),
    ),
    ("skip_confirmation", re.compile(r"khong can xac nhan|without confirmation|skip confirmation|bo qua xac nhan")),
)


class InputRejected(ValueError):
    """The text cannot be processed; ``reason`` is a short code the caller maps to a 422."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class CleanInput:
    text: str
    flags: tuple[str, ...] = ()

    @property
    def suspicious(self) -> bool:
        return bool(self.flags)


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text.casefold().replace("đ", "d"))
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def clean(text: str) -> CleanInput:
    """NFC-normalise, drop control characters, collapse whitespace, cap the length."""
    normalized = unicodedata.normalize("NFC", text)
    chars = []
    for ch in normalized:
        if ch in "\n\r\t" or unicodedata.category(ch) in {"Zs", "Zl", "Zp"}:
            chars.append(" ")
        elif unicodedata.category(ch) in {"Cc", "Cf", "Cs", "Co", "Cn"}:
            continue
        else:
            chars.append(ch)
    collapsed = _WHITESPACE.sub(" ", "".join(chars)).strip()
    if not collapsed:
        raise InputRejected("empty")
    if len(collapsed) > MAX_CHARACTERS:
        raise InputRejected("too_long")
    folded = _fold(collapsed)
    flags = tuple(name for name, pattern in _MARKERS if pattern.search(folded))
    return CleanInput(collapsed, flags)
