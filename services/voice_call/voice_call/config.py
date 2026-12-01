"""Cấu hình từ biến môi trường.

LLM dùng lại đúng biến của API (`FINTWIN_LLM_*`, `FINTWIN_DEEPSEEK_API_KEY`) để khi nối vào
không cần cấu hình thứ hai. `FINTWIN_VOICE_LLM_*` (nếu đặt) ghi đè riêng cho cuộc gọi, ví dụ
dùng model nhanh hơn cho giọng nói.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

SERVICE_DIR = Path(__file__).resolve().parents[1]
ZIPFORMER_MODEL_NAME = "sherpa-onnx-zipformer-vi-int8-2025-04-20"
DEFAULT_BASE_URL = {
    "deepseek": "https://api.deepseek.com",
    "openai": "https://api.openai.com/v1",
}
DEFAULT_MODEL = {"deepseek": "deepseek-chat", "openai": "gpt-5.4-mini"}


def _env(*names: str, default: str = "") -> str:
    for n in names:
        v = os.environ.get(n)
        if v:
            return v
    return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    llm_provider: str = field(default_factory=lambda: _env(
        "FINTWIN_VOICE_LLM_PROVIDER", "FINTWIN_LLM_PROVIDER", default="deepseek"))
    llm_model: str = ""
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_timeout_s: float = field(default_factory=lambda: _float("FINTWIN_LLM_TIMEOUT_S", 20.0))
    llm_max_tokens: int = 160
    # TTS: auto = GPU nếu có CUDA, ngược lại CPU int8 (cần AVX-VNNI) hoặc fp32
    tts_engine: str = field(default_factory=lambda: _env("FINTWIN_VOICE_TTS_ENGINE", default="auto"))
    tts_threads: int = 6
    stt_threads: int = 4
    models_dir: Path = field(default_factory=lambda: Path(
        _env("FINTWIN_VOICE_MODELS_DIR", default=str(SERVICE_DIR / "models"))))
    # Lượt nói: VAD báo "có thể xong" sau soft giây im lặng (bắt đầu soạn trước),
    # chốt lượt sau hard giây im lặng (mặc định 1 s, theo yêu cầu sản phẩm).
    soft_silence_s: float = field(default_factory=lambda: _float("FINTWIN_VOICE_SOFT_SILENCE_S", 0.35))
    hard_silence_s: float = field(default_factory=lambda: _float("FINTWIN_VOICE_HARD_SILENCE_S", 1.0))
    # graceful: người dùng chen → câu bot đang đọc được đọc hết, câu chưa đọc bị bỏ (âm thanh nối tiếp).
    # hard: im ngay lập tức (chỉ dùng khi có tai nghe/AEC tốt).
    interjection_policy: str = field(default_factory=lambda: _env(
        "FINTWIN_VOICE_INTERJECTION", default="graceful"))
    barge_gate_s: float = 0.25
    fillers: bool = True
    out_sample_rate: int = 24_000      # audio gửi về client (PCM16 mono)
    max_sessions: int = 2              # 1 GPU 4 GB: giới hạn cuộc gọi đồng thời
    session_ttl_s: float = 120.0       # phiên tạo xong mà không kết nối WebSocket trong thời gian này bị hủy

    def __post_init__(self):
        p = self.llm_provider
        object.__setattr__(self, "llm_model", self.llm_model or _env(
            "FINTWIN_VOICE_LLM_MODEL", "FINTWIN_LLM_MODEL", default=DEFAULT_MODEL.get(p, "")))
        object.__setattr__(self, "llm_base_url", self.llm_base_url or _env(
            "FINTWIN_VOICE_LLM_BASE_URL", "FINTWIN_LLM_BASE_URL", default=DEFAULT_BASE_URL.get(p, "")))
        key_envs = {"deepseek": ("FINTWIN_DEEPSEEK_API_KEY",), "openai": ("OPENAI_API_KEY",)}
        object.__setattr__(self, "llm_api_key", self.llm_api_key or _env(
            "FINTWIN_VOICE_LLM_API_KEY", *key_envs.get(p, ())))

    @property
    def zipformer_dir(self) -> Path:
        return self.models_dir / ZIPFORMER_MODEL_NAME

    @property
    def vad_model(self) -> Path:
        return self.models_dir / "silero_vad.onnx"


def load_dotenv(path: Path) -> None:
    """Đọc file .env đơn giản (không ghi đè biến đã có). Không log giá trị."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
