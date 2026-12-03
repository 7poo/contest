"""The agent core with the real tool registry and a scripted model, through the HTTP app."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient
from fintwin.agent.llm_client import ToolCall, ToolReply
from fintwin.agent.tools.registry import default_registry
from fintwin.app import create_app
from fintwin.db_schema import drafts, plans, profile_context_drafts, scenarios
from sqlalchemy import create_engine, func, select


class Script:
    def __init__(self, *steps):
        self.steps = list(steps)
        self.seen = []

    def complete_with_tools(self, messages, tools, *, max_tokens=700, timeout_s=None, tool_choice="auto"):
        self.seen.append(json.loads(json.dumps({"messages": messages, "tools": tools})))
        return self.steps.pop(0)


def test_the_real_registry_answers_a_profile_question_and_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("FINTWIN_AGENT_CORE", "1")
    url = f"sqlite+pysqlite:///{tmp_path / 'real.db'}"
    script = Script(
        ToolReply(None, (ToolCall("c1", "get_financial_profile", "{}"),)),
        ToolReply(None, (ToolCall("c2", "no_such_tool", "{}"), ToolCall("c3", "semantic_query", '{"session_id": "x"}'))),
        ToolReply("Mình chưa tra được đủ.", ()),
    )
    api = TestClient(
        create_app(
            url, intent_interpreter=None, conversation_client=None,
            agent_core_client=script, agent_tool_registry=default_registry(),
        )
    )
    created = api.post("/demo/session", json={"profile_id": "standard"}).json()
    headers = {"Authorization": f"Bearer {created['token']}"}
    profile = api.get("/profile", headers=headers).json()

    response = api.post(
        "/agent/turns", headers=headers,
        json={"input_text": "tình hình tài chính của tôi", "snapshot_id": profile["snapshot_id"]},
    )

    assert response.status_code == 200, response.text
    names = {item["function"]["name"] for item in script.seen[0]["tools"]}
    assert {"get_financial_profile", "handoff"} <= names
    first_tool = next(m for m in script.seen[1]["messages"] if m["role"] == "tool")
    assert json.loads(first_tool["content"])["status"] == "ok"
    statuses = [json.loads(m["content"])["status"] for m in script.seen[2]["messages"] if m["role"] == "tool"][1:]
    assert statuses == ["unknown_tool", "invalid_arguments"]
    engine = create_engine(url)
    with engine.connect() as connection:
        assert [
            connection.scalar(select(func.count()).select_from(t)) for t in (drafts, plans, scenarios, profile_context_drafts)
        ] == [0, 0, 0, 0]
    engine.dispose()
