"""Follow-up turns keep the purchase frame, and only inside its safety bounds."""

import re
from datetime import date
from uuid import uuid4

import fintwin.app as app_module
import pytest
from fastapi.testclient import TestClient
from fintwin.agent.conversation_frame import (
    FrameStore,
    PurchaseFrame,
    apply_purchase_defaults,
    merge_followup,
)
from fintwin.agent.text_router import TextIntent, parse_text_intent
from fintwin.db_schema import drafts, plans, scenarios
from sqlalchemy import create_engine, func, select


@pytest.fixture
def demo(tmp_path):
    url = f"sqlite+pysqlite:///{tmp_path / 'frame.sqlite'}"
    with TestClient(app_module.create_app(url, intent_interpreter=None)) as api:
        yield api, url


def _open(api, profile_id="standard"):
    response = api.post("/demo/session", json={"profile_id": profile_id})
    assert response.status_code == 200, response.text
    headers = {"Authorization": f"Bearer {response.json()['token']}"}
    return headers, api.get("/profile", headers=headers).json()


def _turn(api, headers, profile, text):
    body = {"input_text": text, "snapshot_id": profile["snapshot_id"], "request_id": str(uuid4())}
    response = api.post("/agent/turns", headers=headers, json=body)
    assert response.status_code == 200, response.text
    turn = response.json()
    assert turn["workflow"] is None
    return turn


def _types(turn):
    return [event["type"] for event in turn["events"]]


def _payload(turn, kind):
    (payload,) = [event["payload"] for event in turn["events"] if event["type"] == kind]
    return payload


def _count(url, table):
    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            return connection.scalar(select(func.count()).select_from(table))
    finally:
        engine.dispose()


def _replace_profile(api, headers, profile, **changes):
    body = {key: profile[key] for key in ("as_of", "balance_vnd", "reserve_vnd", "items", "goals")}
    body.update(base_snapshot_id=profile["snapshot_id"], base_version=profile["version"], **changes)
    draft = api.post("/profile/drafts", headers=headers, json=body)
    assert draft.status_code == 200, draft.text
    receipt = api.post(
        f"/profile/drafts/{draft.json()['draft_id']}/confirm",
        headers=headers | {"Idempotency-Key": str(uuid4())},
    )
    assert receipt.status_code == 200, receipt.text
    return api.get("/profile", headers=headers).json()


def test_three_turn_installment_then_cash_keeps_the_stated_price(demo):
    api, url = demo
    headers, profile = _open(api)

    first = _turn(api, headers, profile, "mua laptop 25 triệu trả góp")
    assert first["events"] == []
    assert "mấy tháng" in first["assistant_text"]
    # One question at a time: the fee is asked next, not in the same breath.
    assert "phí" not in first["assistant_text"].casefold()
    assert _count(url, scenarios) == 0

    second = _turn(api, headers, profile, "12 tháng, phí 0 đồng")
    simulated = _payload(second, "ui.cashflow")["scenario"]
    assert simulated["amount_vnd"] == 25_000_000
    assert simulated["payment_type"] == "installment"
    assert simulated["fees_vnd"] == 0
    # The defaulted dates are stated, not hidden.
    assert "Giả định minh bạch" in second["assistant_text"]
    assert "mua hôm nay" in second["assistant_text"]

    third = _turn(api, headers, profile, "thế còn trả thẳng thì sao?")
    comparison = _payload(third, "ui.comparison")
    results = [option["result"] for option in comparison["options"]]
    assert {result["payment_type"] for result in results} == {"installment", "cash"}
    assert {result["amount_vnd"] for result in results} == {25_000_000}
    installment = next(r for r in results if r["payment_type"] == "installment")
    assert len(installment["schedule"]) == 12 and installment["fees_vnd"] == 0
    assert _count(url, drafts) == 0
    assert _count(url, plans) == 0


def test_missing_installment_terms_are_asked_one_at_a_time(demo):
    api, _ = demo
    headers, profile = _open(api)

    _turn(api, headers, profile, "mua laptop 25 triệu trả góp")
    term_only = _turn(api, headers, profile, "12 tháng")
    assert term_only["events"] == []
    assert "tổng phí trả góp bao nhiêu" in term_only["assistant_text"].casefold()
    assert term_only["assistant_text"].count("?") == 1
    free = _turn(api, headers, profile, "miễn phí")
    simulated = _payload(free, "ui.cashflow")["scenario"]
    assert (simulated["amount_vnd"], simulated["fees_vnd"]) == (25_000_000, 0)


def test_purchase_option_references_read_stored_results_and_draft_only_the_focused_option(demo):
    api, url = demo
    headers, profile = _open(api)
    cash = _turn(api, headers, profile, "Mua laptop 25 triệu trả thẳng")
    cash_result = _payload(cash, "ui.cashflow")["scenario"]
    count = _count(url, scenarios)

    reserve = _turn(api, headers, profile, "Phương án vừa rồi có ảnh hưởng quỹ dự phòng không?")
    assert "13.000.000 đồng" in reserve["assistant_text"]
    assert cash_result["reserve_shortfall_vnd"] == 13_000_000
    assert _count(url, scenarios) == count

    compared = _turn(api, headers, profile, "Mua laptop 10 triệu")
    options = _payload(compared, "ui.comparison")["options"]
    ids = [option["scenario_id"] for option in options]
    count = _count(url, scenarios)
    repeated = _turn(api, headers, profile, "So sánh hai phương án đó")
    assert _payload(repeated, "ui.comparison")["options"] == options
    assert _count(url, scenarios) == count

    unclear = _turn(api, headers, profile, "Tôi chọn phương án đó")
    assert not unclear["events"]
    assert "số mấy" in unclear["assistant_text"]
    _turn(api, headers, profile, "Còn phương án đầu tiên?")
    picked = _turn(api, headers, profile, "Tôi chọn phương án đó")
    draft = _payload(picked, "ui.draft")
    assert draft["preview"]["scenario_id"] == ids[0]
    assert not _turn(api, headers, profile, "Tôi chọn phương án đó")["events"]
    assert _count(url, scenarios) == count
    assert _count(url, drafts) == 1
    assert _count(url, plans) == 0


def test_purchase_option_reference_is_lost_on_profile_change_and_cannot_cross_sessions(demo):
    api, _ = demo
    headers, profile = _open(api)
    _turn(api, headers, profile, "Mua laptop 25 triệu trả thẳng")

    other_headers, other_profile = _open(api)
    other = _turn(api, other_headers, other_profile, "Phương án vừa rồi có ảnh hưởng quỹ dự phòng không?")
    assert "chưa có phương án" in other["assistant_text"]

    updated = _replace_profile(api, headers, profile, balance_vnd=40_000_000)
    old = _turn(api, headers, updated, "Còn phương án đầu tiên?")
    assert "chưa có phương án" in old["assistant_text"]
    assert other["events"] == old["events"] == []


def test_spoken_term_correction_survives_the_fee_followup(demo):
    api, url = demo
    headers, profile = _open(api)
    _turn(api, headers, profile, "Mua laptop 25 triệu trả góp")

    corrected = _turn(api, headers, profile, "Trả góp 6 tháng à thôi 12 tháng")
    assert corrected["events"] == []
    assert "12 tháng" in corrected["assistant_text"]
    assert "6 tháng" not in corrected["assistant_text"]
    _turn(api, headers, profile, "Phí 2 triệu")

    compared = _turn(api, headers, profile, "Thế còn trả thẳng thì sao?")
    options = _payload(compared, "ui.comparison")["options"]
    results = [option["result"] for option in options]
    schedule = next(result["schedule"] for result in results if result["payment_type"] == "installment")
    assert len(schedule) == 12
    assert _count(url, drafts) == 0
    assert _count(url, plans) == 0


def test_ambiguous_new_term_does_not_use_the_previous_term(demo):
    api, url = demo
    headers, profile = _open(api)
    first = _turn(api, headers, profile, "Mua laptop 25 triệu trả góp 12 tháng, phí 0 đồng")
    assert _payload(first, "ui.cashflow")["scenario"]["fees_vnd"] == 0
    before = _count(url, scenarios)

    ambiguous = _turn(api, headers, profile, "Trả góp 6 hoặc 9 tháng")
    assert "mấy tháng" in ambiguous["assistant_text"]
    assert ambiguous["events"] == []
    assert _count(url, scenarios) == before


def test_profile_change_voids_the_frame(demo):
    api, url = demo
    headers, profile = _open(api)

    _turn(api, headers, profile, "mua laptop 25 triệu trả góp")
    changed = _replace_profile(api, headers, profile, balance_vnd=profile["balance_vnd"] + 1_000_000)
    assert changed["snapshot_id"] != profile["snapshot_id"]

    followup = _turn(api, headers, changed, "12 tháng, phí 0 đồng")
    assert followup["events"] == []
    assert "chưa hiểu ý bạn" in followup["assistant_text"]
    assert _count(url, scenarios) == 0


def test_read_only_side_question_keeps_the_frame(demo):
    api, _ = demo
    headers, profile = _open(api)

    _turn(api, headers, profile, "mua laptop 25 triệu trả góp")
    side = _turn(api, headers, profile, "Tôi có thể chi tiêu an toàn bao nhiêu?")
    assert _payload(side, "ui.cashflow")["source"] == "financial_summary"
    profile_read = _turn(api, headers, profile, "Xem lại hồ sơ của tôi")
    assert profile_read["events"] == []

    back = _turn(api, headers, profile, "12 tháng, phí 0 đồng")
    assert _payload(back, "ui.cashflow")["scenario"]["amount_vnd"] == 25_000_000


def test_frame_expires_after_unrelated_turns(demo):
    api, _ = demo
    headers, profile = _open(api)

    _turn(api, headers, profile, "mua laptop 25 triệu trả góp")
    for _ in range(4):
        _turn(api, headers, profile, "Tôi có thể chi tiêu an toàn bao nhiêu?")
    late = _turn(api, headers, profile, "12 tháng, phí 0 đồng")
    assert late["events"] == []
    assert "chưa hiểu ý bạn" in late["assistant_text"]


def test_new_price_replaces_the_old_only_when_supported(demo):
    api, url = demo
    headers, profile = _open(api)

    first = _turn(api, headers, profile, "mua laptop 25 triệu trả thẳng")
    assert _payload(first, "ui.cashflow")["scenario"]["amount_vnd"] == 25_000_000

    changed = _turn(api, headers, profile, "thế còn 20 triệu thì sao?")
    scenario = _payload(changed, "ui.cashflow")["scenario"]
    assert (scenario["amount_vnd"], scenario["payment_type"]) == (20_000_000, "cash")

    before = _count(url, scenarios)
    vague = _turn(api, headers, profile, "thế còn khoảng 22 triệu thì sao?")
    # An unconfirmed price is asked for; neither the old nor the vague one runs.
    assert vague["events"] == []
    assert "món này giá bao nhiêu?" in vague["assistant_text"].casefold()
    assert _count(url, scenarios) == before


def test_proactive_suggestion_sentence_works_verbatim(demo):
    api, _ = demo
    headers, profile = _open(api)

    advice = _turn(api, headers, profile, "Tôi có 25 triệu, lên kế hoạch mua laptop")
    assert _types(advice) == ["ui.comparison"]
    match = re.search(r"“(?P<sentence>[^”]+)”", advice["assistant_text"])
    assert match is not None
    sentence = match.group("sentence")

    followup = _turn(api, headers, profile, sentence)
    results = [option["result"] for option in _payload(followup, "ui.comparison")["options"]]
    assert {result["amount_vnd"] for result in results} == {25_000_000}
    installment = next(r for r in results if r["payment_type"] == "installment")
    assert len(installment["schedule"]) == 12
    assert installment["fees_vnd"] == 300_000
    assert {result["payment_type"] for result in results} == {"cash", "installment"}


def test_followups_never_create_a_draft_and_agreeing_never_commits(demo):
    api, url = demo
    headers, profile = _open(api)

    for text in (
        "mua laptop 25 triệu trả góp",
        "12 tháng, phí 0 đồng",
        "thế còn trả thẳng thì sao?",
        "đồng ý lưu",
        "Đồng ý lưu kế hoạch đi",
    ):
        turn = _turn(api, headers, profile, text)
        assert "ui.draft" not in _types(turn)
    assert _count(url, drafts) == 0
    assert _count(url, plans) == 0
    assert api.get("/profile", headers=headers).json()["snapshot_id"] == profile["snapshot_id"]


def test_explicit_draft_request_uses_the_frame_then_clears_it(demo):
    api, url = demo
    headers, profile = _open(api)

    _turn(api, headers, profile, "mua laptop 25 triệu trả thẳng")
    drafted = _turn(api, headers, profile, "Tạo bản nháp cho phương án này")
    assert _types(drafted) == ["ui.cashflow", "ui.draft"]
    assert _payload(drafted, "ui.draft")["status"] == "pending"
    assert _count(url, drafts) == 1
    assert _count(url, plans) == 0

    after = _turn(api, headers, profile, "thế còn 20 triệu thì sao?")
    assert after["events"] == []
    assert _count(url, drafts) == 1


# ---------------------------------------------------------------------------
# Pure merge and defaults rules
# ---------------------------------------------------------------------------

_AS_OF = date(2026, 11, 28)
_FRAME = PurchaseFrame(
    snapshot_id="s",
    base_version=1,
    amount_vnd=25_000_000,
    payment_type="installment",
    sources=(("amount_vnd", "user"), ("payment_type", "user")),
)


def test_unrelated_unknown_text_is_not_a_followup():
    for text in ("Bitcoin ngày mai sẽ tăng bao nhiêu?", "đồng ý lưu", "thế nào?"):
        assert merge_followup(_FRAME, TextIntent(kind="unknown"), text, _AS_OF) is None


def test_merge_never_carries_a_draft_request():
    merged = merge_followup(_FRAME, TextIntent(kind="unknown"), "12 tháng, phí 0 đồng", _AS_OF)
    assert merged is not None and merged.kind == "purchase" and not merged.create_draft
    assert merged.purchase is not None
    assert (merged.purchase.amount_vnd, merged.purchase.term_months, merged.purchase.total_fees_vnd) == (
        25_000_000,
        12,
        0,
    )


def test_a_new_purchase_sentence_starts_over():
    intent = parse_text_intent("mua điện thoại 10 triệu trả thẳng", as_of=_AS_OF)
    assert merge_followup(_FRAME, intent, "mua điện thoại 10 triệu trả thẳng", _AS_OF) is None


def test_defaults_skip_dates_the_user_tried_to_say():
    text = "Mua tủ lạnh 25 triệu trả thẳng, tính tới mãi sau"
    intent, assumed = apply_purchase_defaults(
        parse_text_intent(text, as_of=_AS_OF), text, as_of=_AS_OF
    )
    assert "horizon_date" not in assumed
    assert intent.purchase is not None and intent.purchase.horizon_date is None


def test_frame_store_checks_version_and_counts_turns():
    store = FrameStore()
    store.save("a", _FRAME)
    assert store.get("a", snapshot_id="s", base_version=2) is None
    assert store.get("a", snapshot_id="s", base_version=1) is None  # dropped on mismatch
    store.save("a", _FRAME)
    for _ in range(_FRAME.turns_left - 1):
        store.tick("a")
    assert store.get("a", snapshot_id="s", base_version=1) is not None
    store.tick("a")
    assert store.get("a", snapshot_id="s", base_version=1) is None


def test_explicit_zero_fee_in_one_sentence_is_kept(demo):
    """Regression: "phí 0 đồng" next to the price used to be dropped and asked again."""
    api, url = demo
    headers, profile = _open(api)
    turn = _turn(api, headers, profile, "mua laptop 25 triệu trả góp 6 tháng phí 0 đồng")
    assert "ui.cashflow" in _types(turn)
    scenario = _payload(turn, "ui.cashflow")["scenario"]
    assert scenario["amount_vnd"] == 25_000_000
    assert scenario["fees_vnd"] == 0
    assert _count(url, drafts) == 0


def test_spoken_save_outside_a_workflow_explains_ui_confirmation(demo):
    api, url = demo
    headers, profile = _open(api)
    _turn(api, headers, profile, "mua laptop 25 triệu trả góp 6 tháng phí 0 đồng")
    turn = _turn(api, headers, profile, "đồng ý lưu luôn")
    assert "bấm xác nhận" in turn["assistant_text"]
    assert turn["events"] == []
    assert _count(url, drafts) == 0
    assert _count(url, plans) == 0
