"""Authenticated, server-keyed WebRTC setup for the one-turn voice adapter.

The provider receives audio only for transcription. No response is triggered
automatically, there are no tools, and the browser sends the final transcript
through the ordinary typed /agent/turns route.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import time
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass
from threading import Lock
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, build_opener
from urllib.request import Request as UrlRequest

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, model_validator

MAX_SDP_BYTES = 65_536
MAX_PROVIDER_SDP_BYTES = 65_536
MAX_PROVIDER_RESPONSE_BYTES = MAX_PROVIDER_SDP_BYTES + 1
DEFAULT_PROVIDER_TIMEOUT_SECONDS = 20.0
DEFAULT_SESSION_RATE_LIMIT = 3
DEFAULT_SESSION_RATE_WINDOW_SECONDS = 3_600.0
DEFAULT_GLOBAL_SESSION_RATE_LIMIT = 30
DEFAULT_SESSION_TTL_SECONDS = 4_200.0
MAX_SESSION_RECORDS = 10_000
MAX_QUOTA_OWNER_KEYS = 10_000
_CALL_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,128}\Z")
_CALL_PATH_PATTERN = re.compile(r"/v1/realtime/calls/([A-Za-z0-9_-]{1,128})\Z")


def _env_int(name: str, default: int, *, minimum: int, maximum: int) -> int:
    try:
        value = int(os.environ.get(name, str(default)))
    except ValueError:
        return default
    return min(maximum, max(minimum, value))


def _env_float(name: str, default: float, *, minimum: float, maximum: float) -> float:
    try:
        value = float(os.environ.get(name, str(default)))
    except ValueError:
        return default
    if not (value >= 0.0 and value < float("inf")):
        return default
    return min(maximum, max(minimum, value))


def realtime_enabled() -> bool:
    return os.environ.get("FINTWIN_REALTIME_ENABLED", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def get_provider_api_key() -> str | None:
    """Read the runtime-only provider key; callers invoke after app auth."""
    value = os.environ.get("FINTWIN_OPENAI_API_KEY") or os.environ.get("OPENAI_API_KEY")
    return value.strip() if value and value.strip() else None


class RealtimeSessionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sdp_offer: str = Field(min_length=32, max_length=MAX_SDP_BYTES, strict=True)

    @model_validator(mode="after")
    def _validate_audio_offer(self) -> RealtimeSessionRequest:
        try:
            byte_length = len(self.sdp_offer.encode("ascii"))
        except UnicodeEncodeError as exc:
            raise ValueError("SDP offer must be ASCII") from exc
        if byte_length > MAX_SDP_BYTES:
            raise ValueError("SDP offer is too large")
        lines = set(self.sdp_offer.replace("\r\n", "\n").split("\n"))
        if "v=0" not in lines or not any(line.startswith("m=audio ") for line in lines):
            raise ValueError("SDP offer must describe an audio session")
        if not any(line.startswith("a=ice-ufrag:") for line in lines):
            raise ValueError("SDP offer is missing ICE credentials")
        return self


class RealtimeSessionResponse(BaseModel):
    sdp_answer: str
    realtime_session_id: str


@dataclass(frozen=True)
class ProviderCall:
    sdp_answer: str
    call_id: str | None


class ProviderRequestFailed(Exception):
    """Transport failure whose original message/body is intentionally hidden."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, file, code, message, headers, new_url):
        return None


class _RealtimeRoute(APIRoute):
    """Do not echo SDP/ICE details from request validation into responses."""

    def get_route_handler(self):
        original = super().get_route_handler()

        async def route_handler(request: Request):
            try:
                return await original(request)
            except RequestValidationError:
                return JSONResponse(
                    status_code=422,
                    content={"detail": "realtime request is invalid"},
                )

        return route_handler


def _provider_session_config() -> dict[str, Any]:
    return {
        "type": "realtime",
        "model": "gpt-realtime-2.1",
        "instructions": "",
        "output_modalities": ["text"],
        "tools": [],
        "tool_choice": "none",
        "tracing": None,
        "audio": {
            "input": {
                "transcription": {"model": "gpt-live-transcribe", "languages": ["vi", "en"]},
                "turn_detection": None,
            }
        },
    }


def _multipart_offer(sdp_offer: str) -> tuple[bytes, str]:
    boundary = "fintwin-" + uuid.uuid4().hex
    session_json = json.dumps(_provider_session_config(), separators=(",", ":"))
    body = b"".join(
        (
            f"--{boundary}\r\n".encode("ascii"),
            b'Content-Disposition: form-data; name="sdp"; filename="offer.sdp"\r\n',
            b"Content-Type: application/sdp\r\n\r\n",
            sdp_offer.encode("ascii"),
            b"\r\n",
            f"--{boundary}\r\n".encode("ascii"),
            b'Content-Disposition: form-data; name="session"\r\n',
            b"Content-Type: application/json\r\n\r\n",
            session_json.encode("utf-8"),
            b"\r\n",
            f"--{boundary}--\r\n".encode("ascii"),
        )
    )
    return body, f"multipart/form-data; boundary={boundary}"


def _call_id_from_location(location: str | None) -> str | None:
    if not location:
        raise ProviderRequestFailed
    parsed = urlparse(location)
    if (parsed.scheme or parsed.netloc) and (
        parsed.scheme != "https" or parsed.netloc.lower() != "api.openai.com"
    ):
        raise ProviderRequestFailed
    if parsed.query or parsed.fragment:
        raise ProviderRequestFailed
    match = _CALL_PATH_PATTERN.fullmatch(parsed.path)
    if not match:
        raise ProviderRequestFailed
    return match.group(1)


def _validate_provider_sdp(sdp_answer: bytes) -> str:
    if not sdp_answer or len(sdp_answer) > MAX_PROVIDER_SDP_BYTES:
        raise ProviderRequestFailed
    try:
        answer = sdp_answer.decode("ascii")
    except UnicodeDecodeError as exc:
        raise ProviderRequestFailed from exc
    lines = set(answer.replace("\r\n", "\n").split("\n"))
    if "v=0" not in lines or not any(line.startswith("m=audio ") for line in lines):
        raise ProviderRequestFailed
    return answer


def create_provider_call(sdp_offer: str, api_key: str, safety_identifier: str) -> ProviderCall:
    body, content_type = _multipart_offer(sdp_offer)
    request = UrlRequest(
        "https://api.openai.com/v1/realtime/calls",
        data=body,
        headers={
            "Authorization": "Bearer " + api_key,
            "Content-Type": content_type,
            "OpenAI-Safety-Identifier": safety_identifier,
            "Accept": "application/sdp",
        },
        method="POST",
    )
    timeout = _env_float(
        "FINTWIN_REALTIME_PROVIDER_TIMEOUT_S",
        DEFAULT_PROVIDER_TIMEOUT_SECONDS,
        minimum=1.0,
        maximum=30.0,
    )
    try:
        with build_opener(_NoRedirect).open(request, timeout=timeout) as response:
            if response.status not in (200, 201):
                raise ProviderRequestFailed
            raw_answer = response.read(MAX_PROVIDER_RESPONSE_BYTES)
            call_id = _call_id_from_location(response.headers.get("Location"))
    except (HTTPError, URLError, TimeoutError, OSError) as exc:
        raise ProviderRequestFailed from exc
    try:
        answer = _validate_provider_sdp(raw_answer)
    except ProviderRequestFailed:
        try:
            hangup_provider_call(call_id, api_key)
        except ProviderRequestFailed:
            pass
        raise
    return ProviderCall(answer, call_id)


def hangup_provider_call(call_id: str, api_key: str) -> None:
    if not _CALL_ID_PATTERN.fullmatch(call_id):
        raise ProviderRequestFailed
    timeout = _env_float(
        "FINTWIN_REALTIME_PROVIDER_TIMEOUT_S",
        DEFAULT_PROVIDER_TIMEOUT_SECONDS,
        minimum=1.0,
        maximum=30.0,
    )
    request = UrlRequest(
        f"https://api.openai.com/v1/realtime/calls/{call_id}/hangup",
        data=b"",
        headers={"Authorization": "Bearer " + api_key},
        method="POST",
    )
    try:
        with build_opener(_NoRedirect).open(request, timeout=timeout) as response:
            if response.status not in (200, 204):
                raise ProviderRequestFailed
    except HTTPError as exc:
        # A provider-side 404 means the call has already ended; close is
        # deliberately idempotent from the application client’s perspective.
        if exc.code == 404:
            return
        raise ProviderRequestFailed from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise ProviderRequestFailed from exc


@dataclass
class _SessionRecord:
    owner_session_id: str
    provider_call_id: str | None
    expires_at: float
    closing: bool = False
    closed: bool = False


class RealtimeSessionRegistry:
    """Process-local bounded owner map for provider call cleanup."""

    def __init__(self, *, ttl_seconds: float, max_records: int = MAX_SESSION_RECORDS) -> None:
        self._ttl = ttl_seconds
        self._max_records = max_records
        self._records: dict[str, _SessionRecord] = {}
        self._lock = Lock()

    def _purge_locked(self, now: float) -> None:
        expired = [session_id for session_id, record in self._records.items() if record.expires_at <= now]
        for session_id in expired:
            del self._records[session_id]

    def register(self, session_id: str, owner_session_id: str, provider_call_id: str | None) -> bool:
        now = time.monotonic()
        with self._lock:
            self._purge_locked(now)
            if len(self._records) >= self._max_records:
                return False
            self._records[session_id] = _SessionRecord(
                owner_session_id=owner_session_id,
                provider_call_id=provider_call_id,
                expires_at=now + self._ttl,
            )
        return True

    def begin_close(self, session_id: str, owner_session_id: str) -> tuple[str | None, bool]:
        now = time.monotonic()
        with self._lock:
            self._purge_locked(now)
            record = self._records.get(session_id)
            if record is None or record.owner_session_id != owner_session_id:
                raise HTTPException(status_code=404, detail="realtime session not found")
            if record.closed:
                return None, True
            if record.closing:
                raise HTTPException(status_code=409, detail="realtime session close is in progress")
            record.closing = True
            return record.provider_call_id, False

    def finish_close(self, session_id: str, *, succeeded: bool) -> None:
        with self._lock:
            record = self._records.get(session_id)
            if record is None:
                return
            if succeeded:
                record.closed = True
            record.closing = False


class RealtimeSessionQuota:
    def __init__(
        self,
        *,
        limit: int,
        window_seconds: float,
        global_limit: int,
        global_window_seconds: float,
    ) -> None:
        self._limit = limit
        self._window = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._global_limit = global_limit
        self._global_window = global_window_seconds
        self._global_hits: deque[float] = deque()
        self._lock = Lock()

    def allow(self, owner_session_id: str) -> bool:
        now = time.monotonic()
        with self._lock:
            while self._global_hits and now - self._global_hits[0] > self._global_window:
                self._global_hits.popleft()
            stale_owners: list[str] = []
            for owner_id, owner_hits in self._hits.items():
                while owner_hits and now - owner_hits[0] > self._window:
                    owner_hits.popleft()
                if not owner_hits:
                    stale_owners.append(owner_id)
            for owner_id in stale_owners:
                del self._hits[owner_id]

            if len(self._global_hits) >= self._global_limit:
                return False
            if owner_session_id not in self._hits and len(self._hits) >= MAX_QUOTA_OWNER_KEYS:
                return False
            hits = self._hits[owner_session_id]
            if len(hits) >= self._limit:
                return False
            hits.append(now)
            self._global_hits.append(now)
            return True


def create_realtime_router(current_session) -> APIRouter:
    router = APIRouter(route_class=_RealtimeRoute)
    quota = RealtimeSessionQuota(
        limit=_env_int(
            "FINTWIN_REALTIME_SESSION_RATE_LIMIT",
            DEFAULT_SESSION_RATE_LIMIT,
            minimum=1,
            maximum=20,
        ),
        window_seconds=_env_float(
            "FINTWIN_REALTIME_SESSION_RATE_WINDOW_S",
            DEFAULT_SESSION_RATE_WINDOW_SECONDS,
            minimum=1.0,
            maximum=86_400.0,
        ),
        global_limit=_env_int(
            "FINTWIN_REALTIME_GLOBAL_SESSION_RATE_LIMIT",
            DEFAULT_GLOBAL_SESSION_RATE_LIMIT,
            minimum=1,
            maximum=10_000,
        ),
        global_window_seconds=_env_float(
            "FINTWIN_REALTIME_GLOBAL_SESSION_RATE_WINDOW_S",
            DEFAULT_SESSION_RATE_WINDOW_SECONDS,
            minimum=1.0,
            maximum=86_400.0,
        ),
    )
    registry = RealtimeSessionRegistry(
        ttl_seconds=_env_float(
            "FINTWIN_REALTIME_SESSION_TTL_S",
            DEFAULT_SESSION_TTL_SECONDS,
            minimum=3_600.0,
            maximum=86_400.0,
        )
    )

    @router.post("/realtime/session", response_model=RealtimeSessionResponse)
    async def create_realtime_session(
        body: RealtimeSessionRequest,
        request: Request,
        session: Any = Depends(current_session),  # noqa: B008 - closure dependency, resolved eagerly
    ) -> RealtimeSessionResponse:
        # Auth is a dependency; provider enablement, key access, and quota are
        # intentionally evaluated only after current_session has succeeded.
        if not realtime_enabled():
            raise HTTPException(status_code=503, detail="realtime voice is unavailable")
        api_key = get_provider_api_key()
        if api_key is None:
            raise HTTPException(status_code=503, detail="realtime voice is unavailable")
        if not quota.allow(session.id):
            raise HTTPException(status_code=429, detail="realtime session quota exceeded")
        if await request.is_disconnected():
            raise HTTPException(status_code=499, detail="request cancelled")

        internal_id = str(uuid.uuid4())
        safety_identifier = hashlib.sha256(str(session.id).encode("utf-8")).hexdigest()
        provider_task = asyncio.create_task(
            asyncio.to_thread(create_provider_call, body.sdp_offer, api_key, safety_identifier)
        )

        def close_late_provider_session(task: asyncio.Task[ProviderCall]) -> None:
            if task.cancelled():
                return
            try:
                late_call = task.result()
            except ProviderRequestFailed:
                return
            if late_call.call_id:
                asyncio.create_task(asyncio.to_thread(_best_effort_hangup, late_call.call_id, api_key))

        try:
            while not provider_task.done():
                await asyncio.wait({provider_task}, timeout=0.05)
                if await request.is_disconnected():
                    provider_task.add_done_callback(close_late_provider_session)
                    raise HTTPException(status_code=499, detail="request cancelled")
            provider_call = provider_task.result()
        except asyncio.CancelledError:
            # The urllib worker cannot be interrupted mid-request. If it later
            # returns a verified Location call ID, close that provider call.
            provider_task.add_done_callback(close_late_provider_session)
            raise
        except ProviderRequestFailed as exc:
            raise HTTPException(status_code=502, detail="realtime provider unavailable") from exc

        if await request.is_disconnected():
            if provider_call.call_id:
                await asyncio.to_thread(_best_effort_hangup, provider_call.call_id, api_key)
            raise HTTPException(status_code=499, detail="request cancelled")
        if not registry.register(internal_id, session.id, provider_call.call_id):
            if provider_call.call_id:
                await asyncio.to_thread(_best_effort_hangup, provider_call.call_id, api_key)
            raise HTTPException(status_code=503, detail="realtime session capacity reached")
        return RealtimeSessionResponse(
            sdp_answer=provider_call.sdp_answer,
            realtime_session_id=internal_id,
        )

    @router.post("/realtime/session/{realtime_session_id}/close", status_code=204)
    async def close_realtime_session(
        realtime_session_id: str,
        session: Any = Depends(current_session),  # noqa: B008 - closure dependency, resolved eagerly
    ) -> None:
        provider_call_id, already_closed = registry.begin_close(realtime_session_id, session.id)
        if already_closed:
            return
        try:
            if provider_call_id:
                api_key = get_provider_api_key()
                if api_key is None:
                    raise ProviderRequestFailed
                await asyncio.to_thread(hangup_provider_call, provider_call_id, api_key)
        except ProviderRequestFailed as exc:
            registry.finish_close(realtime_session_id, succeeded=False)
            raise HTTPException(status_code=502, detail="realtime provider unavailable") from exc
        except asyncio.CancelledError:
            registry.finish_close(realtime_session_id, succeeded=False)
            raise
        registry.finish_close(realtime_session_id, succeeded=True)

    return router


def _best_effort_hangup(call_id: str, api_key: str) -> None:
    try:
        hangup_provider_call(call_id, api_key)
    except ProviderRequestFailed:
        # Cleanup must not leak provider error details or create an
        # unhandled background-task exception. The remote 60-minute session
        # cap and aggregate creation quota bound the remaining exposure.
        return
