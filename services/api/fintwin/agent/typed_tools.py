"""Tool router for the conversation (docs/release-plan-ai.md A03, BE B08.2).

The only way the assistant touches finance or plans: a closed allowlist of read/compute tools
plus ``create_plan_draft``. There is deliberately no confirm/commit tool — a plan is only
saved by the user's tap on the UI confirm button (AGENTS.md). Handlers are injected by the API
layer and run the same typed request models and route logic as the public endpoints, with the
session taken from the bearer token, never from the model or the text.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

ALLOWED_TOOLS = frozenset({
    "get_financial_summary",
    "simulate_purchase",
    "compare_options",
    "optimize_goals",
    "create_plan_draft",
    "list_plans",
})
MAX_CALLS_PER_TURN = 3


class ToolError(Exception):
    """A tool refused the request (HTTP-like status + short detail, no user data)."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


class ToolRouter:
    def __init__(self, handlers: Mapping[str, Callable[[dict[str, Any]], dict[str, Any]]]) -> None:
        unknown = set(handlers) - ALLOWED_TOOLS
        if unknown:
            raise ValueError(f"tools outside the allowlist: {sorted(unknown)}")
        self._handlers = dict(handlers)
        self.calls: list[str] = []

    def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name not in ALLOWED_TOOLS or name not in self._handlers:
            raise ToolError(400, "unknown tool")
        if len(self.calls) >= MAX_CALLS_PER_TURN:
            raise ToolError(429, "too many tool calls in one turn")
        self.calls.append(name)
        return self._handlers[name](args)
