# services/voice_call — cuộc gọi hội thoại 2 chiều theo vai

Service độc lập (không sửa `services/api`, `services/web`). Thiết kế, số đo và cách nối: [docs/voice-call.md](../../docs/voice-call.md).

## Chạy

```bash
cd services/voice_call
./scripts/download_models.sh                 # Zipformer-vi + Silero VAD → models/ (gitignored)
uv sync --extra cuda --extra local           # GPU; bỏ --extra cuda để chạy TTS trên CPU (ONNX int8)
# LLM: dùng .env gốc của contest (FINTWIN_LLM_*, FINTWIN_DEEPSEEK_API_KEY)
uv run python -m voice_call.cli --persona me_chong --profile standard   # gọi thử bằng mic + loa (đeo tai nghe)
uv run python -m voice_call.sim --n 3                                    # đo latency bằng kịch bản tự động
uv run uvicorn voice_call.server:app --host 127.0.0.1 --port 8020        # API + WebSocket
```

Biến môi trường tùy chọn: `FINTWIN_VOICE_LLM_PROVIDER|MODEL|BASE_URL|API_KEY` (ghi đè LLM riêng cho cuộc gọi), `FINTWIN_VOICE_TTS_ENGINE` (`auto|turbo-gpu|turbo-int8|turbo-fp32`), `FINTWIN_VOICE_HARD_SILENCE_S` (mặc định 1.0), `FINTWIN_VOICE_SOFT_SILENCE_S` (0.35), `FINTWIN_VOICE_INTERJECTION` (`graceful|hard`), `FINTWIN_VOICE_MODELS_DIR`.

## Kiểm tra (không cần GPU/model/key)

```bash
# từ thư mục gốc contest, dùng môi trường dev sẵn có
uv run --frozen --extra dev python -m pytest services/voice_call/tests -q
uv run --frozen --extra dev ruff check services/voice_call
```

## Module

| File | Vai trò |
|---|---|
| `config.py` | Đọc cấu hình; dùng lại biến `FINTWIN_LLM_*` của API |
| `personas.py` | 5 vai: giọng VieNeu, phong cách, câu chào, câu đệm theo ý định |
| `facts.py` | `FactsProvider` (điểm nối), facts tất định từ seed demo, chuyển số/ngày sang dạng nói |
| `prompts.py` | MỘT system prompt ngắn + ghi chú từng lượt |
| `text.py` | Chuẩn hóa tiếng lóng tiền, gom token thành câu, so khớp vọng âm |
| `llm.py` | Streaming tương thích OpenAI (DeepSeek mặc định), hủy giữa chừng, đo TTFT; `ScriptedLLM` cho test |
| `stt.py` | Lọc ù, Silero VAD (pre-roll), Zipformer-vi |
| `tts.py` | VieNeu v3 Turbo (GPU/CPU), sinh batch cho lời mở đầu/câu đệm; `FakeTTS` cho test |
| `audio_out.py` | Hàng phát FIFO duy nhất (không chồng tiếng), sink loa/WebSocket/mô phỏng |
| `conversation.py` | `CallSession`: mở đầu soạn sẵn, chốt lượt 1 s, soạn trước, chen ngang graceful, câu đệm, đo latency |
| `server.py` | FastAPI router `/voice-call/*` + WebSocket |
| `cli.py`, `sim.py` | Gọi thử local; đo bằng kịch bản tự động |
