"""Conversation topic: what the last agent-core turn was about, kept by the server.

The topic is built only from the meaning metadata of the facts a turn produced (metric code,
scope code, ISO period) and the names of the tools used. It never contains user text or values,
the model cannot write it, and it is valid only for the exact ``(snapshot_id, version)`` it was
saved under. The next turn gets it as one server-written line in the system prompt so that a
short follow-up ("còn tháng 9 thì sao?") keeps the metric and the category.

The store is process-local and bounded, like the purchase frame store; a restart forgets topics,
which only costs the next turn its shortcut.
"""

from __future__ import annotations

import re
from collections import OrderedDict
from collections.abc import Iterable
from dataclasses import dataclass

from .facts import Fact
from .insights import CATEGORY_LABELS, METRIC_LABELS

MAX_TOPICS = 256
MAX_METRICS = 2
MAX_SCOPES = 3
MAX_PERIODS = 2
_CODE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
_PERIOD = re.compile(r"^\d{4}-\d{2}(?:-\d{2})?(?:\.\.\d{4}-\d{2}(?:-\d{2})?)?$")
_NEUTRAL_SCOPES = frozenset({"all", "goal"})
_EXTRA_METRIC_LABELS = {
    "forecast_expense": "chi tiêu dự báo",
    "forecast_income": "thu nhập dự báo",
    "forecast_net_cashflow": "dòng tiền ròng dự báo",
    "forecast_balance": "số dư dự báo",
    "net_cashflow": "dòng tiền ròng",
    "total_income": "thu nhập",
    "actual_expense": "chi tiêu thực tế",
    "savings_rate": "tỷ lệ tiết kiệm",
    "expense_share": "tỷ trọng chi tiêu",
    "saving_share": "tỷ trọng tiết kiệm",
}


@dataclass(frozen=True)
class Topic:
    metrics: tuple[str, ...] = ()
    scopes: tuple[str, ...] = ()
    periods: tuple[str, ...] = ()
    tools: tuple[str, ...] = ()


def _distinct(values: Iterable[str | None], pattern: re.Pattern[str], limit: int) -> tuple[str, ...]:
    seen: list[str] = []
    for value in values:
        if isinstance(value, str) and pattern.match(value) and value not in seen:
            seen.append(value)
    return tuple(seen[: limit + 1])


def topic_from_facts(facts: Iterable[Fact], tools: Iterable[str]) -> Topic | None:
    """A topic from fact metadata, or None when the facts say nothing about metric or period."""
    items = [fact for fact in facts if fact.kind in ("money_vnd", "ratio", "count")]
    metrics = _distinct((fact.metric for fact in items), _CODE, MAX_METRICS)[:MAX_METRICS]
    periods = _distinct((fact.period for fact in items), _PERIOD, MAX_PERIODS)[:MAX_PERIODS]
    scopes = _distinct(
        (fact.scope for fact in items if fact.scope not in _NEUTRAL_SCOPES), _CODE, MAX_SCOPES
    )
    if len(scopes) > MAX_SCOPES:
        scopes = ()  # a breakdown across many categories is not a focus on one of them
    if not metrics and not periods:
        return None
    safe_tools = tuple(name for name in tools if isinstance(name, str) and _CODE.match(name))[:6]
    return Topic(metrics, scopes, periods, safe_tools)


def _period_text(period: str) -> str:
    if ".." in period:
        start, end = period.split("..", 1)
        return f"{_period_text(start)} đến {_period_text(end)}"
    parts = period.split("-")
    if len(parts) == 2:
        return f"tháng {parts[1]}/{parts[0]}"
    return f"ngày {parts[2]}/{parts[1]}/{parts[0]}"


def topic_line(topic: Topic) -> str:
    metric_names = [
        _EXTRA_METRIC_LABELS.get(code) or METRIC_LABELS.get(code, code.replace("_", " "))  # type: ignore[call-overload]
        for code in topic.metrics
    ]
    parts = [" và ".join(metric_names) or "số liệu"]
    if topic.scopes:
        parts.append("danh mục " + ", ".join(f"{CATEGORY_LABELS.get(code, code)} ({code})" for code in topic.scopes))
    if topic.periods:
        parts.append(", ".join(_period_text(period) for period in topic.periods))
    return "; ".join(parts)


class TopicStore:
    """Bounded, process-local topics keyed by (conversation or session, snapshot id, version)."""

    def __init__(self, capacity: int = MAX_TOPICS) -> None:
        self._capacity = capacity
        self._items: OrderedDict[str, tuple[str, int, Topic]] = OrderedDict()

    def get(self, key: str, *, snapshot_id: str, base_version: int) -> Topic | None:
        entry = self._items.get(key)
        if entry is None:
            return None
        if entry[0] != snapshot_id or entry[1] != base_version:
            del self._items[key]  # the profile moved on: the topic no longer holds
            return None
        return entry[2]

    def save(self, key: str, topic: Topic, *, snapshot_id: str, base_version: int) -> None:
        self._items[key] = (snapshot_id, base_version, topic)
        self._items.move_to_end(key)
        while len(self._items) > self._capacity:
            self._items.popitem(last=False)

    def clear(self, key: str) -> None:
        self._items.pop(key, None)
