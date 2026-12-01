"""Một cuộc gọi hội thoại 2 chiều theo vai.

Luồng (xem docs/voice-call.md):
1. `prepare_opening()` — TRƯỚC khi gọi: LLM viết sẵn lời mở đầu, TTS sinh sẵn audio. Khi gọi
   (`start()`), lời mở đầu phát ngay, text đã có để hiển thị.
2. Nghe: VAD báo "có thể xong" sau `soft` giây im lặng → STT → LLM + TTS soạn TRƯỚC nhưng GIỮ.
   Đủ `hard` giây (mặc định 1 s) im lặng → chốt lượt → phát. Nói tiếp trước khi chốt → hủy bản soạn,
   ghép câu, soạn lại.
3. Người dùng chen khi bot đang nói (chính sách `graceful`, mặc định): xử lý câu mới SONG SONG,
   nhưng âm thanh NỐI TIẾP — câu bot đang đọc được đọc hết, các câu chưa đọc bị bỏ, rồi câu trả lời
   mới nối vào. Lịch sử chỉ giữ phần thực sự được nói.
4. Còn khoảng trống chờ LLM → chèn câu đệm ngắn theo vai, vừa với khoảng trống; nếu nội dung đã
   soạn xong thì bỏ câu đệm.
"""
from __future__ import annotations

import contextlib
import queue
import random
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np

from .audio_out import SequentialPlayer
from .llm import CancelToken, StreamStats
from .personas import BACKCHANNEL, PERSONAS, classify
from .prompts import opening_message, pick_spice, system_prompt, user_message
from .text import SentenceChunker, norm, similar, split_sentences

_FILLER_CACHE: dict[tuple, np.ndarray] = {}


@dataclass
class TurnLog:
    idx: int
    kind: str                       # opening | speech | text
    user_text: str = ""
    interjected: bool = False
    spice: str | None = None
    filler: str = ""
    t_user_end: float | None = None
    t_soft: float | None = None
    t_stt: float | None = None
    t_commit: float | None = None
    t_llm_req: float | None = None
    llm_ttft_ms: float | None = None
    t_first_sentence: float | None = None
    t_first_audio_gen: float | None = None
    t_first_out: float | None = None
    t_content_out: float | None = None
    assistant_text: str = ""
    assistant_played: str = ""
    yielded: bool = False
    extra: dict = field(default_factory=dict)

    def _ms(self, a, b):
        x, y = getattr(self, a), getattr(self, b)
        return round((y - x) * 1000) if x is not None and y is not None else None

    def summary(self) -> dict:
        return {
            "turn": self.idx, "kind": self.kind, "interjected": self.interjected, "filler": self.filler,
            "spice": self.spice, "yielded": self.yielded,
            "wait_ms": self._ms("t_user_end", "t_commit"),
            "stt_ms": self._ms("t_soft", "t_stt"),
            "llm_ttft_ms": round(self.llm_ttft_ms) if self.llm_ttft_ms else None,
            "first_sentence_ms": self._ms("t_llm_req", "t_first_sentence"),
            "tts_ttfa_ms": self._ms("t_first_sentence", "t_first_audio_gen"),
            "first_audio_ms": self._ms("t_user_end", "t_first_out"),
            "content_ms": self._ms("t_user_end", "t_content_out"),
        }


class Reply:
    _ids = 0

    def __init__(self, turn: TurnLog, held: bool):
        Reply._ids += 1
        self.id = Reply._ids
        self.turn = turn
        self.held = held
        self.llm_cancel = CancelToken()
        self.tts_cancel = CancelToken()      # dừng hẳn (abort / hard)
        self.stop_after_sid: int | None = None   # graceful: đọc hết đoạn này rồi dừng
        self.filler_seg = None
        self.hist_idx = 0
        self.history_done = False
        self.finished = threading.Event()
        self.text = ""


class CallSession:
    def __init__(self, *, tts, llm, persona: str, facts: dict, settings, stt=None, vad=None,
                 do_cay: int = 3, on_event: Callable[[dict], None] | None = None,
                 rng: random.Random | None = None):
        self.tts, self.llm, self.stt, self.vad, self.s = tts, llm, stt, vad, settings
        self.persona, self.facts = persona, facts
        self.voice = tts.voice_for(PERSONAS[persona].voices)
        self.system = system_prompt(persona, facts, do_cay)
        self.player = SequentialPlayer(tts.sample_rate)
        self.player.on_start = self._on_segment_start
        self.on_event = on_event or (lambda e: None)
        self.rng = rng or random.Random()
        self.history: list[dict] = []
        self.turns: list[TurnLog] = []
        self.active: Reply | None = None       # câu trả lời đang sinh/đang phát
        self.replies: dict[int, Reply] = {}
        self.lock = threading.RLock()
        self.gap_ema = 1.1                     # s: từ lúc STT xong tới khi có audio nội dung
        self.recent_fillers: list[str] = []
        self.opening: tuple[str, list[tuple[str, np.ndarray]]] | None = None
        # trạng thái nhận lượt
        self.t_speech_start: float | None = None
        self.pending: dict | None = None
        self.interjecting = False
        self.closed = False
        self.filler_audio: dict[str, np.ndarray] = {}
        if settings.fillers:     # sinh 1 lần cho mỗi (giọng, câu), dùng lại giữa các cuộc gọi
            for group in PERSONAS[persona].fillers.values():
                for t in group:
                    key = (id(tts), self.voice, t)
                    if key not in _FILLER_CACHE:
                        _FILLER_CACHE[key] = tts.render(t, self.voice)
                    self.filler_audio[t] = _FILLER_CACHE[key]

    # ── 1. Mở đầu soạn sẵn ──────────────────────────────────────────────────
    def prepare_opening(self) -> str:
        """Gọi TRƯỚC cuộc gọi: text + audio mở đầu sẵn sàng, `start()` phát ngay."""
        st = StreamStats()
        msgs = [{"role": "system", "content": self.system},
                {"role": "user", "content": opening_message(self.persona)}]
        try:
            text = "".join(self.llm.stream(msgs, st)).strip()
        except Exception as e:  # noqa: BLE001 — LLM lỗi vẫn phải nhấc máy được
            self.on_event({"type": "error", "turn": 0, "message": type(e).__name__})
            text = PERSONAS[self.persona].greeting
        sents = split_sentences(text) or [PERSONAS[self.persona].greeting]
        audio = list(zip(sents, self.tts.synth_many(sents, self.voice), strict=True))
        self.opening = (text, audio)
        self.opening_ttft_ms = st.ttft_ms
        return text

    def start(self) -> TurnLog:
        if self.opening is None:
            self.prepare_opening()
        text, audio = self.opening
        now = time.perf_counter()
        turn = TurnLog(0, "opening", t_user_end=now, t_commit=now, assistant_text=text)
        self.turns.append(turn)
        reply = Reply(turn, held=False)
        self.replies[reply.id] = reply
        reply.hist_idx = len(self.history)
        self.history.append({"role": "user", "content": "(nhấc máy)"})
        reply.text = text
        for s, a in audio:
            seg = self.player.open(reply.id, s)
            seg.append(a)
            seg.close()
        self.active = reply
        self.on_event({"type": "assistant.text", "turn": 0, "text": text, "final": True})
        self.on_event({"type": "turn.started", "turn": 0})
        threading.Thread(target=self._finish_when_played, args=(reply,), daemon=True).start()
        return turn

    # ── 2. Nhận âm thanh ────────────────────────────────────────────────────
    def feed_audio(self, frame16k: np.ndarray):
        """Gọi liên tục từ luồng nhận mic (khung ~32 ms, 16 kHz, đã lọc ù)."""
        if self.closed or self.vad is None:
            return
        for ev in self.vad.feed(frame16k):
            if ev.kind == "start":
                self.t_speech_start = ev.t
                if self.pending and self.pending.get("reply"):        # nói tiếp trước khi chốt
                    self._abort(self.pending["reply"])
                    self.pending["reply"] = None
            elif ev.kind == "end":
                self._on_soft_end(ev.audio, ev.t)
        now = time.perf_counter()
        # chính sách hard: im ngay khi người dùng nói đủ lâu
        if (self.s.interjection_policy == "hard" and self._bot_speaking() and self.vad.in_speech
                and self.t_speech_start and now - self.t_speech_start >= self.s.barge_gate_s):
            self._yield_active(hard=True)
        if self.pending and not self.vad.in_speech and now >= self.pending["deadline"]:
            self._commit()

    def submit_text(self, text: str) -> TurnLog | None:
        """Người dùng GÕ (không qua VAD/STT): như một lượt nói đã chốt."""
        text = text.strip()[:500]
        if not text:
            return None
        now = time.perf_counter()
        interjected = self._bot_active()
        if interjected:
            self._yield_active()
        turn = TurnLog(len(self.turns), "text", user_text=text, interjected=interjected, t_user_end=now,
                       t_soft=now, t_stt=now, t_commit=now)
        self.on_event({"type": "transcript.final", "turn": turn.idx, "text": text, "interjected": interjected})
        self._start_reply(turn, held=False)
        return turn

    def _on_soft_end(self, audio: np.ndarray, t_vad: float):
        if self.pending:                                    # ghép với đoạn trước (nói tiếp)
            audio = np.concatenate([self.pending["audio"], np.zeros(1600, np.float32), audio])
        t_user_end = t_vad - self.s.soft_silence_s
        text = self.stt.transcribe(audio)
        t_stt = time.perf_counter()
        # Bỏ: không nhận ra lời / tiếng đệm "ừ, dạ" / vọng âm giọng bot từ loa.
        if not text or text in BACKCHANNEL or self._is_echo(text):
            self.pending = None
            self.on_event({"type": "transcript.ignored", "reason": "empty" if not text else "noise"})
            return
        self.pending = {"audio": audio, "deadline": t_user_end + self.s.hard_silence_s, "reply": None}
        interjected = self._bot_active() or self.interjecting
        if interjected and self.active and not self.active.held:
            self.interjecting = True
            self._yield_active()                            # graceful: đọc hết câu đang đọc
        turn = TurnLog(len(self.turns), "speech", user_text=text, interjected=interjected,
                       t_user_end=t_user_end, t_soft=t_vad, t_stt=t_stt)
        turn.extra["transcript_t"] = t_stt
        self.pending["reply"] = self._start_reply(turn, held=True)

    def _commit(self):
        p, self.pending = self.pending, None
        self.interjecting = False
        reply: Reply | None = p.get("reply")
        if reply is None:
            return
        turn = reply.turn
        turn.t_commit = time.perf_counter()
        self.turns.append(turn)
        self.on_event({"type": "transcript.final", "turn": turn.idx, "text": turn.user_text,
                       "interjected": turn.interjected})
        self._fit_filler(reply)
        reply.held = False
        self.player.release(reply.id)

    # ── 3. Sinh câu trả lời (song song) ─────────────────────────────────────
    def _start_reply(self, turn: TurnLog, held: bool) -> Reply:
        reply = Reply(turn, held)
        self.replies[reply.id] = reply
        with self.lock:
            reply.hist_idx = len(self.history)
            kind = classify(turn.user_text, turn.interjected, first_turn=len(self.history) <= 2)
            turn.spice = pick_spice(self.rng, p_none=0.6)
            filler = self._pick_filler(kind) if self.s.fillers else None
            content = user_message(turn.user_text, interjected=turn.interjected,
                                   opened_with=filler[0] if filler else None, spice=turn.spice)
            msgs = [{"role": "system", "content": self.system}, *self.history,
                    {"role": "user", "content": content}]
            self.history.append({"role": "user", "content": turn.user_text})
            if held:
                self.player.hold(reply.id)
            elif turn not in self.turns:
                self.turns.append(turn)
            if filler:
                turn.filler = filler[0]
                reply.filler_seg = self.player.open(reply.id, filler[0], "filler")
                reply.filler_seg.append(filler[1])
                reply.filler_seg.close()
            turn.extra["filler_kind"] = kind
            self.active = reply
        threading.Thread(target=self._generate, args=(reply, msgs), daemon=True).start()
        return reply

    def _generate(self, reply: Reply, msgs: list[dict]):
        turn, st = reply.turn, StreamStats()
        sentences: queue.Queue = queue.Queue()

        def speak():
            while (s := sentences.get()) is not None:
                if reply.tts_cancel.cancelled:
                    break
                seg = self.player.open(reply.id, s)
                if reply.stop_after_sid is not None and seg.sid > reply.stop_after_sid:
                    seg.closed = True
                    self.player.drop_unstarted(reply.id)
                    break
                with contextlib.closing(self.tts.stream(s, self.voice, cancel=reply.tts_cancel)) as gen:
                    for ch in gen:
                        if seg.dropped:        # câu đã bị bỏ khi nhường lượt → nhả GPU ngay
                            break
                        if turn.t_first_audio_gen is None:
                            turn.t_first_audio_gen = time.perf_counter()
                        seg.append(ch)
                seg.close()

        sp = threading.Thread(target=speak, daemon=True)
        sp.start()
        turn.t_llm_req = time.perf_counter()
        chunker, first = SentenceChunker(max_chars=90), True   # câu ngắn → chen ngang chờ ít
        f = norm(turn.filler) if turn.filler else ""
        try:
            for tok in self.llm.stream(msgs, st, reply.llm_cancel):
                for s in chunker.feed(tok):
                    if first and f and norm(s).startswith(f):       # LLM lặp lại câu đệm → bỏ phần lặp
                        s = " ".join(s.split()[len(f.split()):]).lstrip(" ,.!?…")
                    first = False
                    if s:
                        turn.t_first_sentence = turn.t_first_sentence or time.perf_counter()
                        sentences.put(s)
            if not reply.llm_cancel.cancelled:
                for s in chunker.flush():
                    turn.t_first_sentence = turn.t_first_sentence or time.perf_counter()
                    sentences.put(s)
        except Exception as e:  # noqa: BLE001 — mạng/provider lỗi: nói câu an toàn, không bịa số
            self.on_event({"type": "error", "turn": turn.idx, "message": type(e).__name__})
            if not reply.llm_cancel.cancelled:
                sentences.put("Xin lỗi, đường truyền đang chập chờn, con nói lại giúp mẹ nhé."
                              if self.persona.startswith("me") else "Xin lỗi, mạng đang chập chờn, "
                              "anh chị nói lại giúp nhé.")
        sentences.put(None)
        turn.llm_ttft_ms = st.ttft_ms
        reply.text = st.text.strip()
        turn.assistant_text = reply.text
        sp.join()
        if turn.t_first_audio_gen and turn.t_stt:
            self.gap_ema = 0.7 * self.gap_ema + 0.3 * (turn.t_first_audio_gen - turn.t_stt)
        if not reply.tts_cancel.cancelled:
            self.on_event({"type": "assistant.text", "turn": turn.idx, "text": reply.text, "final": True})
        self._finish_when_played(reply)

    def _finish_when_played(self, reply: Reply):
        while (reply.held or self.player.pending(reply.id)) and not reply.tts_cancel.cancelled:
            time.sleep(0.02)
        turn = reply.turn
        with self.lock:
            if not reply.tts_cancel.cancelled and not reply.history_done:
                said = self.player.played_text(reply.id) or reply.text
                turn.assistant_played = said
                self.history.append({"role": "assistant", "content": said})
                reply.history_done = True
            if self.active is reply:
                self.active = None
        reply.finished.set()
        if not reply.tts_cancel.cancelled or reply.turn.yielded:
            self.on_event({"type": "metrics", **turn.summary()})

    # ── chen ngang / hủy ───────────────────────────────────────────────────
    def _yield_active(self, hard: bool = False):
        """Bot đang nói thì nhường lượt. graceful: đọc hết đoạn đang đọc; hard: im ngay."""
        with self.lock:
            reply = self.active
            if reply is None or reply.held or reply.turn.yielded:
                return
            reply.turn.yielded = True
            reply.llm_cancel.cancel()
            head = self.player.head()
            if hard:
                reply.tts_cancel.cancel()
                self.player.flush(reply.id)
                said = self.player.played_text(reply.id)
            else:
                keep = head.sid if head is not None and head.reply_id == reply.id else 0
                reply.stop_after_sid = keep
                self.player.drop_unstarted(reply.id)
                said = self.player.played_text(reply.id, include_head=True)
            reply.turn.assistant_played = said
            if said and not reply.history_done:
                self.history.insert(reply.hist_idx + 1, {"role": "assistant", "content": said + " —"})
            reply.history_done = True
            self.on_event({"type": "turn.interrupted", "turn": reply.turn.idx, "played_text": said})

    def _abort(self, reply: Reply):
        """Bản soạn trước bị hủy (người dùng nói tiếp): bỏ audio, trả lịch sử về như cũ."""
        with self.lock:
            reply.llm_cancel.cancel()
            reply.tts_cancel.cancel()
            self.player.drop_unstarted(reply.id)
            self.player.release(reply.id)
            del self.history[reply.hist_idx:]
            if self.active is reply:
                self.active = None

    # ── câu đệm ─────────────────────────────────────────────────────────────
    def _dur(self, t: str) -> float:
        return len(self.filler_audio[t]) / self.tts.sample_rate

    def _pick_filler(self, kind: str, limit: float | None = None) -> tuple[str, np.ndarray] | None:
        group = PERSONAS[self.persona].fillers.get(kind) or ()
        group = [t for t in group if t in self.filler_audio]
        if not group:
            return None
        limit = max(0.45, self.gap_ema - 0.05) if limit is None else limit
        fit = [t for t in group if self._dur(t) <= limit] or [min(group, key=self._dur)]
        pool = [t for t in fit if t not in self.recent_fillers] or fit
        t = self.rng.choice(pool)
        self.recent_fillers = (self.recent_fillers + [t])[-4:]
        return t, self.filler_audio[t]

    def _fit_filler(self, reply: Reply):
        """Lúc chốt lượt: câu đệm chỉ để lấp CHỖ TRỐNG còn lại (hoặc bỏ nếu nội dung đã sẵn)."""
        seg, turn = reply.filler_seg, reply.turn
        if seg is None or seg.started_t is not None:
            return
        segs = [s for s in self.player.by_reply[reply.id] if s is not seg]
        ready = any(s.total > 0 for s in segs)
        remaining = (turn.t_stt or 0) + self.gap_ema - time.perf_counter()
        group = [t for t in PERSONAS[self.persona].fillers.get(turn.extra.get("filler_kind"), ())
                 if t in self.filler_audio]
        shortest = min((self._dur(t) for t in group), default=9.9)
        if ready or remaining < 0.3 or shortest > remaining + 0.25:
            with self.player.lock:
                if seg in self.player.queue:
                    self.player.queue.remove(seg)
                seg.dropped = True
            turn.extra["filler_skipped"] = turn.filler
            turn.filler = ""
            reply.filler_seg = None
        else:
            new = self._pick_filler(turn.extra.get("filler_kind", "open"), limit=remaining)
            if new:
                seg.text, turn.filler = new[0], new[0]
                seg.replace(new[1])

    # ── tiện ích ───────────────────────────────────────────────────────────
    def _on_segment_start(self, seg):
        """Gắn mốc 'nghe tiếng đầu' / 'nghe nội dung' cho lượt sở hữu đoạn vừa phát."""
        reply = self.replies.get(seg.reply_id)
        if reply is None or seg.started_t is None:
            return
        turn = reply.turn
        if turn.t_first_out is None:
            turn.t_first_out = seg.started_t
            self.on_event({"type": "turn.started", "turn": turn.idx})
        if seg.kind != "filler" and turn.t_content_out is None:
            turn.t_content_out = seg.started_t

    def _bot_active(self) -> bool:
        r = self.active
        return r is not None and not r.held and not r.finished.is_set()

    def _bot_speaking(self) -> bool:
        return self._bot_active() and self.player.audible()

    def _is_echo(self, text: str) -> bool:
        """Micro thu lại chính giọng bot (loa ngoài): transcript giống câu bot vừa phát → bỏ qua.

        Chỉ xét khi bot đang phát hoặc vừa dứt lời < 1,2 s; ngoài lúc đó người dùng có nhắc lại
        lời bot ("con tiêu 18 triệu?") thì vẫn là câu của người dùng.
        """
        if len(norm(text).split()) < 2:
            return False
        if not self.player.audible() and time.perf_counter() - self.player.last_audio_t > 1.2:
            return False
        recent = [m["content"] for m in self.history[-2:] if m["role"] == "assistant"]
        if self.active:
            recent.append(self.active.text)
            recent += [s.text for s in self.player.by_reply.get(self.active.id, []) if s.started_t]
        return any(similar(text, r) >= 0.6 or norm(text) in norm(r) for r in recent if r)

    def close(self):
        self.closed = True
        r = self.active
        if r:
            r.llm_cancel.cancel()
            r.tts_cancel.cancel()
        self.player.flush()
