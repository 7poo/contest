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
_DRAFT_REQUEST = re.compile(r"\b(?:tao|lap|luu)\s+(?:(?:ban\s+)?nhap|ke hoach)\b")
_DRAFT_OPTION = re.compile(
    r"\b(?:tao|lap|luu)\s+(?:(?:ban\s+)?nhap|ke hoach)\s+(?:cho\s+)?(?:phuong an|option)\s*(?P<option>[12])\b"
)
_NAMED_PRIORITY_OPTION = re.compile(r"\b(?:phuong an\s+)?uu tien\b")
_CURRENT_PRIORITY_OPTION = re.compile(
    r"\b(?:phuong an\s+)?(?:giu nguyen(?: uu tien)?|uu tien hien tai|hien tai)\b"
)
_START_MARKERS = (
    "lap ke hoach tai chinh",
    "lap ke hoach muc tieu",
    "hoach dinh tai chinh",
    "len ke hoach tai chinh",
    "ke hoach cac muc tieu tai chinh",
)

# Stable aliases used by the Vietnamese demo persona. Resolution still requires
# a matching goal in the authenticated profile; aliases cannot create goals.
_DEMO_GOAL_ALIASES = {
    "emergency fund": ("quy khan cap", "quy du phong"),
    "annual travel": ("chuyen du lich", "du lich", "du lich hang nam"),
}


@dataclass(frozen=True)
class PlanningCommand:
    goal_id: str | None
    horizon_date: date | None
    draft_option: int | None
    invalid_date: bool = False
    ambiguous_goal: bool = False
    used_goal_alias: bool = False


def fold_text(value: str) -> str:
    folded = unicodedata.normalize("NFKD", value.casefold())
    return "".join(char for char in folded if not unicodedata.combining(char)).replace("đ", "d")


def is_planning_start(text: str) -> bool:
    folded = fold_text(text)
    # A purchase with a stated payment method belongs to purchase simulation,
    # even if the user calls it a financial plan.
    if re.search(r"\b(?:mua|xe may|xe hoi|dien thoai|laptop)\b", folded) and re.search(
        r"\b(?:tra gop|tra thang|tra dut)\b", folded
    ):
        return False
    if any(marker in folded for marker in _START_MARKERS):
        return True
    return "lap ke hoach" in folded and any(
        alias in folded for aliases in _DEMO_GOAL_ALIASES.values() for alias in aliases
    )


def parse_planning_command(
    text: str, *, available_goals: tuple[ProfileGoalReadResult, ...]
) -> PlanningCommand:
    folded = fold_text(text)
    matched_goals: list[tuple[ProfileGoalReadResult, bool]] = []
    for goal in available_goals:
        normalized_name = fold_text(goal.name)
        aliases = _DEMO_GOAL_ALIASES.get(normalized_name, ())
        if normalized_name in folded:
            matched_goals.append((goal, False))
        elif any(alias in folded for alias in aliases):
            matched_goals.append((goal, True))
    matches = [goal for goal, _ in matched_goals]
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
    if draft_match:
        draft_option = int(draft_match.group("option"))
    elif _DRAFT_REQUEST.search(folded) and _NAMED_PRIORITY_OPTION.search(folded) and goal_id:
        # Option 2 is the comparison's selected-goal-first scenario.
        draft_option = 2
    elif _DRAFT_REQUEST.search(folded) and _CURRENT_PRIORITY_OPTION.search(folded):
        # Option 1 preserves the profile's current priorities.
        draft_option = 1
    else:
        draft_option = None
    return PlanningCommand(
        goal_id=goal_id,
        horizon_date=horizon_date,
        draft_option=draft_option,
        invalid_date=invalid_date,
        ambiguous_goal=ambiguous_goal,
        used_goal_alias=any(is_alias for _, is_alias in matched_goals),
    )
