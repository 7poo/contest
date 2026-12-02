"""Private audio inference app for the FinTwin API."""
from __future__ import annotations

import json
import os
import threading
from collections.abc import Callable, Generator, Iterator
from hmac import compare_digest
from pathlib import Path
from typing import Protocol

import anyio
import numpy as np
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from .config import SERVICE_DIR, ZIPFORMER_MODEL_NAME
from .stt import SR, ZipformerSTT
from .text import prenormalize
from .tts import VieneuTTS

PCM_MEDIA_TYPE = "application/octet-stream"
MAX_AUDIO_BYTES = 30 * SR * 2
MAX_SPEECH_BODY_BYTES = 16_384
MAX_SPEECH_CHARS = 2000
MAX_TRANSCRIPT_CHARS = 2000
TTS_SAMPLE_RATE = 24_000
TTS_QUEUE_TIMEOUT = 10


class Transcriber(Protocol):
    def transcribe(self, audio16k: np.ndarray) -> str: ...


class Speaker(Protocol):
    sample_rate: int

    def voice_for(self, preferred: tuple[str, ...]) -> str: ...

    def stream(self, text: str, voice: str) -> Iterator[np.ndarray]: ...


def load_transcriber() -> ZipformerSTT:
    models = Path(os.getenv("FINTWIN_VOICE_MODELS_DIR") or SERVICE_DIR / "models")
    return ZipformerSTT(models / ZIPFORMER_MODEL_NAME)


def load_speaker() -> VieneuTTS:
    return VieneuTTS(os.getenv("FINTWIN_VOICE_TTS_ENGINE") or "auto")


def requested_media_type(request: Request) -> str:
    return request.headers.get("content-type", "").partition(";")[0].strip().lower()


async def read_bounded(request: Request, limit: int) -> bytes:
    body = bytearray()
    try:
        async for chunk in request.stream():
            if len(chunk) > limit - len(body):
                raise HTTPException(413, "voice_input_too_large")
            body.extend(chunk)
    except ClientDisconnect:
        raise HTTPException(400, "voice_input_disconnected") from None
    return bytes(body)


def speech_text(body: bytes) -> str:
    try:
        fields = json.loads(body)
        if type(fields) is dict and fields.keys() == {"text"} and type(fields["text"]) is str:
            text = fields["text"].strip()
            text.encode("utf-8")
            if 0 < len(text) <= MAX_SPEECH_CHARS:
                return prenormalize(text)
    except (ValueError, RecursionError):
        pass
    raise HTTPException(422, "invalid_speech_text")


def encode_pcm(samples: np.ndarray) -> bytes:
    return np.rint(np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()


def pcm_chunks(speaker: Speaker, text: str) -> Generator[bytes, None, None]:
    resampler = None
    if speaker.sample_rate != TTS_SAMPLE_RATE:
        import soxr

        resampler = soxr.ResampleStream(speaker.sample_rate, TTS_SAMPLE_RATE, 1, dtype="float32")
    chunks = speaker.stream(text, speaker.voice_for(()))
    try:
        for chunk in chunks:
            samples = np.asarray(chunk, dtype=np.float32)
            if samples.ndim != 1 or not np.isfinite(samples).all():
                raise ValueError("invalid_provider_audio")
            if samples.size:
                if resampler is not None:
                    samples = resampler.resample_chunk(samples)
                if samples.size:
                    yield encode_pcm(samples)
        if resampler is not None:
            tail = resampler.resample_chunk(np.empty(0, dtype=np.float32), last=True)
            if tail.size:
                yield encode_pcm(tail)
    finally:
        close = getattr(chunks, "close", None)
        if close is not None:
            close()


class SpeechResponse(StreamingResponse):
    def __init__(
        self,
        first: bytes,
        chunks: Generator[bytes, None, None],
        release: Callable[[], None],
    ):
        self.chunks = chunks
        self.release = release
        super().__init__(
            self.stream(first), media_type=PCM_MEDIA_TYPE, headers={"Cache-Control": "no-store"}
        )

    def stream(self, first: bytes) -> Iterator[bytes]:
        yield first
        try:
            yield from self.chunks
        except Exception:  # noqa: BLE001 - provider exceptions may contain user input.
            # Headers are already sent. Keep engine errors and input out of logs.
            raise RuntimeError("voice_speech_interrupted") from None

    async def __call__(self, scope, receive, send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):
                try:
                    await run_in_threadpool(self.chunks.close)
                except Exception:  # noqa: BLE001 - provider exceptions may contain user input.
                    raise RuntimeError("voice_speech_cleanup_failed") from None
                finally:
                    self.release()


async def wait_for_speech_slot(request: Request, slot: anyio.Semaphore) -> None:
    async def watch_disconnect(scope: anyio.CancelScope) -> None:
        if (await request.receive())["type"] == "http.disconnect":
            scope.cancel()

    acquired = False
    try:
        with anyio.move_on_after(TTS_QUEUE_TIMEOUT) as timeout:
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(watch_disconnect, tasks.cancel_scope)
                await slot.acquire()
                acquired = True
                tasks.cancel_scope.cancel()
    except BaseException:
        if acquired:
            slot.release()
        raise
    if not acquired:
        if timeout.cancel_called:
            raise HTTPException(429, "voice_speaker_busy")
        raise HTTPException(400, "voice_input_disconnected")


def create_app(
    *,
    token: str | None = None,
    transcriber_factory: Callable[[], Transcriber] = load_transcriber,
    speaker_factory: Callable[[], Speaker] = load_speaker,
) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    stt_slot = threading.Lock()
    tts_slot = anyio.Semaphore(1)
    tts_admission = anyio.Semaphore(2)
    transcriber: Transcriber | None = None
    speaker: Speaker | None = None

    def authenticate(request: Request) -> None:
        secret = token if token is not None else os.getenv("FINTWIN_VOICE_WORKER_TOKEN", "").strip()
        scheme, _, presented = request.headers.get("authorization", "").partition(" ")
        if not (
            secret
            and scheme.lower() == "bearer"
            and compare_digest(presented.encode("utf-8"), secret.encode("utf-8"))
        ):
            raise HTTPException(401, "voice_worker_unauthorized")

    def transcribe_audio(audio: bytes) -> str:
        nonlocal transcriber
        try:
            pcm = np.frombuffer(audio, dtype="<i2")
            # Silence and constant input can produce phantom text in Zipformer.
            # Leave quiet dynamic input to the recognizer.
            if int(pcm.max()) - int(pcm.min()) <= 2:
                return ""
            if transcriber is None:
                transcriber = transcriber_factory()
            samples = pcm.astype(np.float32) / 32768
            transcript = transcriber.transcribe(samples).strip()
            transcript.encode("utf-8")
            if len(transcript) > MAX_TRANSCRIPT_CHARS:
                raise ValueError("invalid_provider_transcript")
            return transcript
        except Exception:  # noqa: BLE001 - provider exceptions may contain user input.
            raise HTTPException(503, "voice_transcriber_unavailable") from None
        finally:
            stt_slot.release()

    def open_speech(text: str) -> tuple[bytes, Generator[bytes, None, None]]:
        nonlocal speaker
        try:
            if speaker is None:
                speaker = speaker_factory()
            chunks = pcm_chunks(speaker, text)
            return next(chunks), chunks
        except Exception:  # noqa: BLE001 - provider exceptions may contain user input.
            raise HTTPException(503, "voice_speaker_unavailable") from None

    def release_speech() -> None:
        tts_slot.release()
        tts_admission.release()

    @app.post("/internal/voice/transcribe")
    async def transcribe(request: Request, response: Response) -> dict[str, str]:
        authenticate(request)
        if requested_media_type(request) != PCM_MEDIA_TYPE:
            raise HTTPException(422, "invalid_audio_media_type")
        audio = await read_bounded(request, MAX_AUDIO_BYTES)
        if not audio or len(audio) % 2:
            raise HTTPException(422, "invalid_pcm_audio")
        if not stt_slot.acquire(blocking=False):
            raise HTTPException(429, "voice_transcriber_busy")
        transcript = await run_in_threadpool(transcribe_audio, audio)
        response.headers["Cache-Control"] = "no-store"
        return {"transcript": transcript}

    @app.post("/internal/voice/speech")
    async def speech(request: Request) -> StreamingResponse:
        authenticate(request)
        if requested_media_type(request) != "application/json":
            raise HTTPException(422, "invalid_speech_media_type")
        text = speech_text(await read_bounded(request, MAX_SPEECH_BODY_BYTES))
        try:
            tts_admission.acquire_nowait()
        except anyio.WouldBlock:
            raise HTTPException(429, "voice_speaker_busy") from None
        try:
            await wait_for_speech_slot(request, tts_slot)
        except BaseException:
            tts_admission.release()
            raise
        try:
            first, chunks = await run_in_threadpool(open_speech, text)
        except BaseException:
            release_speech()
            raise

        return SpeechResponse(first, chunks, release_speech)

    return app


app = create_app()
