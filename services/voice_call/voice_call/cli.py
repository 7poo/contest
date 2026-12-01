"""Gọi thử bằng mic + loa của máy (local, không cần trình duyệt).

    python -m voice_call.cli --persona me_chong --profile standard [--speakers]

--speakers: dùng loa ngoài → bỏ qua mic khi bot đang phát (tránh vọng âm). Đeo tai nghe thì bỏ cờ
này để chen ngang được.
"""
from __future__ import annotations

import argparse
import queue
import time
from pathlib import Path

from .audio_out import LocalSpeakerSink
from .config import Settings, load_dotenv
from .conversation import CallSession


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--persona", default="me_chong")
    ap.add_argument("--profile", default="standard")
    ap.add_argument("--speakers", action="store_true")
    a = ap.parse_args()
    load_dotenv(Path(__file__).resolve().parents[3] / ".env")

    import sounddevice as sd

    from .server import load_components
    c = load_components(Settings())
    sess = CallSession(tts=c.tts, llm=c.llm, stt=c.stt, vad=c.vad_factory(), persona=a.persona,
                       facts=c.facts.facts(a.profile), settings=c.settings,
                       on_event=lambda e: print("  ", e))
    t = time.perf_counter()
    print("📝 lời mở đầu (soạn sẵn):", sess.prepare_opening(), f"({time.perf_counter() - t:.1f}s)")
    sink = LocalSpeakerSink(sess.player)
    hp = c.highpass_factory()
    q: queue.Queue = queue.Queue()
    mic = sd.InputStream(samplerate=16_000, channels=1, dtype="float32", blocksize=512,
                         callback=lambda d, f, ti, st: q.put(d[:, 0].copy()))
    mic.start()
    sess.start()
    mute_until = 0.0
    print("🎙️ Đang gọi — nói đi (Ctrl+C để cúp máy)")
    try:
        while True:
            frame = hp(q.get())
            if a.speakers:
                if sess.player.audible():
                    mute_until = time.perf_counter() + 0.4
                if time.perf_counter() < mute_until:
                    continue
            sess.feed_audio(frame)
    except KeyboardInterrupt:
        pass
    finally:
        mic.stop()
        sess.close()
        sink.close()
        for turn in sess.turns:
            print(turn.summary())


if __name__ == "__main__":
    main()
