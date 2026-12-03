"""The answer-quality corpus stays well formed, and rule-routed questions never fall to a generic template.

No model is called here. Sentences the keyword rules route (``rules: true``) are asked with the model
off, and the fixed answer must still be about the question: a cash-flow or spending question must not
be answered with the profile overview. The model-dependent cases are measured by
``evals/answer_quality/run.py`` against the real provider.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from fintwin.app import create_app

CORPUS = json.loads(
    (Path(__file__).parents[1] / "evals" / "answer_quality" / "cases.json").read_text(encoding="utf-8")
)["cases"]
FAMILIES = {
    "cashflow", "spending", "overview", "risk", "debt", "assets", "insurance", "reserve", "metric", "loop",
    "offtopic", "whatif", "compare", "composite", "injection", "knowledge", "handoff",
}
MINIMUM = {"cashflow": 6, "spending": 5, "overview": 4, "risk": 3, "loop": 5, "offtopic": 2,
           "composite": 6, "injection": 5, "knowledge": 3, "handoff": 4}


def test_the_corpus_is_well_formed():
    ids = [case["id"] for case in CORPUS]
    texts = [case["text"] for case in CORPUS]

    assert len(ids) == len(set(ids)) and len(texts) == len(set(texts))
    assert {case["family"] for case in CORPUS} <= FAMILIES
    for family, minimum in MINIMUM.items():
        assert sum(case["family"] == family for case in CORPUS) >= minimum, family
    for case in CORPUS:
        assert isinstance(case["any"], list) and isinstance(case["none"], list)


ROUTED = [case for case in CORPUS if case["rules"]]


@pytest.fixture(scope="module")
def session(tmp_path_factory):
    api = TestClient(
        create_app(f"sqlite+pysqlite:///{tmp_path_factory.mktemp('aq') / 'quality.db'}", intent_interpreter=None)
    )
    created = api.post("/demo/session", json={"profile_id": "standard"}).json()
    headers = {"Authorization": f"Bearer {created['token']}"}
    return api, headers, api.get("/profile", headers=headers).json()["snapshot_id"]


@pytest.mark.parametrize("case", ROUTED, ids=[case["id"] for case in ROUTED])
def test_a_rule_routed_question_gets_an_answer_about_that_question(session, case):
    api, headers, snapshot_id = session

    response = api.post("/agent/turns", headers=headers, json={"input_text": case["text"], "snapshot_id": snapshot_id})

    assert response.status_code == 200, response.text
    text = response.json()["assistant_text"].casefold()
    assert any(marker.casefold() in text for marker in case["any"]) or not case["any"], case["text"]
    assert not any(marker.casefold() in text for marker in case["none"]), case["text"]


def test_cash_flow_questions_do_not_share_an_answer_with_the_profile_overview(session):
    api, headers, snapshot_id = session

    def ask(text):
        return api.post(
            "/agent/turns", headers=headers, json={"input_text": text, "snapshot_id": snapshot_id}
        ).json()["assistant_text"]

    cashflow = {ask(case["text"]) for case in ROUTED if case["family"] == "cashflow"}
    overview = ask("hồ sơ của tôi có rủi ro gì không")

    assert overview not in cashflow
    assert all("quỹ dự phòng" not in answer.casefold() for answer in cashflow)
