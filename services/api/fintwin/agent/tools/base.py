"""Contract between the agent core and the tool runtime (api-contract v0.16).

The agent core sends a tool name and the model's raw arguments; the registry validates them
against the tool's strict schema, runs the handler with a server-built context and returns
facts without ids. The core numbers the facts for the whole turn (f1, f2, ...).

Rules every tool keeps:

- Arguments never carry a session or user id; the context comes from the authenticated session.
- No handler writes to the database. Changes go through the typed draft flows (``handoff``).
- Money is integer VND. A tool computes every figure it returns; the model computes nothing.
- ``ToolRegistry.execute`` never raises into the core and never puts exception text in ``note``.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import date
from typing import Literal

from pydantic import BaseModel
from sqlalchemy.engine import Connection

from ..facts import Fact, FactKind, FactRole, FactSource, FactValue

ToolKind = Literal["read", "simulate", "compute", "control"]
ToolStatus = Literal["ok", "no_data", "invalid_arguments", "unknown_tool", "error"]


@dataclass(frozen=True)
class ToolFact:
    """One server-computed value; the core gives it an id for the turn.

    Every money/ratio fact a tool returns sets ``role`` (and ``metric``/``period``/``scope``/
    ``source`` when known). Signed values stay signed: a negative monthly net cash flow is
    ``value=-1_000_000, role="net_cashflow"``, never ``abs()`` under a "shortfall" label.
    """

    label: str
    kind: FactKind
    value: FactValue
    role: FactRole | None = None
    metric: str | None = None
    period: str | None = None
    scope: str | None = None
    source: FactSource | None = None


@dataclass(frozen=True)
class ToolOutcome:
    status: ToolStatus
    facts: tuple[ToolFact, ...] = ()
    note: str | None = None  # short machine code without digits, e.g. "partial_month"


@dataclass(frozen=True)
class ToolContext:
    """Built by the server from the authenticated session; never shown to the model."""

    connection_factory: Callable[[], AbstractContextManager[Connection]]
    session_id: str
    snapshot_id: str
    base_version: int
    as_of: date
    user_text: str = field(repr=False)
    prior_facts: Mapping[str, Fact] = field(default_factory=dict, repr=False)


@dataclass(frozen=True)
class ToolSpec:
    name: str
    kind: ToolKind
    description: str
    arguments: type[BaseModel]
    handler: Callable[[BaseModel, ToolContext], ToolOutcome]
