"""Hành vi cốt lõi với TTS/LLM giả (không cần GPU, model hay API key)."""
import time
from itertools import pairwise

import pytest
from voice_call.audio_out import SimClockSink
from voice_call.config import Settings
from voice_call.conversation import CallSession
from voice_call.llm import ScriptedLLM
from voice_call.tts import FakeTTS

FACTS = {"month": "2026-10", "total_spent": 18_000_000, "safe_to_spend": 12_000_000}


def make(replies, ttft=0.05, tps=200, fillers=False):
    s = Settings(llm_provider="deepseek", llm_api_key="x", fillers=fillers)
    tts, llm = FakeTTS(ms_per_char=40), ScriptedLLM(replies, ttft_s=ttft, tps=tps)
    events = []
    sess = CallSession(tts=tts, llm=llm, persona="me_chong", facts=FACTS, settings=s, on_event=events.append)
    sink = SimClockSink(sess.player)
    return sess, sink, events, llm


def wait(cond, timeout=10.0):
    t0 = time.perf_counter()
    while not cond():
        if time.perf_counter() - t0 > timeout:
            raise AssertionError("timeout")
        time.sleep(0.01)


def assert_sequential(sess):
    """Không bao giờ chồng tiếng: đoạn sau chỉ bắt đầu khi đoạn trước đã xong."""
    segs = sorted((s for lst in sess.player.by_reply.values() for s in lst if s.started_t),
                  key=lambda s: s.started_t)
    for a, b in pairwise(segs):
        assert a.ended_t is not None and b.started_t >= a.ended_t - 1e-3, (a.text, b.text)


def test_opening_text_and_audio_are_ready_before_the_call():
    sess, sink, _events, llm = make(["Alô, con à? Mẹ đây. Tháng này con tiêu 18 triệu. Con thấy sao?"])
    text = sess.prepare_opening()
    assert text.startswith("Alô, con à?")
    assert sess.opening and all(len(a) > 0 for _, a in sess.opening[1])   # audio đã sinh sẵn
    n_calls = len(llm.calls)
    t0 = time.perf_counter()
    sess.start()
    wait(lambda: sess.turns[0].t_first_out is not None)
    assert sess.turns[0].t_first_out - t0 < 0.15          # phát ngay, không chờ LLM
    assert len(llm.calls) == n_calls                       # không gọi LLM lúc bắt đầu gọi
    sink.close()


def test_interjection_keeps_audio_sequential_and_truncates_history():
    long_opening = ("Alô, con à? Mẹ đây. Tháng này con tiêu những 18 triệu đồng. "
                    "Chi tiêu linh hoạt bốn triệu rưỡi, toàn trà với sữa. Thế quỹ tiết kiệm đâu? "
                    "Mẹ hỏi thật đấy, con trả lời mẹ đi.")
    sess, sink, events, llm = make([long_opening, "Ơ hay, lý sự nhỉ. Để dành có 2 triệu thôi."], tps=400)
    sess.prepare_opening()
    sess.start()
    wait(lambda: sess.player.head() is not None and sess.player.head().started_t is not None)
    time.sleep(0.3)
    head_text = sess.player.head().text
    turn = sess.submit_text("Thì con kiếm được thì con tiêu, mẹ lo gì!")
    assert turn.interjected
    wait(lambda: len(sess.turns) == 2 and sess.turns[1].t_content_out is not None)
    wait(lambda: sess.active is None, timeout=20)
    assert_sequential(sess)
    # câu đang đọc được đọc HẾT; câu chưa đọc bị bỏ; lịch sử chỉ có phần đã nói, đánh dấu bị ngắt
    opening_said = sess.turns[0].assistant_played
    assert opening_said.endswith(head_text) and "con trả lời mẹ đi" not in opening_said
    assistant_msgs = [m["content"] for m in sess.history if m["role"] == "assistant"]
    assert assistant_msgs[0].endswith(" —")
    assert [m["role"] for m in sess.history] == ["user", "assistant", "user", "assistant"]
    assert any(e["type"] == "turn.interrupted" for e in events)
    # LLM của lượt mới nhận ghi chú "chen ngang"
    assert "chen ngang" in llm.calls[-1][-1]["content"]
    sink.close()


def test_filler_plays_immediately_and_llm_does_not_repeat_it():
    sess, sink, _events, _llm = make(["Alô. Mẹ đây.", "Ôi giời ơi! Con tiêu 18 triệu."], ttft=0.6,
                                   fillers=True)
    sess.prepare_opening()
    sess.start()
    wait(lambda: sess.active is None)
    t0 = time.perf_counter()
    turn = sess.submit_text("Tháng này con tiêu thế nào?")
    wait(lambda: turn.t_first_out is not None)
    assert turn.filler and turn.t_first_out - t0 < 0.2       # câu đệm phát ngay
    wait(lambda: sess.active is None)
    assert_sequential(sess)
    if turn.filler == "Ôi giời ơi!":                          # LLM lặp lại câu đệm → bị bỏ phần lặp
        assert sess.tts.spoken.count("Ôi giời ơi!") == 1
    sink.close()


@pytest.mark.parametrize("policy", ["hard"])
def test_hard_policy_stops_immediately(policy):
    sess, sink, _events, _llm = make(["Alô, con à? Mẹ đây. " + "Câu rất dài nữa đây. " * 6, "Ừ."])
    object.__setattr__(sess.s, "interjection_policy", policy)
    sess.prepare_opening()
    sess.start()
    wait(lambda: sess.turns[0].t_first_out is not None)
    sess._yield_active(hard=True)
    assert not sess.player.audible()
    assert sess.history[-1]["content"].endswith(" —")
    sink.close()


def test_dropped_sentence_releases_tts_instead_of_finishing_it():
    """Nhường lượt: câu chưa đọc bị bỏ phải dừng sinh TTS ngay (không giữ GPU cho câu mới)."""
    s = Settings(llm_provider="deepseek", llm_api_key="x", fillers=False)
    tts = FakeTTS(ms_per_char=40, delay_s=0.04)              # sinh nhanh ~2× thời gian thực
    second = "Câu thứ hai này rất dài để TTS còn đang sinh dở khi người dùng chen vào nói."
    llm = ScriptedLLM(["Alô. Mẹ đây.", "Câu thứ nhất đủ dài để còn đang phát một lúc nữa nhé con. "
                       + second + " Câu ba.", "Ừ."], ttft_s=0.01, tps=1000)
    sess = CallSession(tts=tts, llm=llm, persona="me_chong", facts=FACTS, settings=s)
    sink = SimClockSink(sess.player)
    sess.prepare_opening()
    sess.start()
    wait(lambda: sess.active is None)
    sess.submit_text("Tháng này con tiêu thế nào?")
    wait(lambda: any(seg.text == second for lst in sess.player.by_reply.values() for seg in lst))
    time.sleep(0.15)                                          # câu 2 đang được sinh, câu 1 đang phát
    sess.submit_text("Thôi nói ngắn thôi.")
    seg2 = next(seg for lst in sess.player.by_reply.values() for seg in lst if seg.text == second)
    wait(lambda: seg2.closed)
    full = int(len(second) * 0.040 * tts.sample_rate)
    assert seg2.dropped and seg2.total < full / 2             # dừng sớm, không sinh hết câu đã bỏ
    sink.close()


def test_echo_filter_only_applies_while_bot_is_audible():
    sess, sink, _events, _llm = make(["Alô, con à? Mẹ đây. Tháng này con tiêu 18 triệu."])
    sess.prepare_opening()
    sess.start()
    wait(lambda: sess.player.audible())
    assert sess._is_echo("con tiêu 18 triệu")                # đang phát → vọng âm
    wait(lambda: sess.active is None)
    sess.player.last_audio_t -= 5                             # bot đã im từ lâu
    assert not sess._is_echo("con tiêu 18 triệu")            # người dùng nhắc lại lời bot → vẫn nhận
    sink.close()


def test_opening_falls_back_to_greeting_when_llm_fails():
    class BrokenLLM:
        def stream(self, *a, **k):
            raise ConnectionError("down")
            yield  # pragma: no cover

    s = Settings(llm_provider="deepseek", llm_api_key="x", fillers=False)
    sess = CallSession(tts=FakeTTS(), llm=BrokenLLM(), persona="thay_giang", facts=FACTS, settings=s)
    assert sess.prepare_opening() == "Con ơi, thầy đây."
