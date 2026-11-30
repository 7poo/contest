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
| 2 | Client DeepSeek `agent/llm_client.py` | Xong (7683797) |
| 3 | Lớp hiểu câu `agent/llm_nlu.py` | Xong (7683797) |
| 4 | Nối vào `/agent/turns` | Xong (7683797) |
| 5 | Test với LLM giả, suite đầy đủ, smoke với key thật | Xong: 321 passed, smoke 10/10 |
| 6 | Docs: api-contract, codemap, release-plan-ai, README, HANDOFF | Xong |

Baseline GĐ0 trên `origin/main` (90edcef): `uv run --frozen --extra dev python -m pytest -q` → 292 passed, 9 skipped. `ruff check .` → sạch.

## Nhật ký quyết định

- **Q1 — D14 không tồn tại trên `main`.** `agent/conversation.py`, `nlu.py`, `state.py`, `replies.py`, `tools.py`, các route voice và `tests/test_agent.py`/`test_voice_api.py` chỉ có trên nhánh `feat/voice-input-pipeline` (commit ab560c8). Nhánh này tạo từ `main` nên không có gì để gỡ. 38 failed/13 errors quan sát trước đó là kết quả của lần merge `main` vào nhánh voice (7d72f8d): `app.py` của `main` không còn nhận `voice_pipeline` và bắt buộc `snapshot_id`. Việc đó thuộc người làm voice; ghi lại trong HANDOFF.
- **Q2 — Gốc nhánh là `origin/main`, không phải `origin/master`.** `origin/master` là merge PR #1 cũ, thiếu 2 commit mới nhất của `main`. Đã bỏ upstream để tránh push nhầm.
- **Q3 — LLM là bộ trích ý định, không phải agent gọi tool.** Model trả một JSON trong schema đóng; server chuyển thành `TextIntent`/`PlanningCommand` và chạy nhánh cũ. Lý do: giữ nguyên mọi kiểm tra tiền, snapshot và confirm; một lần gọi mỗi lượt nên không cần `FINTWIN_LLM_MAX_TOOL_CALLS_PER_TURN` (đã bỏ khỏi `.env.example`).
- **Q4 — Parser thắng, model chỉ điền chỗ trống.** Model không đổi được loại intent parser đã nhận ra; ngoại lệ duy nhất là purchase chưa có số tiền được nhường cho planning (marker "lập kế hoạch" của parser mua hàng hay bắt nhầm câu lập kế hoạch mục tiêu).
- **Q5 — Model không thấy ID/số dư.** Chỉ gửi `today`, `planning_in_progress`, `goal_names`, `user_text`; mục tiêu khớp theo đúng tên ở server.
- **Q6 — Ngân sách gọi model toàn tiến trình** (mặc định 60/phút). Giới hạn theo phiên không đủ vì ai cũng mở thêm phiên demo được.
- **Q7 — Không thêm dependency.** Dùng `urllib` như `realtime_routes.py`; chạy local bằng `uv run --env-file .env` vì `uvicorn --env-file` cần `python-dotenv` không có trong lock.
- **Q8 — Compose truyền `FINTWIN_LLM_*`, mặc định tắt.** Key chỉ vào container lúc chạy. Deploy vẫn ngoài phạm vi.

## Kết thúc

Toàn bộ GĐ0–GĐ6 đã xong trên nhánh `feat/deepseek-planner`, commit local, chưa push. Cron tự làm tiếp đã được xóa.
