"""Small deterministic parser for the multi-turn demo planning workflow.

This module extracts only references to an existing goal, an explicit ISO
date, and a numbered current comparison option. It never computes money or
accepts session/workflow IDs as authority.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date

from .read_tools import ProfileGoalReadResult

_DATE_TOKEN = re.compile(r"(?<!\d)(20\d{2}-\d{2}-\d{2})(?!\d)")
_DRAFT_OPTION = re.compile(
    r"\b(?:tao|lap|luu)\s+(?:ban nhap|ke hoach)\s+(?:cho\s+)?(?:phuong an|option)\s*(?P<option>[12])\b"
)
_START_MARKERS = (
    "lap ke hoach tai chinh",
    "lap ke hoach muc tieu",
    "hoach dinh tai chinh",
    "len ke hoach tai chinh",
    "ke hoach cac muc tieu tai chinh",
)


@dataclass(frozen=True)
class PlanningCommand:
    goal_id: str | None
    horizon_date: date | None
    draft_option: int | None
    invalid_date: bool = False
    ambiguous_goal: bool = False


def fold_text(value: str) -> str:
    folded = unicodedata.normalize("NFKD", value.casefold())
    return "".join(char for char in folded if not unicodedata.combining(char)).replace("đ", "d")


def is_planning_start(text: str) -> bool:
    folded = fold_text(text)
    return any(marker in folded for marker in _START_MARKERS)


def parse_planning_command(
    text: str, *, available_goals: tuple[ProfileGoalReadResult, ...]
) -> PlanningCommand:
    folded = fold_text(text)
    matches = [goal for goal in available_goals if fold_text(goal.name) in folded]
    goal_id = matches[0].goal_id if len(matches) == 1 else None
    ambiguous_goal = len(matches) > 1

    date_matches = _DATE_TOKEN.findall(text)
    invalid_date = False
    horizon_date = None
    if len(date_matches) > 1:
        invalid_date = True
    elif date_matches:
        try:
            horizon_date = date.fromisoformat(date_matches[0])
        except ValueError:
            invalid_date = True

    draft_match = _DRAFT_OPTION.search(folded)
    draft_option = int(draft_match.group("option")) if draft_match else None
    return PlanningCommand(
        goal_id=goal_id,
        horizon_date=horizon_date,
        draft_option=draft_option,
        invalid_date=invalid_date,
        ambiguous_goal=ambiguous_goal,
    )
