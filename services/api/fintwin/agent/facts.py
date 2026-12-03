"""Facts: the contract between typed tools and what the agent says.

A tool that computes or reads a figure returns it as a ``Fact``. A model may
only reference a fact through a placeholder such as ``{{f1}}``; the server
renders the value. Facts are immutable for one turn and carry the
``snapshot_id`` and ``turn_id`` they were computed for, so a placeholder can
never resolve to a figure from another turn.

Validation is strict at construction: money is integer VND (never ``bool`` or
``float``), dates are calendar dates, and fact ids look like ``f1``.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from types import MappingProxyType
from typing import Literal

from .vi_format import Channel, format_date, format_ratio, format_vnd

FactKind = Literal["money_vnd", "date", "ratio", "count", "enum", "text"]
FactValue = int | date | float | Decimal | str
# What a figure MEANS, so the output guard can reject a draft that calls an expense a surplus or
# a spending share a saving share. Signed roles (net_cashflow, surplus_change) keep their sign.
FactRole = Literal[
    "income", "expense", "net_cashflow", "balance", "debt", "net_worth", "asset", "reserve",
    "goal_amount", "payment", "fee", "expense_share", "saving_share", "change", "months",
    "verdict", "label", "other",
]
FactSource = Literal["ledger", "profile_declared", "forecast", "simulation", "compute", "catalog"]

_FACT_ID = re.compile(r"^f\d+$")
_KINDS: frozenset[str] = frozenset({"money_vnd", "date", "ratio", "count", "enum", "text"})


@dataclass(frozen=True)
class Fact:
    """One server-computed value with a human label (vi-VN).

    ``role``/``metric``/``period``/``scope``/``source`` are optional meaning metadata
    (api-contract v0.16, "Fact có ngữ nghĩa"): ``metric`` is a semantic metric code
    (``actual_expense``), ``period`` an ISO month, ``YYYY-MM..YYYY-MM`` range or ISO date,
    ``scope`` a category code or ``all``. Money values keep their sign; the label never
    flips a sign to make a value read positive.
    """

    id: str
    label: str
    kind: FactKind
    value: FactValue
    role: FactRole | None = None
    metric: str | None = None
    period: str | None = None
    scope: str | None = None
    source: FactSource | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not _FACT_ID.fullmatch(self.id):
            raise ValueError("fact id must look like 'f1'")
        if not isinstance(self.label, str) or not self.label.strip():
            raise ValueError("fact label must be a non-empty string")
        if self.kind not in _KINDS:
            raise ValueError("unknown fact kind")
        value = self.value
        if self.kind in ("money_vnd", "count"):
            if isinstance(value, bool) or not isinstance(value, int):
                raise TypeError(f"{self.kind} fact value must be an int")
            if self.kind == "count" and value < 0:
                raise ValueError("count fact value must be non-negative")
        elif self.kind == "date":
            if isinstance(value, str):
                # Tool JSON carries ISO dates; normalize once at the boundary.
                object.__setattr__(self, "value", date.fromisoformat(value))
            elif isinstance(value, datetime) or not isinstance(value, date):
                raise TypeError("date fact value must be a date or ISO date string")
        elif self.kind == "ratio":
            if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
                raise TypeError("ratio fact value must be a float or Decimal")
        elif not isinstance(value, str) or not value.strip():
            raise TypeError(f"{self.kind} fact value must be a non-empty string")


@dataclass(frozen=True)
class FactSet:
    """Immutable facts for one turn, keyed by id."""

    snapshot_id: str
    turn_id: int | str
    facts: tuple[Fact, ...] = ()
    _by_id: Mapping[str, Fact] = field(init=False, repr=False, compare=False)

    def __init__(self, snapshot_id: str, turn_id: int | str, facts: Iterable[Fact] = ()) -> None:
        if not isinstance(snapshot_id, str) or not snapshot_id:
            raise ValueError("snapshot_id is required")
        # /agent/turns issues integer turn IDs; accept them (not bool) or a non-empty string.
        if isinstance(turn_id, bool) or not (
            (isinstance(turn_id, int) and turn_id >= 0) or (isinstance(turn_id, str) and turn_id)
        ):
            raise ValueError("turn_id is required")
        items = tuple(facts)
        by_id: dict[str, Fact] = {}
        for fact in items:
            if not isinstance(fact, Fact):
                raise TypeError("FactSet only holds Fact values")
            if fact.id in by_id:
                raise ValueError("duplicate fact id")
            by_id[fact.id] = fact
        object.__setattr__(self, "snapshot_id", snapshot_id)
        object.__setattr__(self, "turn_id", turn_id)
        object.__setattr__(self, "facts", items)
        object.__setattr__(self, "_by_id", MappingProxyType(by_id))

    def get(self, fact_id: str) -> Fact | None:
        return self._by_id.get(fact_id)

    def __getitem__(self, fact_id: str) -> Fact:
        return self._by_id[fact_id]

    def __contains__(self, fact_id: object) -> bool:
        return fact_id in self._by_id

    def __iter__(self) -> Iterator[Fact]:
        return iter(self.facts)

    def __len__(self) -> int:
        return len(self.facts)


def render(fact: Fact, channel: Channel, as_of: date | None = None) -> str:
    """Spell a fact's value for the given channel (vi-VN)."""
    if fact.kind == "money_vnd":
        return format_vnd(fact.value, channel=channel)  # type: ignore[arg-type]
    if fact.kind == "date":
        return format_date(fact.value, channel=channel, as_of=as_of)  # type: ignore[arg-type]
    if fact.kind == "ratio":
        return format_ratio(fact.value, channel=channel)  # type: ignore[arg-type]
    if fact.kind == "count":
        return str(fact.value)
    return str(fact.value)
