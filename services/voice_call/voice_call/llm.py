"""LLM streaming qua API tương thích OpenAI (DeepSeek mặc định theo contest; OpenAI dự phòng).

Hủy được giữa chừng (đóng HTTP stream → provider ngừng sinh) và đo TTFT. Không log prompt,
câu người dùng, response hay key (AGENTS.md).
"""
from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass


class CancelToken:
    def __init__(self):
        self._ev = threading.Event()

    def cancel(self):
        self._ev.set()

    @property
    def cancelled(self) -> bool:
        return self._ev.is_set()


@dataclass
class StreamStats:
    t_request: float = 0.0
    ttft_ms: float | None = None
    total_ms: float | None = None
    text: str = ""
    cancelled: bool = False


class OpenAICompatLLM:
    def __init__(self, provider: str, base_url: str, api_key: str, model: str, timeout_s: float = 20.0,
                 max_tokens: int = 160):
        if not api_key:
            raise RuntimeError(f"Thiếu API key cho LLM provider '{provider}'")
        if not base_url.startswith("https://"):
            raise RuntimeError("LLM base URL phải là https")
        from openai import OpenAI
        self.provider, self.model, self.max_tokens = provider, model, max_tokens
        self.client = OpenAI(base_url=base_url, api_key=api_key, max_retries=0, timeout=timeout_s)

    def stream(self, messages: list[dict], stats: StreamStats, cancel: CancelToken | None = None,
               temperature: float = 0.9) -> Iterator[str]:
        kw = {"model": self.model, "messages": messages, "stream": True, "temperature": temperature}
        # OpenAI model mới chỉ nhận max_completion_tokens; DeepSeek dùng max_tokens.
        kw["max_completion_tokens" if self.provider == "openai" else "max_tokens"] = self.max_tokens
        stats.t_request = time.perf_counter()
        resp = self.client.chat.completions.create(**kw)
        try:
            for ev in resp:
                if cancel and cancel.cancelled:
                    stats.cancelled = True
                    break
                d = ev.choices[0].delta.content if ev.choices and ev.choices[0].delta else None
                if not d:
                    continue
                if stats.ttft_ms is None:
                    stats.ttft_ms = (time.perf_counter() - stats.t_request) * 1000
                stats.text += d
                yield d
        finally:
            resp.close()
            stats.total_ms = (time.perf_counter() - stats.t_request) * 1000

    def warm(self) -> None:
        """Mở sẵn kết nối TLS (lượt đầu nguội có thể chậm vài giây)."""
        try:
            for _ in self.stream([{"role": "user", "content": "ok"}], StreamStats()):
                break
        except Exception:  # noqa: BLE001, S110 — chỉ hâm nóng, lỗi thật sẽ lộ ở lượt đầu
            pass


class ScriptedLLM:
    """LLM giả cho test/offline: trả lời theo kịch bản với TTFT và tốc độ cấu hình được."""

    def __init__(self, replies: list[str] | None = None, ttft_s: float = 0.2, tps: float = 80):
        self.replies = replies or ["Alô, con à? Mẹ đây. Tháng này con tiêu 18 triệu đấy, giỏi chưa?",
                                   "Ơ hay, lý sự nhỉ. Để dành được 2 triệu thôi con ạ.",
                                   "Thôi được, mẹ nói gọn: bớt ăn ngoài đi."]
        self.ttft_s, self.tps, self.i = ttft_s, tps, 0
        self.calls: list[list[dict]] = []

    def stream(self, messages, stats: StreamStats, cancel: CancelToken | None = None, **_):
        self.calls.append(messages)
        text = self.replies[min(self.i, len(self.replies) - 1)]
        self.i += 1
        stats.t_request = time.perf_counter()
        time.sleep(self.ttft_s)
        for w in text.split(" "):
            if cancel and cancel.cancelled:
                stats.cancelled = True
                break
            if stats.ttft_ms is None:
                stats.ttft_ms = (time.perf_counter() - stats.t_request) * 1000
            stats.text += w + " "
            yield w + " "
            time.sleep(1 / self.tps)
        stats.total_ms = (time.perf_counter() - stats.t_request) * 1000

    def warm(self) -> None:
        pass


def make_llm(settings) -> OpenAICompatLLM:
    return OpenAICompatLLM(settings.llm_provider, settings.llm_base_url, settings.llm_api_key,
                           settings.llm_model, settings.llm_timeout_s, settings.llm_max_tokens)
