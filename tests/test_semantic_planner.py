from __future__ import annotations

import json
from datetime import date
from typing import Self
from urllib.error import URLError

import pytest
from fintwin.agent import semantic_planner
from fintwin.agent.semantic_planner import SemanticPlannerUnavailable
from fintwin.semantic.query import SemanticQuery


class _FakeResponse:
    status = 200

    def __init__(self, payload: dict[str, object]):
        self._body = json.dumps(payload).encode("utf-8")

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def read(self, limit: int) -> bytes:
        return self._body[:limit]


class _MockOpener:
    def __init__(self, payload: dict[str, object]):
        self.payload = payload
        self.request = None
        self.timeout = None

    def open(self, request, *, timeout: float) -> _FakeResponse:
        self.request = request
        self.timeout = timeout
        return _FakeResponse(self.payload)


def _provider_response(plan: dict[str, object]) -> dict[str, object]:
    return {
        "choices": [
            {"message": {"content": json.dumps({"supported": True, "plan": plan})}}
        ]
    }


def test_plan_semantic_question_uses_fixed_json_provider_and_returns_typed_plan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("FINTWIN_DEEPSEEK_API_KEY", "server-test-key")
    plan_data = {
        "operation": "metric",
        "metric": "actual_expense",
        "start_date": "2026-11-01",
        "end_date": "2026-11-29",
        "category": "food",
        "group_by": "category",
    }
    opener = _MockOpener(_provider_response(plan_data))
    monkeypatch.setattr(semantic_planner, "_opener", opener)

    result = semantic_planner.plan_semantic_question(
        "Chi tiêu ăn uống tháng này theo nhóm nào?", as_of=date(2026, 11, 30)
    )

    assert isinstance(result, SemanticQuery)
    assert result.operation == "metric"
    assert result.metric == "actual_expense"
    assert result.start_date == "2026-11-01"
    assert result.end_date == "2026-11-29"
    assert result.category == "food"
    assert result.group_by == "category"

    request = opener.request
    assert request is not None
    assert request.full_url == "https://api.deepseek.com/chat/completions"
    assert request.get_method() == "POST"
    assert request.get_header("Authorization") == "Bearer server-test-key"
    assert opener.timeout == 8.0
    body = json.loads(request.data)
    assert body["model"] == "deepseek-flash"
    assert body["response_format"] == {"type": "json_object"}
    assert body["thinking"] == {"type": "disabled"}
    assert body["max_tokens"] <= 512
    prompt = body["messages"][0]["content"]
    assert "as_of=2026-11-30" in prompt
    assert "ledger data" in prompt
    assert "transaction_type" in prompt
    assert '"ăn uống":"food"' in prompt


def test_validated_planner_accepts_catalogued_canonical_transaction_type() -> None:
    catalog = {
        "operations": ["list"],
        "operation_fields": {
            "list": {
                "required": ["operation", "start_date", "end_date"],
                "allowed_fields": [
                    "operation",
                    "start_date",
                    "end_date",
                    "transaction_type",
                ],
            }
        },
        "fields": {
            "operation": {"values": ["list"]},
            "start_date": {"type": "date"},
            "end_date": {"type": "date"},
            "transaction_type": {"values": ["internal_transfer"]},
        },
        "metric_constraints": {},
    }
    response = json.dumps(
        {
            "supported": True,
            "plan": {
                "operation": "list",
                "start_date": "2026-10-01",
                "end_date": "2026-10-31",
                "transaction_type": "internal_transfer",
            },
        }
    )

    result = semantic_planner._validated_plan(response, catalog=catalog)

    assert isinstance(result, SemanticQuery)
    assert result.transaction_type == "internal_transfer"


def test_unconfigured_planner_returns_none_without_network_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("FINTWIN_DEEPSEEK_API_KEY", raising=False)
    opener = _MockOpener({})
    monkeypatch.setattr(semantic_planner, "_opener", opener)

    assert not semantic_planner.semantic_planner_configured()
    assert (
        semantic_planner.plan_semantic_question("Chi tiêu tháng này?", as_of=date(2026, 11, 30))
        is None
    )
    assert opener.request is None


@pytest.mark.parametrize(
    "model_plan",
    [
        {"operation": "raw_sql", "sql": "SELECT 1"},
        {
            "operation": "metric",
            "metric": "actual_expense",
            "start_date": "2026-11-01",
            "end_date": "2026-11-29",
            "category": "not-a-ledger-category",
        },
        {
            "operation": "metric",
            "metric": "total_income",
            "start_date": "2026-11-01",
            "end_date": "2026-11-29",
            "group_by": "date",
        },
    ],
)
def test_rejected_model_plans_fail_closed(
    monkeypatch: pytest.MonkeyPatch, model_plan: dict[str, object]
) -> None:
    monkeypatch.setenv("FINTWIN_DEEPSEEK_API_KEY", "server-test-key")
    opener = _MockOpener(_provider_response(model_plan))
    monkeypatch.setattr(semantic_planner, "_opener", opener)

    result = semantic_planner.plan_semantic_question(
        "Show my November spending", as_of=date(2026, 11, 30)
    )

    assert result is None


def test_unsupported_provider_response_returns_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FINTWIN_DEEPSEEK_API_KEY", "server-test-key")
    opener = _MockOpener(
        {"choices": [{"message": {"content": json.dumps({"supported": False})}}]}
    )
    monkeypatch.setattr(semantic_planner, "_opener", opener)

    assert (
        semantic_planner.plan_semantic_question("What is my credit score?", as_of=date(2026, 11, 30))
        is None
    )


def test_provider_error_is_generic_and_does_not_echo_question_or_credential(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("FINTWIN_DEEPSEEK_API_KEY", "private-provider-key")

    class _FailingOpener:
        def open(self, _request, *, timeout: float) -> None:
            raise URLError("request contained private question and private-provider-key")

    monkeypatch.setattr(semantic_planner, "_opener", _FailingOpener())
    private_question = "private financial question"

    with pytest.raises(SemanticPlannerUnavailable) as error:
        semantic_planner.plan_semantic_question(private_question, as_of=date(2026, 11, 30))

    assert str(error.value) == "semantic query planner is unavailable"
    assert private_question not in str(error.value)
    assert "private-provider-key" not in str(error.value)


def test_redirect_handler_refuses_to_forward_provider_authorization() -> None:
    handler = semantic_planner._NoRedirectHandler()
    request = semantic_planner.Request("https://api.deepseek.com/chat/completions")

    assert (
        handler.redirect_request(
            request,
            None,
            302,
            "Found",
            {},
            "https://untrusted.example/chat/completions",
        )
        is None
    )
