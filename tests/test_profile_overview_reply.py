"""Profile overview: the model picks what matters for the question; the server owns every figure.

A fake model stands in for DeepSeek. The checks are about the contract: an accepted draft shows the
server's figures and the server-appended gap and "simulated data" notes, any unsafe or graver-than-the-
verdict draft is replaced by the fixed review, and the model is never sent an amount.
"""

from __future__ import annotations

import json
import re

import pytest
from fastapi.testclient import TestClient
from fintwin.agent.llm_nlu import LlmIntentInterpreter
from fintwin.app import create_app

QUESTION = "bạn có thể cho tôi biết được tình trạng tài chính cá nhân k"
FIXED_REVIEW_START = "Kết luận: nền tài chính khá ổn"


class FakeModel:
    def __init__(self, reply, focus="overview"):
        self.reply = reply
        self.focus = focus
        self.payloads: list[dict] = []

    def complete_json(self, *, system, user):
        payload = json.loads(user)
        if "topic" in payload:
            self.payloads.append(payload)
            return {"reply": self.reply} if self.reply is not None else {}
        if "today" in payload:  # the intent reading: the model recognizes a whole-profile question
            return {"intent": "profile_overview", "focus": self.focus}
        return {}


def _api(tmp_path, reply, focus="overview"):
    model = FakeModel(reply, focus)
    api = TestClient(
        create_app(f"sqlite+pysqlite:///{tmp_path / 'overview.db'}", intent_interpreter=LlmIntentInterpreter(model))
    )
    created = api.post("/demo/session", json={"profile_id": "standard"}).json()
    headers = {"Authorization": f"Bearer {created['token']}"}
    profile = api.get("/profile", headers=headers).json()
    return api, model, headers, profile


def _say(api, headers, profile, text):
    response = api.post(
        "/agent/turns", headers=headers, json={"input_text": text, "snapshot_id": profile["snapshot_id"]}
    )
    assert response.status_code == 200, response.text
    return response.json()["assistant_text"]


def test_an_accepted_draft_shows_server_figures_and_keeps_the_server_notes(tmp_path):
    api, model, headers, profile = _api(
        tmp_path,
        "Nhìn chung bạn khá ổn: tài sản ròng {{f1}}, tổng dư nợ {{f2}}. "
        "Bạn muốn xem kỹ nợ, tài sản hay quỹ dự phòng?",
    )

    text = _say(api, headers, profile, QUESTION)

    assert len(model.payloads) == 1
    assert text.startswith("Nhìn chung bạn khá ổn: tài sản ròng 75.000.000 đồng, tổng dư nợ 0 đồng.")
    # The draft never mentioned the data gap or the simulated-data note; the server appends both.
    assert "Lưu ý:" in text and "dữ liệu hồ sơ khai báo mô phỏng" in text


@pytest.mark.parametrize(
    "draft",
    [
        "Tài sản ròng của bạn khoảng 75.000.000 đồng.",  # a number typed by the model
        "Bạn có tài sản ròng {{f77}}.",  # a placeholder that is not a fact
        "Mình đã lưu hồ sơ của bạn, tài sản ròng {{f1}}.",  # claims a write
        "Hồ sơ của bạn có rủi ro nghiêm trọng, tài sản ròng {{f1}}.",  # graver than the server verdict
        "Bạn nên mua vàng để lợi nhuận cao hơn, tài sản ròng {{f1}}.",  # investment advice
        "Trong hai tháng tới bạn nên tích lũy thêm.",  # a spelled-out count
    ],
)
def test_an_unsafe_or_graver_than_the_verdict_draft_gives_the_fixed_review(tmp_path, draft):
    api, _, headers, profile = _api(tmp_path, draft)

    assert _say(api, headers, profile, QUESTION).startswith(FIXED_REVIEW_START)


def test_without_a_usable_model_reply_the_fixed_review_is_served(tmp_path):
    api, model, headers, profile = _api(tmp_path, None)

    text = _say(api, headers, profile, QUESTION)

    assert len(model.payloads) == 1 and text.startswith(FIXED_REVIEW_START)


def test_the_model_sees_the_calibrated_verdict_and_flags_but_no_amount(tmp_path):
    api, model, headers, profile = _api(tmp_path, "Ổn. {{f1}}")

    _say(api, headers, profile, QUESTION)

    payload = model.payloads[0]
    assert payload["topic"] == "overview"
    assert payload["verdict"].startswith("nền tài chính khá ổn")
    assert payload["has_debt"] is False and payload["income_vs_expense"] == "thu lớn hơn chi"
    assert payload["risks"] == [{"label": "quỹ dự phòng thấp hơn mức tham khảo", "severity": "cao"}]
    seen = json.dumps(payload, ensure_ascii=False).replace(QUESTION, "")
    assert not re.search(r"\d{4,}", seen)  # no amount: only labels, flags and ids like "f1"
    assert {"id": "f1", "label": "tài sản ròng"} in payload["facts"]


def test_a_risk_question_is_sent_with_the_risk_topic(tmp_path):
    api, model, headers, profile = _api(tmp_path, "Ổn. {{f1}}", focus="risk")

    _say(api, headers, profile, "hồ sơ của tôi có rủi ro gì không")

    assert model.payloads[0]["topic"] == "risk"


def test_a_question_about_one_part_keeps_its_fixed_focused_answer(tmp_path):
    api, model, headers, profile = _api(tmp_path, "Ổn. {{f1}}")

    text = _say(api, headers, profile, "tôi còn nợ bao nhiêu")

    assert model.payloads == []  # the debt answer is already specific to the question
    assert text.startswith("Hồ sơ không ghi khoản nợ nào.")
