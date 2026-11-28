"""UI event envelope validation and stale-turn filtering."""

from dataclasses import dataclass
from typing import Any

UI_TYPES = frozenset({"ui.cashflow", "ui.comparison", "ui.draft", "plan.committed", "tool.failed"})


@dataclass(frozen=True)
class UiEvent:
    schema_version: int
    session_id: str
    turn_id: int
    tool_call_id: str
    snapshot_id: str
    type: str
    payload: dict[str, Any]


def accept_event(event: UiEvent, *, session_id: str, active_turn: int, snapshot_id: str) -> bool:
    """Called by any UI adapter before changing the workspace."""
    return (
        event.schema_version == 1
        and event.type in UI_TYPES
        and event.session_id == session_id
        and event.turn_id == active_turn
        and event.snapshot_id == snapshot_id
        and isinstance(event.payload, dict)
    )
