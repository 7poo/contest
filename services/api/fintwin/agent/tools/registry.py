"""Tool registry: strict schemas out, validated and snapshot-checked execution in.

``execute`` is the only door the agent core uses. It never raises, never puts exception text or
user data in ``note`` (notes are fixed machine codes) and never lets a handler run on arguments
that failed validation, named an unknown tool, carried a money amount the user did not say, or
belonged to a snapshot that is no longer current. Nothing here logs arguments or facts.
"""

from __future__ import annotations

import copy
from collections.abc import Iterable
from typing import Any

from pydantic import BaseModel, ValidationError

from ...agent.amount_support import mentioned_amounts
from ...ledger_forecast import LedgerForecastError
from ...semantic.registry import LedgerDatasetNotFound
from ..read_tools import (
    InvalidReadToolArguments,
    LedgerPeriodNotCovered,
    ReadContextError,
    StaleReadSnapshot,
)
from . import compute, control, read, simulate
from ._support import snapshot_is_current
from .base import ToolContext, ToolOutcome, ToolSpec
from .simulate import MoneyExtractor


def _inline_refs(node: Any, definitions: dict[str, Any]) -> Any:
    """Resolve ``$ref`` pointers, drop titles and make every object closed."""
    if isinstance(node, dict):
        if "$ref" in node:
            target = definitions[node["$ref"].rsplit("/", 1)[-1]]
            merged = {**copy.deepcopy(target), **{k: v for k, v in node.items() if k != "$ref"}}
            return _inline_refs(merged, definitions)
        result = {
            key: _inline_refs(value, definitions)
            for key, value in node.items()
            if key not in ("title", "$defs")
        }
        if result.get("type") == "object" or "properties" in result:
            result["additionalProperties"] = False
        return result
    if isinstance(node, list):
        return [_inline_refs(item, definitions) for item in node]
    return node


def function_schema(spec: ToolSpec) -> dict[str, Any]:
    raw = spec.arguments.model_json_schema()
    parameters = _inline_refs(raw, raw.get("$defs", {}))
    parameters.setdefault("type", "object")
    parameters.setdefault("properties", {})
    parameters["additionalProperties"] = False
    parameters.pop("description", None)
    return {
        "type": "function",
        "function": {"name": spec.name, "description": spec.description, "parameters": parameters},
    }


def _validation_note(exc: ValidationError) -> str:
    kinds = {error["type"] for error in exc.errors()}
    if "extra_forbidden" in kinds:
        return "unknown_field"
    if "missing" in kinds:
        return "missing_field"
    return "invalid_value"


class ToolRegistry:
    def __init__(self) -> None:
        self._specs: dict[str, ToolSpec] = {}
        self._money: dict[str, MoneyExtractor] = {}

    def register(self, spec: ToolSpec, *, money_arguments: MoneyExtractor | None = None) -> None:
        if spec.name in self._specs:
            raise ValueError("tool already registered")
        self._specs[spec.name] = spec
        if money_arguments is not None:
            self._money[spec.name] = money_arguments

    def specs(self) -> tuple[ToolSpec, ...]:
        return tuple(self._specs.values())

    def schemas(self) -> list[dict[str, Any]]:
        return [function_schema(spec) for spec in self._specs.values()]

    def execute(self, name: str, arguments: object, context: ToolContext) -> ToolOutcome:
        try:
            return self._execute(name, arguments, context)
        except Exception:  # noqa: BLE001 - the core must never see an exception
            return ToolOutcome("error", note="tool_failed")

    def _execute(self, name: str, arguments: object, context: ToolContext) -> ToolOutcome:
        spec = self._specs.get(name) if isinstance(name, str) else None
        if spec is None:
            return ToolOutcome("unknown_tool")
        if not isinstance(arguments, dict):
            return ToolOutcome("invalid_arguments", note="arguments_not_object")
        try:
            parsed = spec.arguments.model_validate(arguments)
        except ValidationError as exc:
            return ToolOutcome("invalid_arguments", note=_validation_note(exc))
        except (ValueError, TypeError):
            return ToolOutcome("invalid_arguments", note="invalid_value")
        if (spec.kind == "simulate" or spec.name in self._money) and not self._amounts_supported(spec, parsed, context):
            return ToolOutcome("invalid_arguments", note="unsupported_amount")
        if not snapshot_is_current(context):
            return ToolOutcome("error", note="stale_snapshot")
        try:
            outcome = spec.handler(parsed, context)
        except StaleReadSnapshot:
            return ToolOutcome("error", note="stale_snapshot")
        except LedgerPeriodNotCovered:
            return ToolOutcome("no_data", note="period_not_covered")
        except ReadContextError:
            return ToolOutcome("error", note="context_unavailable")
        except InvalidReadToolArguments:
            return ToolOutcome("invalid_arguments", note="invalid_value")
        except (LookupError, LedgerDatasetNotFound, LedgerForecastError):
            return ToolOutcome("no_data", note="no_data")
        except ValueError:
            # Domain validation from finance/advice/scenario or the semantic query.
            return ToolOutcome("invalid_arguments", note="invalid_value")
        if not snapshot_is_current(context):
            return ToolOutcome("error", note="stale_snapshot")
        return outcome

    def _amounts_supported(self, spec: ToolSpec, parsed: BaseModel, context: ToolContext) -> bool:
        extractor = self._money.get(spec.name)
        if extractor is None:
            return True
        amounts: Iterable[int] = extractor(parsed)
        allowed = set(mentioned_amounts(context.user_text))
        allowed.update(fact.value for fact in context.prior_facts.values() if fact.kind == "money_vnd")
        return all(amount in allowed for amount in amounts)


def default_registry() -> ToolRegistry:
    """The v1 tool set: three read tools, the forecast and what-if tools, compute and handoff."""
    registry = ToolRegistry()
    money_arguments = {**simulate.MONEY_ARGUMENTS, "handoff": control.handoff_money_arguments}
    for spec in (*read.SPECS, *simulate.SPECS, *compute.SPECS, *control.SPECS):
        registry.register(spec, money_arguments=money_arguments.get(spec.name))
    return registry
