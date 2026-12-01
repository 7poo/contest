"""Phát audio TUẦN TỰ: một hàng đợi FIFO các đoạn (segment), đoạn trước xong mới tới đoạn sau.

Đảm bảo bot không bao giờ chồng tiếng: suy nghĩ (LLM/TTS) chạy song song, nhưng âm thanh ra chỉ
có một đường. Đoạn của một câu trả lời có thể bị GIỮ (soạn trước, chưa được phát) hoặc bị BỎ
(chưa bắt đầu phát) — đoạn đang phát luôn được phát trọn (trừ chính sách "hard").

Sink kéo audio bằng `pull(n)`: loa máy (sounddevice), WebSocket (gửi theo nhịp thời gian thực),
hoặc đồng hồ mô phỏng.
"""
from __future__ import annotations

import collections
import threading
import time
from collections.abc import Callable

import numpy as np


class Segment:
    def __init__(self, reply_id: int, sid: int, text: str, kind: str):
        self.reply_id, self.sid, self.text, self.kind = reply_id, sid, text, kind
        self.chunks: collections.deque[np.ndarray] = collections.deque()
        self.pos = 0                 # vị trí trong chunk đầu
        self.total = 0               # tổng mẫu đã nhận
        self.played = 0
        self.closed = False
        self.dropped = False
        self.started_t: float | None = None
        self.ended_t: float | None = None

    def append(self, audio: np.ndarray):
        if len(audio):
            self.chunks.append(audio.astype(np.float32))
            self.total += len(audio)

    def close(self):
        """Đã nhận đủ audio của đoạn (TTS xong câu)."""
        self.closed = True

    def replace(self, audio: np.ndarray):
        """Đổi audio (chỉ khi chưa phát) — dùng để thay câu đệm vừa với khoảng trống."""
        self.chunks.clear()
        self.pos, self.total = 0, 0
        self.append(audio)

    @property
    def finished(self) -> bool:
        return self.closed and self.played >= self.total


class SequentialPlayer:
    def __init__(self, sample_rate: int):
        self.sr = sample_rate
        self.lock = threading.Lock()
        self.queue: collections.deque[Segment] = collections.deque()
        self.by_reply: dict[int, list[Segment]] = collections.defaultdict(list)
        self.held: set[int] = set()
        self.sid = 0
        self.last_audio_t = 0.0      # lần cuối có tiếng phát ra (dùng cho lọc vọng âm)
        self.on_start: Callable[[Segment], None] | None = None

    # ── phía sinh ───────────────────────────────────────────────────────────
    def open(self, reply_id: int, text: str, kind: str = "speech") -> Segment:
        with self.lock:
            self.sid += 1
            seg = Segment(reply_id, self.sid, text, kind)
            self.queue.append(seg)
            self.by_reply[reply_id].append(seg)
            return seg

    def hold(self, reply_id: int):
        with self.lock:
            self.held.add(reply_id)

    def release(self, reply_id: int):
        with self.lock:
            self.held.discard(reply_id)

    def drop_unstarted(self, reply_id: int) -> int:
        """Bỏ mọi đoạn CHƯA phát của một câu trả lời (đoạn đang phát vẫn phát trọn)."""
        with self.lock:
            n = 0
            for seg in list(self.queue):
                if seg.reply_id == reply_id and seg.started_t is None:
                    seg.dropped = True
                    self.queue.remove(seg)
                    n += 1
            return n

    def flush(self, reply_id: int | None = None) -> float:
        """Chính sách hard: im ngay (chỉ các đoạn của `reply_id` nếu có). Trả về thời điểm im."""
        with self.lock:
            for seg in list(self.queue):
                if reply_id is None or seg.reply_id == reply_id:
                    seg.dropped = seg.started_t is None
                    seg.closed = True
                    self.queue.remove(seg)
        return time.perf_counter()

    # ── phía phát ───────────────────────────────────────────────────────────
    def pull(self, n: int, latency: float = 0.0) -> tuple[np.ndarray, int]:
        out = np.zeros(n, np.float32)
        filled = 0
        started: list[Segment] = []
        with self.lock:
            while filled < n and self.queue:
                seg = self.queue[0]
                if seg.reply_id in self.held:
                    break
                if not seg.chunks:
                    if seg.closed:          # xong đoạn → sang đoạn sau
                        seg.ended_t = time.perf_counter() + latency + filled / self.sr
                        self.queue.popleft()
                        continue
                    break                   # đoạn đang sinh chưa kịp có audio (thiếu dữ liệu)
                a = seg.chunks[0]
                take = min(n - filled, len(a) - seg.pos)
                if seg.started_t is None:
                    seg.started_t = time.perf_counter() + latency + filled / self.sr
                    started.append(seg)
                out[filled:filled + take] = a[seg.pos:seg.pos + take]
                filled += take
                seg.pos += take
                seg.played += take
                if seg.pos >= len(a):
                    seg.chunks.popleft()
                    seg.pos = 0
        if filled:
            self.last_audio_t = time.perf_counter() + latency + filled / self.sr
        if self.on_start:
            for seg in started:
                self.on_start(seg)
        return out, filled

    # ── truy vấn ────────────────────────────────────────────────────────────
    def head(self) -> Segment | None:
        with self.lock:
            return self.queue[0] if self.queue else None

    def pending(self, reply_id: int) -> bool:
        with self.lock:
            return any(s.reply_id == reply_id for s in self.queue)

    def audible(self) -> bool:
        """Có tiếng đang/sắp phát (không tính đoạn đang bị giữ)."""
        with self.lock:
            return any(s.reply_id not in self.held for s in self.queue)

    def played_text(self, reply_id: int, include_head: bool = False) -> str:
        """Phần đã phát của câu trả lời; include_head: tính trọn đoạn đang phát (sẽ phát hết)."""
        parts = []
        with self.lock:
            head = self.queue[0] if self.queue else None
            for seg in self.by_reply.get(reply_id, []):
                if seg.kind == "silence" or (seg.started_t is None):
                    continue
                if seg.finished or (include_head and seg is head) or seg.played >= seg.total > 0:
                    parts.append(seg.text)
                else:
                    words = seg.text.split()
                    k = max(1, round(len(words) * seg.played / max(seg.total, 1)))
                    parts.append(" ".join(words[:k]))
        return " ".join(p for p in parts if p)


class SimClockSink:
    """Phát 'ảo' theo thời gian thực (benchmark/test không cần loa)."""

    def __init__(self, player: SequentialPlayer, block_s: float = 0.02):
        self.player, self.block = player, int(block_s * player.sr)
        self.stop_ev = threading.Event()
        self.timeline: list[tuple[float, int, int]] = []   # (t, reply_id, sid) khi bắt đầu đoạn
        prev = player.on_start

        def on_start(seg):
            self.timeline.append((seg.started_t, seg.reply_id, seg.sid))
            if prev:
                prev(seg)
        player.on_start = on_start
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        dt = self.block / self.player.sr
        nxt = time.perf_counter()
        while not self.stop_ev.is_set():
            self.player.pull(self.block)
            nxt += dt
            time.sleep(max(0.0, nxt - time.perf_counter()))

    def close(self):
        self.stop_ev.set()


class LocalSpeakerSink:
    """Loa của máy (sounddevice) — dùng cho CLI local."""

    def __init__(self, player: SequentialPlayer, block: int = 960):
        import sounddevice as sd
        self.player = player
        self.stream = sd.OutputStream(samplerate=player.sr, channels=1, dtype="float32", blocksize=block,
                                      latency="low", callback=self._cb)
        self.stream.start()

    def _cb(self, outdata, frames, t, status):
        outdata[:, 0] = self.player.pull(frames, latency=self.stream.latency)[0]

    def close(self):
        self.stream.stop()
        self.stream.close()


class PacedSender:
    """Gửi PCM16 theo nhịp thời gian thực, đi trước tối đa `lead_s` (client phát nối tiếp các khối).

    Chỉ gửi khi có tiếng; resample liên tục 48k → out_sr bằng soxr.ResampleStream.
    """

    def __init__(self, player: SequentialPlayer, send: Callable[[bytes], None], out_sr: int = 24_000,
                 block_s: float = 0.04, lead_s: float = 0.25):
        self.player, self.send, self.out_sr = player, send, out_sr
        self.block, self.lead = int(block_s * player.sr), lead_s
        self.rs = None
        if out_sr != player.sr:
            import soxr
            self.rs = soxr.ResampleStream(player.sr, out_sr, 1, dtype="float32")
        self.play_end = 0.0          # ước lượng lúc client phát hết phần đã gửi
        self.stop_ev = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        while not self.stop_ev.is_set():
            now = time.perf_counter()
            if self.play_end - now > self.lead:
                time.sleep(0.01)
                continue
            latency = max(0.0, self.play_end - now)
            audio, filled = self.player.pull(self.block, latency=latency)
            if not filled:
                time.sleep(0.01)
                continue
            x = audio[:filled]
            if self.rs is not None:
                x = self.rs.resample_chunk(x)
            pcm = (np.clip(x, -1, 1) * 32767).astype("<i2").tobytes()
            self.play_end = max(now, self.play_end) + filled / self.player.sr
            try:
                self.send(pcm)
            except (OSError, RuntimeError):     # client ngắt kết nối
                self.stop_ev.set()

    def close(self):
        self.stop_ev.set()
