"""Bounded retry receipts for the single-process demo gateway."""

from __future__ import annotations

import hmac
import time
from dataclasses import dataclass
from secrets import token_bytes
from threading import Lock
from typing import Any
from uuid import UUID

from fastapi import HTTPException

_TTL_SECONDS = 600
_CAPACITY = 1024


@dataclass
class _Turn:
    fingerprint: bytes
    version: int
    result: dict[str, Any] | None = None
    expires_at: float | None = None


class TurnReplay:
    """Reserve one execution per session and UUID without retaining input text."""

    def __init__(self) -> None:
        self._key = token_bytes(32)
        self._lock = Lock()
        self._turns: dict[tuple[str, UUID], _Turn] = {}

    def begin(
        self, session_id: str, request_id: UUID, body: str, version: int
    ) -> dict[str, Any] | None:
        fingerprint = hmac.digest(self._key, body.encode(), "sha256")
        key = (session_id, request_id)
        now = time.monotonic()
        with self._lock:
            for old_key, turn in list(self._turns.items()):
                if turn.expires_at is not None and turn.expires_at <= now:
                    del self._turns[old_key]
            if (existing := self._turns.get(key)) is not None:
                if existing.version != version or not hmac.compare_digest(
                    fingerprint, existing.fingerprint
                ):
                    raise HTTPException(409, "request_id does not match the original turn")
                if existing.result is None:
                    raise HTTPException(409, "agent turn is still processing; retry with the same request_id")
                return existing.result
            if len(self._turns) >= _CAPACITY:
                raise HTTPException(503, "agent turn retry capacity is temporarily full")
            self._turns[key] = _Turn(fingerprint, version)
            return None

    def finish(self, session_id: str, request_id: UUID, result: dict[str, Any] | None) -> None:
        key = (session_id, request_id)
        with self._lock:
            if result is None:
                del self._turns[key]
                return
            turn = self._turns[key]
            turn.result = result
            turn.expires_at = time.monotonic() + _TTL_SECONDS
