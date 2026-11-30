# Tiến độ: DeepSeek planner cho `/agent/turns`

File này cho phép một phiên làm việc mới tiếp tục đúng chỗ dừng. Cập nhật sau mỗi giai đoạn.

## Phạm vi đã chốt với chủ dự án (2026-12-01)

- Chỉ làm phần suy luận AI của `POST /agent/turns`. Không đụng voice input/output (STT, TTS, WebRTC, `/voice/transcribe`, `/agent/speak`), deploy HTTPS hay hồ sơ nộp bài.
- DeepSeek chỉ được gọi khi bộ luật deterministic không hiểu câu (`unknown`, hoặc purchase còn thiếu dữ kiện).
- Bỏ engine hội thoại D14 (`agent/conversation.py`, `nlu.py`), để DeepSeek thay.
- Nhánh `feat/deepseek-planner` tạo từ `origin/main`. Commit local sau mỗi giai đoạn, không push.
- Quy trình mỗi giai đoạn: suy nghĩ và ghi quyết định → code → rà soát (review diff, pytest, ruff) lặp đến khi sạch → commit.

## Trạng thái

| GĐ | Nội dung | Trạng thái |
| --- | --- | --- |
| 0 | Nhánh, baseline, file tiến độ | Xong |
| 1 | Gỡ engine D14 | Xong (không cần thao tác, xem quyết định Q1) |
| 2 | Client DeepSeek `agent/llm_client.py` | Chưa làm |
| 3 | Lớp hiểu câu `agent/llm_nlu.py` | Chưa làm |
| 4 | Nối vào `/agent/turns` | Chưa làm |
| 5 | Test với LLM giả, suite đầy đủ, smoke với key thật | Chưa làm |
| 6 | Docs: api-contract, codemap, release-plan-ai, README, HANDOFF | Chưa làm |

Baseline GĐ0 trên `origin/main` (90edcef): `uv run --frozen --extra dev python -m pytest -q` → 292 passed, 9 skipped. `ruff check .` → sạch.

## Nhật ký quyết định

- **Q1 — D14 không tồn tại trên `main`.** `agent/conversation.py`, `nlu.py`, `state.py`, `replies.py`, `tools.py`, các route voice và `tests/test_agent.py`/`test_voice_api.py` chỉ có trên nhánh `feat/voice-input-pipeline` (commit ab560c8). Nhánh này tạo từ `main` nên không có gì để gỡ. 38 failed/13 errors quan sát trước đó là kết quả của lần merge `main` vào nhánh voice (7d72f8d): `app.py` của `main` không còn nhận `voice_pipeline` và bắt buộc `snapshot_id`. Việc đó thuộc người làm voice; ghi lại trong HANDOFF.
- **Q2 — Gốc nhánh là `origin/main`, không phải `origin/master`.** `origin/master` là merge PR #1 cũ, thiếu 2 commit mới nhất của `main`. Đã bỏ upstream để tránh push nhầm.
