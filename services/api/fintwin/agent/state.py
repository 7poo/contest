"""Minimal per-session task state for the conversation (docs/release-plan-ai.md A04.1).

Kept in process memory, keyed by the app session id the server derived from the bearer token.
It holds slots the user already said (amount, payment type, term, fees, first due date), what
the assistant is waiting for, and the ids of server-verified scenarios/drafts so "phương án vừa
rồi" refers to a real stored result. It never stores the transcript, and every scenario
reference is dropped when the profile snapshot changes.

Single-process only, like the rate limiters in app.py; a multi-instance deploy needs a shared
store (documented limitation).
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from datetime import date

TTL_SECONDS = 30 * 60
MAX_SESSIONS = 2000
MAX_SCENARIOS = 5


@dataclass
class PurchaseSlots:
    amount_vnd: int | None = None
    payment_type: str | None = None
    term_months: int | None = None
    total_fees_vnd: int | None = None
    first_due_date: date | None = None
    defer_date: date | None = None


@dataclass
class ScenarioRef:
    scenario_id: str
    snapshot_id: str
    assumptions: dict
    result: dict


@dataclass
class TaskState:
    turn: int = 0
    snapshot_id: str | None = None
    purchase: PurchaseSlots | None = None
    awaiting: list[str] = field(default_factory=list)
    amount_options: list[int] = field(default_factory=list)
    scenarios: list[ScenarioRef] = field(default_factory=list)
    last_draft_id: str | None = None
    last_speech: str = ""
    touched: float = field(default_factory=time.monotonic)

    @property
    def last_scenario(self) -> ScenarioRef | None:
        return self.scenarios[-1] if self.scenarios else None

    def remember(self, ref: ScenarioRef) -> None:
        self.scenarios = [s for s in self.scenarios if s.assumptions != ref.assumptions][-(MAX_SCENARIOS - 1):]
        self.scenarios.append(ref)

    def on_snapshot(self, snapshot_id: str) -> bool:
        """Drop references computed on another snapshot; True if anything was dropped."""
        changed = self.snapshot_id is not None and self.snapshot_id != snapshot_id
        if changed:
            self.scenarios, self.last_draft_id = [], None
        self.snapshot_id = snapshot_id
        return changed and True


class StateStore:
    def __init__(self) -> None:
        self._states: dict[str, TaskState] = {}
        self._lock = threading.Lock()

    def lock(self) -> threading.Lock:
        return self._lock

    def get(self, session_id: str) -> TaskState:
        now = time.monotonic()
        state = self._states.get(session_id)
        if state is None or now - state.touched > TTL_SECONDS:
            if len(self._states) >= MAX_SESSIONS:
                oldest = min(self._states, key=lambda k: self._states[k].touched)
                del self._states[oldest]
            state = TaskState(turn=state.turn if state else 0)
            self._states[session_id] = state
        state.touched = now
        return state
