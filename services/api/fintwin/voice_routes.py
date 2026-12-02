"""Authenticated bridge to the private audio worker. No audio is persisted."""

from __future__ import annotations

import json
import os
import re
import threading
from collections import OrderedDict
from dataclasses import dataclass
from http.client import HTTPException as HttpTransportError
from time import monotonic
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request as AppRequest
from starlette.responses import StreamingResponse

MAX_PCM_BYTES = 30 * 16_000 * 2
MAX_SPEECH_CHARS = 2_000
PCM_MIME = "application/octet-stream"
# Text answers group VND as 18,000,000; the worker's speech normalizer reads a comma as a decimal mark
# and rejects the sentence, which left the reply silent.
_COMMA_GROUPED_VND = re.compile(r"(?<![\w.,])[0-9]{1,3}(?:,[0-9]{3})+(?=[  ]*(?:VND|VNĐ|đồng|đ|₫)(?!\w))")


def spoken_text(text: str) -> str:
    """The answer as the worker can read it. The chat text itself is not changed."""
    return _COMMA_GROUPED_VND.sub(lambda match: match[0].replace(",", "."), text)


@dataclass(frozen=True)
class SpeechTurn:
    turn_id: int
    snapshot_id: str
    version: int
    text: str
    expires_at: float


class SpeechTurns:
    """Bounded buffer for the latest successful turn from each authenticated session."""

    def __init__(self, capacity: int = 256, ttl_s: float = 120):
        self._capacity = capacity
        self._ttl_s = ttl_s
        self._lock = threading.Lock()
        self._records: OrderedDict[str, SpeechTurn] = OrderedDict()

    def remember(self, result: dict, version: int) -> None:
        with self._lock:
            session_id = result["session_id"]
            current = self._records.get(session_id)
            if current and result["turn_id"] <= current.turn_id:
                return
            text = result["assistant_text"].strip()
            # Refuse an oversized response rather than cut a number or condition.
            if len(text) > MAX_SPEECH_CHARS:
                text = ""
            self._records[session_id] = SpeechTurn(
                result["turn_id"], result["snapshot_id"], version, text, monotonic() + self._ttl_s
            )
            self._records.move_to_end(session_id)
            while len(self._records) > self._capacity:
                self._records.popitem(last=False)

    def require(self, session, turn_id: int, snapshot_id: str) -> str:
        if session.current_snapshot_id != snapshot_id:
            raise HTTPException(409, "voice snapshot is stale")
        with self._lock:
            record = self._records.get(session.id)
            if record is None or record.expires_at <= monotonic():
                self._records.pop(session.id, None)
                raise HTTPException(404, "voice turn unavailable")
            if (record.turn_id, record.snapshot_id, record.version) != (turn_id, snapshot_id, session.version):
                raise HTTPException(409, "voice turn is stale")
            if not record.text:
                raise HTTPException(404, "voice turn unavailable")
            return record.text


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


@dataclass(frozen=True)
class VoiceWorker:
    url: str
    token: str

    @classmethod
    def from_env(cls) -> VoiceWorker | None:
        url = os.environ.get("FINTWIN_VOICE_WORKER_URL", "").strip().rstrip("/")
        token = os.environ.get("FINTWIN_VOICE_WORKER_TOKEN", "").strip()
        try:
            parsed = urlsplit(url)
            if (
                not token or parsed.scheme not in {"http", "https"} or not parsed.hostname
                or parsed.username is not None or parsed.path or parsed.query or parsed.fragment
            ):
                return None
            return cls(url, token)
        except ValueError:
            return None

    def open(self, path: str, data: bytes, content_type: str):
        req = Request(
            self.url + "/internal/voice/" + path,
            data=data,
            headers={"Authorization": f"Bearer {self.token}", "Content-Type": content_type},
            method="POST",
        )
        # The private worker connection should never follow a redirect or system proxy.
        opener = build_opener(_NoRedirect(), ProxyHandler({}))
        try:
            return opener.open(req, timeout=15)
        except HTTPError as exc:
            exc.close()
            if exc.code == 429:
                raise HTTPException(429, "voice worker is busy") from None
            raise HTTPException(503, "voice worker unavailable") from None
        except (URLError, OSError, ValueError):
            raise HTTPException(503, "voice worker unavailable") from None

    def transcribe(self, audio: bytes) -> str:
        try:
            with self.open("transcribe", audio, PCM_MIME) as reply:
                result = json.loads(reply.read(24_000))
            transcript = result["transcript"]
            if isinstance(transcript, str) and len(transcript) <= 2_000:
                return transcript.strip()
        except (HttpTransportError, KeyError, TypeError, ValueError, OSError):
            pass
        raise HTTPException(503, "voice worker unavailable")


class SpeechRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    turn_id: int = Field(strict=True, ge=1)
    snapshot_id: str = Field(strict=True, min_length=1, max_length=100)


class _SpeechResponse(StreamingResponse):
    def __init__(self, stream, close):
        super().__init__(stream, media_type=PCM_MIME, headers={
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
        })
        self._close_upstream = close

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            self._close_upstream()


async def _read_pcm(request: AppRequest) -> bytes:
    if request.headers.get("content-type", "").split(";", 1)[0].lower() != PCM_MIME:
        raise HTTPException(415, "expected PCM16 audio")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_PCM_BYTES:
            raise HTTPException(413, "voice recording exceeds 30 seconds")
        data.extend(chunk)
    if not data or len(data) % 2:
        raise HTTPException(422, "invalid PCM16 audio")
    return bytes(data)


def create_voice_router(current_session, worker: VoiceWorker | None, turns: SpeechTurns) -> APIRouter:
    router = APIRouter()
    stt_slots = threading.BoundedSemaphore(4)
    speech_slots = threading.BoundedSemaphore(2)

    def require_worker() -> VoiceWorker:
        if worker is None:
            raise HTTPException(503, "local voice unavailable")
        return worker

    @router.post("/voice/transcribe")
    async def transcribe(request: AppRequest, _session=Depends(current_session)):  # noqa: B008
        active = require_worker()
        if not stt_slots.acquire(blocking=False):
            raise HTTPException(429, "voice worker is busy")
        try:
            audio = await _read_pcm(request)
            return {"transcript": await run_in_threadpool(active.transcribe, audio)}
        finally:
            stt_slots.release()

    @router.post("/voice/speech")
    def speech(body: SpeechRequest, session=Depends(current_session)):  # noqa: B008
        active = require_worker()
        text = turns.require(session, body.turn_id, body.snapshot_id)
        if not speech_slots.acquire(blocking=False):
            raise HTTPException(429, "voice worker is busy")

        upstream = None
        closed = False

        def close() -> None:
            nonlocal closed
            if not closed:
                closed = True
                try:
                    if upstream is not None:
                        upstream.close()
                finally:
                    speech_slots.release()

        try:
            payload = json.dumps({"text": spoken_text(text)}, ensure_ascii=False).encode()
            upstream = active.open("speech", payload, "application/json")
            if upstream.headers.get_content_type() != PCM_MIME:
                raise HTTPException(503, "voice worker unavailable")
        except BaseException:
            close()
            raise

        async def stream():
            try:
                while chunk := await run_in_threadpool(upstream.read1, 8_192):
                    yield chunk
            except (OSError, HttpTransportError):
                raise RuntimeError("voice speech stream interrupted") from None

        return _SpeechResponse(stream(), close)

    return router
