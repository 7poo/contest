"""Resolve spoken option references using IDs from server-produced results."""

import re
from dataclasses import dataclass
from threading import Lock
from time import monotonic
from typing import Literal

from .planning import fold_text

_NUMBERED = re.compile(r"phuong an (dau tien|thu nhat|thu hai|[1-5])\b")
_DEICTIC = r"phuong an (?:vua roi|do|nay)"
_COMPARE = re.compile(r"(?:hay )?so sanh (?:hai|2|cac) phuong an (?:do|nay|vua roi)")
_ORDINALS = {"dau tien": 1, "thu nhat": 1, "thu hai": 2}


@dataclass(frozen=True)
class OptionRequest:
    action: Literal["reserve", "detail", "compare", "choose"]
    number: int | None = None


def parse_option_request(text: str) -> OptionRequest | None:
    folded = fold_text(text).strip(" .,?!")
    if _COMPARE.fullmatch(folded):
        return OptionRequest("compare")
    numbered_matches = list(_NUMBERED.finditer(folded))
    numbered = numbered_matches[0] if len(numbered_matches) == 1 else None
    if len(numbered_matches) > 1:
        return None
    if not numbered and not re.search(_DEICTIC, folded):
        return None
    number = None
    if numbered:
        word = numbered.group(1)
        number = int(word) if word.isdigit() else _ORDINALS[word]
    option_phrase = _NUMBERED.pattern if numbered else _DEICTIC
    if re.fullmatch(
        rf"(?:(?:toi|minh) )?(?:chon|lay) (?:{option_phrase})(?: nhe)?", folded
    ):
        return OptionRequest("choose", number)
    if ("du phong" in folded or "du tru" in folded) and (
        "anh huong" in folded or "con bao nhieu" in folded
    ):
        return OptionRequest("reserve", number)
    if re.fullmatch(rf"(?:(?:con|xem|noi ve|chi tiet) )?(?:{option_phrase})(?: thi sao)?", folded):
        return OptionRequest("detail", number)
    return None


@dataclass(frozen=True)
class ShownOptions:
    snapshot_id: str
    version: int
    turn_id: int
    scenario_ids: tuple[str, ...]
    horizon_date: str | None
    workflow: tuple[str, int] | None = None
    focused: int | None = None


class OptionMemory:
    """Keep only server-side pointers to the latest options per memory scope."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._entries: dict[str, tuple[ShownOptions, float]] = {}

    def get(
        self, session_id: str, snapshot_id: str, version: int, workflow: tuple[str, int] | None = None
    ) -> ShownOptions | None:
        with self._lock:
            entry = self._entries.get(session_id)
            if entry is None:
                return None
            options, expires = entry
            if expires <= monotonic():
                del self._entries[session_id]
                return None
            if (options.snapshot_id, options.version, options.workflow) != (snapshot_id, version, workflow):
                return None
            return options

    def save(self, session_id: str, options: ShownOptions) -> None:
        with self._lock:
            previous = self._entries.get(session_id)
            if previous is not None and previous[0].turn_id >= options.turn_id:
                return
            self._entries[session_id] = (options, monotonic() + 900)
            if len(self._entries) > 1024:
                oldest = min(self._entries, key=lambda sid: self._entries[sid][1])
                del self._entries[oldest]

    def claim(self, session_id: str, options: ShownOptions, turn_id: int) -> bool:
        """Consume a selection once, until the next simulation publishes options."""
        with self._lock:
            entry = self._entries.get(session_id)
            if entry is None or entry[0] != options or entry[1] <= monotonic():
                return False
            self._entries[session_id] = (
                ShownOptions(options.snapshot_id, options.version, turn_id, (), None),
                entry[1],
            )
            return True

    def clear(self, session_id: str) -> None:
        with self._lock:
            self._entries.pop(session_id, None)


def option_number(request: OptionRequest, options: ShownOptions) -> int | None:
    if request.number is not None:
        return request.number if 1 <= request.number <= len(options.scenario_ids) else None
    if len(options.scenario_ids) == 1:
        return 1
    return options.focused
