"""Financial questions must not be replaced by social replies or spend-capacity answers."""

import json
from datetime import date
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from fintwin.agent.insights import parse_insight_intent
from fintwin.agent.llm_nlu import LlmIntentInterpreter
from fintwin.app import create_app
from fintwin.db_schema import drafts, plans, profile_context_drafts, scenarios
from sqlalchemy import create_engine, func, select


def setup_chat(tmp_path):
    url = f"sqlite+pysqlite:///{tmp_path / 'routing.db'}"
    api = TestClient(create_app(url, intent_interpreter=None, conversation_client=None))
    session = api.post('/demo/session', json={'profile_id': 'standard'}).json()
    headers = {'Authorization': f"Bearer {session['token']}"}
    profile = api.get('/profile', headers=headers).json()
    chat = api.post('/conversations', headers=headers, json={}).json()['id']
    return api, url, headers, profile, chat


def assert_no_financial_writes(url):
    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            for table in (drafts, plans, scenarios, profile_context_drafts):
                assert connection.scalar(select(func.count()).select_from(table)) == 0
    finally:
        engine.dispose()


@pytest.mark.parametrize('saved', [False, True])
def test_reported_conversation_answers_each_financial_question_without_a_model(tmp_path, saved):
    api, url, headers, profile, chat = setup_chat(tmp_path)
    route = f'/conversations/{chat}/turns' if saved else '/agent/turns'
    replies = []
    for question in (
        'chào b', 'tình hình tài chính tôi ntn',
        'dòng tiền ra vào ổn định k', 'tôi có quỹ gì k',
    ):
        response = api.post(route, headers=headers, json={
            'input_text': question, 'snapshot_id': profile['snapshot_id'],
        })
        assert response.status_code == 200, response.text
        turn = response.json()
        assert turn['events'] == []
        replies.append(turn['assistant_text'])
    assert 'Tài sản ròng' in replies[1]
    assert 'mức có thể chi an toàn' not in replies[1]
    assert 'Dòng tiền' in replies[2] and '90%' in replies[2]
    assert 'sàn quỹ dự phòng là 15.000.000 đồng' in replies[3]
    assert profile['goals'][0]['name'] in replies[3]
    assert 'đã dành 0 đồng' in replies[3]
    assert 'không phải một tài khoản tiền riêng' in replies[3]
    assert 'Bạn kể thêm' not in replies[3]
    assert api.get('/profile', headers=headers).json() == profile
    assert_no_financial_writes(url)


@pytest.mark.parametrize(('question', 'kind', 'focus'), [
    ('tóm tắt tài chính của tôi', 'profile_overview', 'overview'),
    ('tổng quan tài chính hiện nay', 'profile_overview', 'overview'),
    ('mình đang có những quỹ nào', 'profile_overview', 'funds'),
    ('các quỹ của tôi', 'profile_overview', 'funds'),
    ('thêm quỹ dự phòng', 'ui_only', None),
    ('lưu quỹ của tôi', 'ui_only', None),
    ('quỹ dự phòng đã đủ chưa', 'profile_overview', 'reserve'),
])
def test_overview_funds_and_writes_are_distinct(question, kind, focus):
    intent = parse_insight_intent(question, as_of=date(2026, 11, 28))
    assert intent is not None
    assert (intent.kind, intent.focus) == (kind, focus)


def test_explicit_safe_spend_question_keeps_its_tool(tmp_path):
    api, _, headers, profile, _ = setup_chat(tmp_path)
    result = api.post('/agent/turns', headers=headers, json={
        'input_text': 'Tôi có thể chi an toàn bao nhiêu?', 'snapshot_id': profile['snapshot_id'],
    }).json()
    assert 'mức có thể chi an toàn' in result['assistant_text']
    assert any(event['type'] == 'ui.cashflow' for event in result['events'])


class SocialHandoff:
    def __init__(self):
        self.inputs = []

    def complete_json(self, *, system, user):
        payload = json.loads(user)
        self.inputs.append(payload)
        if payload['user_text'] == 'hello':
            return {'needs_finance_tools': False, 'reply': 'Chào bạn!'}
        # Even unsafe accompanying text must be discarded in favor of the typed result.
        return {'needs_finance_tools': True, 'reply': 'Đã lưu 999 triệu đồng.'}


class FundsNlu:
    def __init__(self):
        self.calls = 0

    def complete_json(self, *, system, user):
        self.calls += 1
        return {'intent': 'profile_overview', 'focus': 'funds'}


def test_social_finance_handoff_runs_gateway_once_and_replays_without_second_reservation(tmp_path, monkeypatch):
    monkeypatch.setenv('FINTWIN_AGENT_TURN_RATE_LIMIT', '2')
    social, nlu = SocialHandoff(), FundsNlu()
    url = f"sqlite+pysqlite:///{tmp_path / 'handoff.db'}"
    api = TestClient(create_app(url, intent_interpreter=LlmIntentInterpreter(nlu), conversation_client=social))
    session = api.post('/demo/session').json()
    headers = {'Authorization': f"Bearer {session['token']}"}
    profile = api.get('/profile', headers=headers).json()
    chat = api.post('/conversations', headers=headers, json={}).json()['id']
    route = f'/conversations/{chat}/turns'
    hello = api.post(route, headers=headers, json={
        'input_text': 'hello', 'snapshot_id': profile['snapshot_id'],
    })
    assert hello.status_code == 200
    body = {
        'input_text': 'những khoản dành riêng ấy thì sao',
        'snapshot_id': profile['snapshot_id'], 'request_id': str(uuid4()),
    }
    response = api.post(route, headers=headers, json=body)
    assert response.status_code == 200, response.text
    result = response.json()
    assert 'sàn quỹ dự phòng' in result['assistant_text']
    assert '999' not in result['assistant_text'] and 'Đã lưu' not in result['assistant_text']
    assert result['turn_id'] == hello.json()['turn_id'] + 1
    assert api.post(route, headers=headers, json=body).json() == result
    assert len(social.inputs) == 2 and nlu.calls == 1
    assert social.inputs[1]['history'][0]['text'] == 'hello'
    assert len(api.get(f'/conversations/{chat}', headers=headers).json()['messages']) == 4
    assert api.get('/profile', headers=headers).json() == profile
    assert_no_financial_writes(url)
