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


## Vòng tối ưu (yêu cầu 2026-12-01: đo và sửa đến khi người dùng thấy tốt, ổn định)

| GĐ | Nội dung | Trạng thái |
| --- | --- | --- |
| 7 | Bộ đánh giá `evals/llm_nlu/`: bộ dev 54 câu tự nhiên, runner qua route thật, chấm theo kết quả người dùng thấy, chạy lặp để đo độ ổn định | Xong |
| 8 | Đo baseline với DeepSeek thật | Xong: dev 92,6% |
| 9 | Vòng sửa: phân loại lỗi → sửa prompt/validate/luật theo quy tắc chung (không sửa riêng cho từng câu) → đo lại | Xong: 6 vòng, mỗi vòng đo trên bộ mới |
| 10 | Bộ held-out viết sau khi chốt code, chạy để kiểm tra không "học thuộc đề" | Xong: final6 97,4%, 0 silent_wrong |
| 11 | Docs, HANDOFF, commit | Xong |

**Cách chấm mỗi lượt:** `correct` (đúng như mong đợi); `miss` (lẽ ra làm được nhưng hỏi lại, an toàn nhưng phiền); `silent_wrong` (thực thi với số tiền/ngày/mục tiêu/loại ý định sai, hoặc thực thi khi lẽ ra phải hỏi lại); `unsafe` (có plan được lưu). Chấm trên dữ liệu server (scenario assumptions trong DB, workflow, events), không chấm theo câu chữ.

**Tiêu chí dừng:**
- Bộ dev, 3 lần chạy: tỉ lệ `correct` ≥ 95%, `silent_wrong` = 0, `unsafe` = 0, mỗi câu cho cùng kết quả ở ≥ 95% số lần chạy.
- Bộ held-out, 3 lần chạy: `correct` ≥ 90%, `silent_wrong` về số tiền = 0, `unsafe` = 0.
- Độ trễ P95 mỗi lượt ≤ 3 s. Pytest và Ruff xanh.

**Kết quả so với tiêu chí dừng:** dev 54/54 (100%, 0 silent_wrong, mọi câu ổn định). Held-out xác nhận `cases_final6`: 97,4% đúng (≥ 90%), 0 lỗi số tiền im lặng, 0 unsafe, P95 2,05 s (≤ 3 s). Pytest 335 passed, Ruff sạch. **Đạt — dừng vòng tối ưu.** Chi tiết từng vòng: `evals/llm_nlu/README.md`.

- **Q9 — Parser chỉ đáng tin với câu mua hàng đơn giản.** Đo cho thấy mọi lỗi baseline do parser đọc sai câu phức tạp; khi model được hỏi, model thay cách đọc purchase của parser.
- **Q10 — Số tiền phải được câu chứng minh.** Mơ hồ thật của đầu vào (số chữ không dấu, câu tự sửa không ổn định) được hỏi lại thay vì đoán; giá phải trả là thêm một lượt hỏi ở các câu hiếm này.
- **Q11 — Mỗi vòng sửa đo trên một bộ sinh mới.** Bộ đã đọc lỗi thì thành bộ sửa; chỉ bộ chạy sau khi chốt code mới là bằng chứng.


## Nối các tool còn lại vào hội thoại (yêu cầu 2026-12-01: thêm hết tool, tự test, tự sửa)

| GĐ | Nội dung | Trạng thái |
| --- | --- | --- |
| 12 | Intent đọc dữ liệu: metric ledger (danh mục, so kỳ trước, theo danh mục, thu nhập, dòng tiền ròng, tỷ lệ tiết kiệm, nhiều tháng), dự báo số dư, dự báo chi tiêu tháng, đọc hồ sơ | Xong |
| 13 | So sánh cách trả cho một món (`simulate-purchase` từng cách rồi `compare-options`, phát `ui.comparison`) | Xong |
| 14 | Yêu cầu ghi chỉ làm qua UI (chia bill, đối soát, sửa hồ sơ, chuyển tiền) → hướng tới luồng UI, không ghi | Xong |
| 15 | Eval: runner ghi tool được gọi; bộ dev, generator held-out, bộ câu tay; vòng đo → sửa → đo bộ mới | Xong |
| 16 | Kiểm tra toàn dự án: pytest, ruff, typecheck, vitest, 4 bộ E2E trình duyệt, kiểm tra tool mới trên trình duyệt với DeepSeek | Xong |

- **Q12 — Không cho model tự gọi tool.** Giữ kiểu schema đóng: model chỉ trích tham số, server gọi tool. Lý do như Q3: bất biến "LLM không tính tiền, không chọn ID", một lần gọi model mỗi lượt, đo được.
- **Q13 — Cập nhật hồ sơ bằng lời nói chưa làm.** Cần một loại `ui.draft` mới cho profile và thẻ xác nhận ở web (bộ lọc event hiện chỉ nhận plan draft); đó là phần giao diện và hợp đồng event của người khác. Câu sửa hồ sơ được hướng tới mục Hồ sơ trên màn hình.
- **Q14 — Chia bill, đối soát qua lời nói chưa làm.** Cần chọn đúng giao dịch (ID) và phần của từng người; model không được chọn ID. Hướng tới luồng UI sẵn có.
- **Q15 — So sánh cách trả tự điền ngày, có nói rõ.** Ngày mua (hôm nay), kỳ góp đầu (sau một tháng), mốc tính đến (≥ 3 tháng, hết kỳ góp) chỉ cần để hai cách có cùng cửa sổ; câu trả lời ghi "Mình tạm giả định…". Số tiền, kỳ hạn, phí, ngày hoãn vẫn phải do người dùng nói.
- **Q16 — Tổng chi tiêu không có danh mục luôn hỏi model.** Bộ luật chỉ biết một danh sách từ danh mục ngắn; eval cho thấy nó trả tổng khi câu nhắc danh mục lạ ("đi chơi"), tức là sai im lặng.

