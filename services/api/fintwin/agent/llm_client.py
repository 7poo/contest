"""Minimal JSON chat client for an OpenAI-compatible LLM endpoint (DeepSeek).

The client only turns a system prompt and one user message into a parsed JSON
object. It knows nothing about finance, sessions or tools; callers validate the
returned object before acting on it. Configuration comes from runtime
environment variables so the key never enters the repository or the browser.

Nothing here logs the prompt, the user's text, the response or the key. Every
failure (configuration, network, HTTP status, malformed body) is reported as
``LlmUnavailable`` with a short category, never with response content.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, build_opener
from urllib.request import Request as UrlRequest

_TRUE_VALUES = {"1", "true", "yes", "on"}
_MAX_RESPONSE_BYTES = 256 * 1024
_SUPPORTED_PROVIDERS = {"deepseek"}


class LlmUnavailable(Exception):
    """The model could not produce a usable JSON answer for this turn."""

    def __init__(self, category: str) -> None:
        super().__init__(category)
        self.category = category


class JsonChatClient(Protocol):
    def complete_json(self, *, system: str, user: str) -> dict[str, Any]:
        """Return the model's answer parsed as a JSON object or raise LlmUnavailable."""
        ...


@dataclass(frozen=True)
class ToolCall:
    """One function call the model asked for. ``arguments`` is the raw JSON string, unparsed."""

    id: str
    name: str
    arguments: str = field(repr=False)


@dataclass(frozen=True)
class ToolReply:
    """The model's turn: final text, or tool calls (with optional text)."""

    content: str | None = field(default=None, repr=False)
    tool_calls: tuple[ToolCall, ...] = ()


class ToolCallingClient(Protocol):
    def complete_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        max_tokens: int = 700,
        timeout_s: float | None = None,
        tool_choice: str = "auto",
    ) -> ToolReply:
        """One chat turn with function tools, or raise LlmUnavailable."""
        ...


@dataclass(frozen=True)
class LlmConfig:
    base_url: str
    model: str
    api_key: str = field(repr=False)
    temperature: float = 0.0
    max_tokens: int = 512
    timeout_s: float = 7.0

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> LlmConfig | None:
        """Read FINTWIN_LLM_* settings; ``None`` means the LLM fallback is off.

        Invalid settings raise ``ValueError`` at startup instead of silently
        disabling the feature the operator asked for.
        """
        source = os.environ if env is None else env
        if source.get("FINTWIN_LLM_ENABLED", "").strip().lower() not in _TRUE_VALUES:
            return None
        provider = source.get("FINTWIN_LLM_PROVIDER", "deepseek").strip().lower()
        if provider not in _SUPPORTED_PROVIDERS:
            raise ValueError(f"unsupported FINTWIN_LLM_PROVIDER: {provider}")
        api_key = (
            source.get("FINTWIN_DEEPSEEK_API_KEY") or source.get("FINTWIN_LLM_API_KEY") or ""
        ).strip()
        if not api_key:
            raise ValueError("FINTWIN_LLM_ENABLED is set but FINTWIN_DEEPSEEK_API_KEY is empty")
        base_url = source.get("FINTWIN_LLM_BASE_URL", "https://api.deepseek.com").strip().rstrip("/")
        _validate_base_url(base_url)
        model = source.get("FINTWIN_LLM_MODEL", "deepseek-chat").strip()
        if not model:
            raise ValueError("FINTWIN_LLM_MODEL must not be empty")
        temperature = float(source.get("FINTWIN_LLM_TEMPERATURE", "0"))
        max_tokens = int(source.get("FINTWIN_LLM_MAX_TOKENS", "512"))
        timeout_s = float(source.get("FINTWIN_LLM_TIMEOUT_S", "7"))
        if not 0 <= temperature <= 2:
            raise ValueError("FINTWIN_LLM_TEMPERATURE must be between 0 and 2")
        if not 64 <= max_tokens <= 8192:
            raise ValueError("FINTWIN_LLM_MAX_TOKENS must be between 64 and 8192")
        if not 1 <= timeout_s <= 120:
            raise ValueError("FINTWIN_LLM_TIMEOUT_S must be between 1 and 120")
        return cls(
            base_url=base_url,
            model=model,
            api_key=api_key,
            temperature=temperature,
            max_tokens=max_tokens,
            timeout_s=timeout_s,
        )


def _validate_base_url(base_url: str) -> None:
    parsed = urlparse(base_url)
    local = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    if parsed.scheme != "https" and not (parsed.scheme == "http" and local):
        raise ValueError("FINTWIN_LLM_BASE_URL must use https (http only for localhost)")
    if not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("FINTWIN_LLM_BASE_URL must be a plain origin/path URL")


class _NoRedirect(HTTPRedirectHandler):
    """Never forward the bearer key to a redirect target."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def parse_json_object(content: str) -> dict[str, Any]:
    """Parse a model reply that should be one JSON object, tolerating a code fence."""
    text = content.strip()
    if text.startswith("```"):
        text = text.strip("`").strip()
        if text[:4].lower() == "json":
            text = text[4:]
    try:
        value = json.loads(text)
    except (json.JSONDecodeError, ValueError) as exc:
        raise LlmUnavailable("malformed_json") from exc
    if not isinstance(value, dict):
        raise LlmUnavailable("not_an_object")
    return value


class DeepSeekClient:
    """Calls ``POST {base_url}/chat/completions`` in JSON mode."""

    def __init__(self, config: LlmConfig) -> None:
        self._config = config
        self._opener = build_opener(_NoRedirect)

    def _post(self, payload: dict[str, Any], timeout_s: float) -> dict[str, Any]:
        """POST one chat completion; return the first choice. Failures carry only a category."""
        config = self._config
        request = UrlRequest(
            f"{config.base_url}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers={
                "Authorization": f"Bearer {config.api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )
        try:
            with self._opener.open(request, timeout=timeout_s) as response:
                raw = response.read(_MAX_RESPONSE_BYTES + 1)
        except HTTPError as exc:
            exc.close()
            raise LlmUnavailable(f"http_{exc.code}") from None
        except (URLError, TimeoutError, OSError):
            raise LlmUnavailable("network") from None
        if len(raw) > _MAX_RESPONSE_BYTES:
            raise LlmUnavailable("response_too_large")
        try:
            choice = json.loads(raw.decode("utf-8"))["choices"][0]
            if not isinstance(choice["message"], dict):
                raise TypeError
        except (UnicodeDecodeError, json.JSONDecodeError, KeyError, IndexError, TypeError):
            raise LlmUnavailable("malformed_response") from None
        if choice.get("finish_reason") == "length":
            raise LlmUnavailable("truncated")
        return choice

    def complete_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        max_tokens: int = 700,
        timeout_s: float | None = None,
        tool_choice: str = "auto",
    ) -> ToolReply:
        """OpenAI-compatible function calling (``tools`` + ``tool_choice: auto``).

        The assistant message returns ``tool_calls`` as ``[{id, type: "function", function:
        {name, arguments}}]`` where ``arguments`` is a JSON *string* that may be malformed; it is
        handed on raw. The caller answers each call with a ``role: "tool"`` message carrying the
        same ``tool_call_id``. No JSON mode here: the final answer is plain text.
        """
        config = self._config
        payload: dict[str, Any] = {
            "model": config.model,
            "messages": messages,
            "temperature": config.temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        timeout = timeout_s if timeout_s is not None else config.timeout_s
        with_tools = {**payload, "tools": tools, "tool_choice": tool_choice}
        if tool_choice == "none":
            # A final answer: the model must not see tools at all, or it may write its internal
            # tool-call syntax as text. Keep the history; if the provider refuses a history that
            # holds tool calls without ``tools`` (HTTP 400), retry with ``tool_choice: none``.
            try:
                message = self._post(payload, timeout)["message"]
            except LlmUnavailable as exc:
                if exc.category != "http_400":
                    raise
                message = self._post(with_tools, timeout)["message"]
        else:
            message = self._post(with_tools, timeout)["message"]
        content = message.get("content")
        if content is not None and not isinstance(content, str):
            raise LlmUnavailable("malformed_response")
        raw_calls = message.get("tool_calls") or []
        if not isinstance(raw_calls, list):
            raise LlmUnavailable("malformed_response")
        calls: list[ToolCall] = []
        for item in raw_calls:
            function = item.get("function") if isinstance(item, dict) else None
            if not isinstance(function, dict):
                raise LlmUnavailable("malformed_response")
            call_id, name, arguments = item.get("id"), function.get("name"), function.get("arguments", "")
            if not isinstance(call_id, str) or not call_id or not isinstance(name, str):
                raise LlmUnavailable("malformed_response")
            calls.append(ToolCall(call_id, name, arguments if isinstance(arguments, str) else ""))
        return ToolReply(content=content, tool_calls=tuple(calls))

    def complete_json(self, *, system: str, user: str) -> dict[str, Any]:
        config = self._config
        payload = {
            "model": config.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": config.temperature,
            "max_tokens": config.max_tokens,
            "response_format": {"type": "json_object"},
            "stream": False,
        }
        request = UrlRequest(
            f"{config.base_url}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers={
                "Authorization": f"Bearer {config.api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )
        try:
            with self._opener.open(request, timeout=config.timeout_s) as response:
                raw = response.read(_MAX_RESPONSE_BYTES + 1)
        except HTTPError as exc:
            exc.close()
            raise LlmUnavailable(f"http_{exc.code}") from None
        except (URLError, TimeoutError, OSError):
            raise LlmUnavailable("network") from None
        if len(raw) > _MAX_RESPONSE_BYTES:
            raise LlmUnavailable("response_too_large")
        try:
            body = json.loads(raw.decode("utf-8"))
            choice = body["choices"][0]
            content = choice["message"]["content"]
        except (UnicodeDecodeError, json.JSONDecodeError, KeyError, IndexError, TypeError):
            raise LlmUnavailable("malformed_response") from None
        if choice.get("finish_reason") == "length":
            raise LlmUnavailable("truncated")
        if not isinstance(content, str):
            raise LlmUnavailable("malformed_response")
        return parse_json_object(content)


def client_from_env(env: Mapping[str, str] | None = None) -> JsonChatClient | None:
    config = LlmConfig.from_env(env)
    return DeepSeekClient(config) if config is not None else None
