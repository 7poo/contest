"""API cuộc gọi (FastAPI) — chạy độc lập, mount vào API chính sau này chỉ bằng `include_router`.

    uvicorn voice_call.server:app --host 127.0.0.1 --port 8020

HTTP
  GET    /voice-call/health
  GET    /voice-call/personas
  POST   /voice-call/sessions            {persona, profile_id, do_cay} → soạn SẴN lời mở đầu (text +
                                          audio) rồi trả {session_id, opening_text, ...}
  DELETE /voice-call/sessions/{id}
WebSocket /voice-call/sessions/{id}/stream
  client → server: binary = PCM16LE mono 16 kHz (mic, nên bật echoCancellation của trình duyệt);
                   text JSON {"type":"user_text","text":...} | {"type":"hangup"}
  server → client: binary = PCM16LE mono `sample_rate` (phát NỐI TIẾP theo thứ tự nhận);
                   text JSON sự kiện: assistant.text, transcript.final, turn.started,
                   turn.interrupted, transcript.ignored, metrics, error
Tên sự kiện khớp NormalizedVoiceEvent của web (`turn.started`, `turn.interrupted`, `transcript.final`).

Chưa có xác thực: chỉ bind 127.0.0.1. Khi tích hợp: kiểm bearer của API chính, lấy facts theo
session/snapshot qua typed tools (xem docs/voice-call.md § Tích hợp).
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import queue
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any

import numpy as np
from fastapi import APIRouter, FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from .audio_out import PacedSender
from .config import Settings
from .conversation import CallSession
from .personas import PERSONAS


@dataclass
class Components:
    settings: Settings
    tts: Any
    llm: Any
    facts: Any                      # FactsProvider
    profiles: list[str]
    stt: Any = None
    vad_factory: Any = None         # () -> Vad (mỗi phiên một VAD)
    highpass_factory: Any = None


def load_components(settings: Settings | None = None) -> Components:
    """Nạp model thật: VieNeu (GPU/CPU), Zipformer-vi + Silero (CPU), LLM DeepSeek/OpenAI."""
    from .facts import SeedFactsProvider
    from .llm import make_llm
    from .stt import HighPass, Vad, ZipformerSTT
    from .tts import VieneuTTS
    s = settings or Settings()
    llm = make_llm(s)
    llm.warm()
    return Components(
        settings=s, tts=VieneuTTS(s.tts_engine, s.tts_threads), llm=llm, facts=SeedFactsProvider(),
        profiles=SeedFactsProvider.profiles(), stt=ZipformerSTT(s.zipformer_dir, s.stt_threads),
        vad_factory=lambda: Vad(s.vad_model, min_silence=s.soft_silence_s), highpass_factory=HighPass,
    )


class SessionRequest(BaseModel):
    persona: str = "me_chong"
    profile_id: str = "standard"
    do_cay: int = Field(3, ge=1, le=5)


MAX_AUDIO_MSG = 64 * 1024     # ~2 s PCM16 16 kHz mỗi tin nhắn
MAX_TEXT_MSG = 4 * 1024


def build_router(get_components) -> APIRouter:
    router = APIRouter(prefix="/voice-call")
    sessions: dict[str, CallSession] = {}
    created: dict[str, float] = {}
    connected: set[str] = set()

    def purge_stale(ttl: float):
        """Phiên đã tạo nhưng không ai kết nối (client lỗi/đóng tab) không được chiếm chỗ mãi."""
        now = time.monotonic()
        for sid in [k for k, t in created.items() if k not in connected and now - t >= ttl]:
            s = sessions.pop(sid, None)
            created.pop(sid, None)
            if s:
                s.close()

    @router.get("/health")
    def health():
        c = get_components()
        return {"ok": True, "tts": getattr(c.tts, "engine", "?"), "llm": c.settings.llm_provider,
                "model": c.settings.llm_model, "sessions": len(sessions)}

    @router.get("/personas")
    def personas():
        return [{"key": p.key, "name": p.name, "greeting": p.greeting} for p in PERSONAS.values()]

    @router.post("/sessions")
    def create_session(req: SessionRequest):
        c = get_components()
        if req.persona not in PERSONAS:
            raise HTTPException(422, "persona không hợp lệ")
        if req.profile_id not in c.profiles:
            raise HTTPException(422, "profile_id không hợp lệ")
        purge_stale(c.settings.session_ttl_s)
        if len(sessions) >= c.settings.max_sessions:
            raise HTTPException(429, "đang có quá nhiều cuộc gọi")
        session = CallSession(tts=c.tts, llm=c.llm, stt=c.stt,
                              vad=c.vad_factory() if c.vad_factory else None,
                              persona=req.persona, facts=c.facts.facts(req.profile_id),
                              settings=c.settings, do_cay=req.do_cay)
        opening = session.prepare_opening()          # text + audio sẵn TRƯỚC khi gọi
        sid = uuid.uuid4().hex
        sessions[sid] = session
        created[sid] = time.monotonic()
        return {"session_id": sid, "persona": req.persona, "voice": session.voice,
                "opening_text": opening, "sample_rate": c.settings.out_sample_rate,
                "mic_sample_rate": 16_000, "audio_format": "pcm_s16le"}

    @router.delete("/sessions/{sid}")
    def end_session(sid: str):
        s = sessions.pop(sid, None)
        created.pop(sid, None)
        connected.discard(sid)
        if s:
            s.close()
        return {"ok": s is not None}

    @router.websocket("/sessions/{sid}/stream")
    async def stream(ws: WebSocket, sid: str):
        c = get_components()
        session = sessions.get(sid)
        if session is None or sid in connected:
            await ws.close(code=4404)
            return
        connected.add(sid)
        await ws.accept()
        out: queue.Queue = queue.Queue()             # sự kiện + audio chung một hàng → giữ thứ tự
        session.on_event = lambda e: out.put(("json", e))
        sender = PacedSender(session.player, lambda b: out.put(("bytes", b)), c.settings.out_sample_rate)
        hp = c.highpass_factory() if c.highpass_factory else None
        stop = threading.Event()
        session.start()

        async def pump_out():
            while not stop.is_set():
                try:
                    kind, item = await asyncio.to_thread(out.get, True, 0.1)
                except queue.Empty:
                    continue
                if kind == "bytes":
                    await ws.send_bytes(item)
                else:
                    await ws.send_text(json.dumps(item, ensure_ascii=False))

        async def pump_in():
            while True:
                msg = await ws.receive()
                if msg.get("type") == "websocket.disconnect":
                    return
                if msg.get("bytes"):
                    if len(msg["bytes"]) > MAX_AUDIO_MSG:
                        continue
                    pcm = np.frombuffer(msg["bytes"], dtype="<i2").astype(np.float32) / 32768.0
                    frame = hp(pcm) if hp else pcm
                    await asyncio.to_thread(session.feed_audio, frame)
                elif msg.get("text"):
                    if len(msg["text"]) > MAX_TEXT_MSG:
                        continue
                    try:
                        data = json.loads(msg["text"])
                    except json.JSONDecodeError:
                        continue
                    if data.get("type") == "user_text":
                        await asyncio.to_thread(session.submit_text, str(data.get("text", "")))
                    elif data.get("type") == "hangup":
                        return

        out_task = asyncio.create_task(pump_out())
        try:
            await pump_in()
        except WebSocketDisconnect:
            pass
        finally:
            stop.set()
            sender.close()
            session.close()
            sessions.pop(sid, None)
            created.pop(sid, None)
            connected.discard(sid)
            out_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await out_task

    return router


def create_app(components: Components | None = None) -> FastAPI:
    holder: dict[str, Components] = {}

    def get_components() -> Components:
        if "c" not in holder:
            holder["c"] = components or load_components()
        return holder["c"]

    app = FastAPI(title="FinTwin voice call", version="0.1.0")
    app.include_router(build_router(get_components))
    return app


def _lazy_app() -> FastAPI:
    from pathlib import Path

    from .config import load_dotenv
    load_dotenv(Path(__file__).resolve().parents[3] / ".env")   # .env gốc của contest (đã gitignore)
    return create_app()


def __getattr__(name: str):
    if name == "app":          # `uvicorn voice_call.server:app` — chỉ nạp model khi thật sự chạy
        return _lazy_app()
    raise AttributeError(name)
