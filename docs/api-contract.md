# Hợp đồng API v0.1

Mọi trường tiền đều là VND dạng số nguyên. Ngày theo định dạng `YYYY-MM-DD` theo giờ Asia/Ho_Chi_Minh. Lỗi trả về là HTTP 4xx kèm `detail`. Không truyền user ID hoặc session ID trong tham số của tool tài chính; bearer token mới là thứ xác định quyền sở hữu.

| Method | Path | Mục đích |
| --- | --- | --- |
| GET | `/health` | Kiểm tra sống (liveness) |
| POST | `/demo/session` | Tạo snapshot demo riêng biệt; trả về bearer token một lần duy nhất |
| GET/PATCH | `/profile` | Đọc/sửa snapshot của chính mình; PATCH sẽ tăng version |
| POST | `/tools/safe-to-spend` | Mức chi tiêu tối thiểu an toàn phía trên hạn mức dự trữ (reserve), tính đến `horizon_date` |
| POST | `/tools/simulate-purchase` | Mô phỏng mua trả thẳng, trả góp hoặc trì hoãn, kèm chuỗi số liệu theo ngày |
| POST | `/plans/drafts` | Tính lại một kịch bản (scenario) và lưu thành draft đang chờ (pending) |
| POST | `/plans/{draft_id}/confirm` | Xác nhận ghi (commit) rõ ràng; yêu cầu header `Idempotency-Key` |
| GET | `/plans` | Liệt kê các plan đã commit của session hiện tại |
| POST | `/voice/transcribe` | **Đã triển khai (2026-11-30).** Một câu nói (WAV PCM16) → transcript tiếng Việt *chưa tin cậy* + ứng viên số tiền; không gọi tool, không ghi gì. Chi tiết bên dưới. |
| POST | `/agent/turns` | **Đã triển khai (2026-11-30, D14).** Một lượt hội thoại (gõ hoặc transcript): hỏi lại hoặc gọi tool allowlist, trả lời + UI event. Tạo được tối đa một *draft*; không có đường confirm. Chi tiết bên dưới. |
| POST | `/agent/speak` | **Đã triển khai (2026-11-30, D14).** WAV đọc câu trả lời của lượt mới nhất. Chi tiết bên dưới. |

Ví dụ mô phỏng:

```json
{
  "amount_vnd": 25000000,
  "payment_type": "installment",
  "purchase_date": "2026-11-28",
  "horizon_date": "2027-11-01",
  "term_months": 12,
  "total_fees_vnd": 2000000,
  "first_due_date": "2026-12-01"
}
```

Engine yêu cầu phải biết trước tổng phí trả góp và ngày đến hạn đầu tiên. Nó chia đều tổng phí cho các kỳ trả góp, phần dư số nguyên được dồn vào các kỳ trả sớm nhất. Engine **chưa** mô hình hoá lãi kép, trả trước, hoặc chi tiết hợp đồng cho vay. UI phải ghi rõ các giả định này và hỏi người dùng những điều khoản còn thiếu.

Đối với các event UI, dùng `schema_version=1`, `session_id`, `turn_id`, `tool_call_id`, `snapshot_id`, `type`, `payload`. Client phải từ chối bất kỳ event nào có session, turn hoặc snapshot khác với trạng thái hiện tại. Allowlist gồm: `ui.cashflow`, `ui.comparison`, `ui.draft`, `plan.committed`, `tool.failed`.

### `POST /voice/transcribe` (đã triển khai — STT phía server, đường dự phòng/text)

Đây **không** phải `/realtime/session` (provider WebRTC vẫn là đường chính dự kiến). Nó cho phép nói một câu khi chưa có hoặc mất provider realtime, và là bằng chứng đo được cho chất lượng STT tiếng Việt (`evals/asr_bench/`).

- **Request:** bearer app session; `Content-Type: audio/wav`; body là WAV PCM 16-bit mono/stereo, 8–48 kHz, 0,2–30 s, ≤ 6 MB. Không nhận webm/opus/mp3 (browser tự mã hoá WAV 16 kHz — `services/web/src/voice/wav.ts`).
- **Response 200:**

```json
{
  "transcript": "tôi mua điện thoại hai mươi lăm triệu ngay được không",
  "speech_detected": true,
  "amount_candidates_vnd": [25000000],
  "amount_ambiguous": false,
  "amount_unit_missing": false,
  "amount_uncertain": false,
  "amount_alternatives_vnd": [],
  "needs_clarification": [],
  "audio_ms": 2608, "speech_ms": 2120, "processing_ms": 184,
  "engine": "sherpa:sherpa-onnx-zipformer-vi-int8-2025-04-20",
  "trust": "untrusted_transcript"
}
```

- `needs_clarification` ⊆ {`no_speech`, `amount_ambiguous`, `amount_unit_missing`, `amount_uncertain`}. `amount_ambiguous=true` khi câu như "hai năm triệu"/"2 5 triệu" (2,5 hay 25?) — client phải hỏi lại, không đoán.
- `amount_unit_missing=true` (thêm 2026-11-30, additive) khi có số ≥ 100 không kèm nghìn/triệu/k/đồng ("nạp điện thoại năm trăm" — STT hay nuốt chữ "k" cuối câu). Không tính số đếm/đo lường/năm/%. Client hỏi lại đơn vị, không tự thêm "nghìn".
- `amount_uncertain=true` (thêm 2026-11-30, additive): khi câu có số tiền, server nhận dạng lại ở tốc độ ×0,9 và ×1,1; nếu một lần nghe ra số khác thì bật cờ này. `amount_alternatives_vnd` chứa các số khác đó (có thể rỗng nếu lần nhận dạng lại không nghe được số). Client hiện cả hai cách nghe và yêu cầu người dùng sửa; không tự chọn. Tắt bằng `FINTWIN_VOICE_AMOUNT_CHECK=0`. Lý do và số đo: `evals/asr_bench/DECISIONS.md` D13.
- `amount_candidates_vnd` chỉ là gợi ý để hiển thị; **số tiền đi vào tool vẫn phải qua request typed + Pydantic `strict=True`** như mọi input khác. Transcript là input không tin cậy (AGENTS.md).
- **Lỗi:** 401 thiếu/sai bearer (trước mọi xử lý audio) · 413 quá 6 MB hoặc quá 30 s · 415 sai `Content-Type`/không phải WAV PCM16 · 422 ngắn hơn 0,2 s · 429 vượt `FINTWIN_VOICE_RATE_LIMIT` (mặc định 30 lần/60 s **mỗi session**) · 503 server chưa cài extra `voice` hoặc chưa có model (các route khác không bị ảnh hưởng).
- **Riêng tư:** không lưu audio/transcript, không ghi `audit_events`, không log nội dung.

### `POST /agent/turns` (đã triển khai — hội thoại, đường text và voice chung một router)

- **Request:** bearer app session; JSON `{"input_text": str (1–500), "heard_alternatives_vnd": [int > 0] (≤ 3, mặc định []), "from_voice": bool (mặc định false)}`. Trường lạ → 422; không nhận `session_id`/`user_id`. `heard_alternatives_vnd` lấy từ `amount_alternatives_vnd` của `/voice/transcribe` và chỉ khiến trợ lý hỏi "X hay Y?", không bao giờ được dùng làm số tiền. `from_voice=true`: câu không hiểu được sẽ được hỏi lại ("nói lại giúp mình") thay vì trả lời bằng hướng dẫn chung.
- **Response 200:**

```json
{
  "turn_id": 3,
  "assistant_text": "Nếu trả thẳng 25.000.000 đ ngay: Có lúc số dư chỉ còn 2.000.000 đ, thấp hơn quỹ dự phòng 13.000.000 đ. Bạn muốn thử trả góp hoặc hoãn mua không?",
  "speech_text": "Nếu trả thẳng 25 triệu đồng ngay: ...",
  "events": [{"schema_version": 1, "session_id": "...", "turn_id": 3, "tool_call_id": "...", "snapshot_id": "...", "type": "ui.cashflow", "payload": {"source": "simulate_purchase", "...": "..."}}],
  "awaiting": [],
  "tools_called": ["simulate_purchase"]
}
```

- `turn_id` tăng theo session (server cấp). Client chỉ nhận event có `(session_id, turn_id, snapshot_id)` khớp lượt hiện tại (`state/events.ts`). `awaiting` ⊆ {`amount_choice`, `amount_vnd`, `term_months`, `total_fees_vnd`, `first_due_date`, `defer_date`}: những gì trợ lý vừa hỏi.
- **Tool allowlist** (`agent/tools.py`): `get_financial_summary`, `simulate_purchase`, `compare_options`, `optimize_goals`, `create_plan_draft`, `list_plans`. Mỗi tool chạy đúng request model + logic của route công khai tương ứng, session lấy từ bearer; tối đa 3 lời gọi mỗi lượt. **Không có tool confirm/restore**: `ui.draft` chỉ là bản nháp, lưu cần click `POST /plans/{draft_id}/confirm`.
- Số tiền trong `assistant_text` chỉ lấy từ kết quả tool hoặc từ số người dùng đã nói. Trả góp thiếu kỳ hạn/phí/kỳ đầu → hỏi lại, không tự điền.
- Ngữ cảnh ("phương án vừa rồi") lưu trong RAM theo session; bị bỏ khi snapshot đổi. Không lưu/log transcript.
- **Lỗi:** 401 thiếu/sai bearer · 422 sai shape · 429 vượt `FINTWIN_AGENT_RATE_LIMIT` (mặc định 60 lượt/60 s mỗi session).

### `POST /agent/speak` (đã triển khai — câu trả lời bằng giọng nói)

- **Request:** bearer; JSON `{"turn_id": int}`. Chỉ đọc `speech_text` của **lượt mới nhất** do server viết; lượt cũ → 409. Không nhận text tuỳ ý.
- **Response 200:** `audio/wav` (PCM16), `Cache-Control: no-store`.
- **503** khi server không có engine TTS (gói `piper-tts` là GPL nên không nằm trong dependency, chỉ thêm khi chạy local) hoặc thiếu model (`fetch_models --tts`); client chuyển sang giọng trình duyệt hoặc chỉ hiện chữ. 429 dùng chung `FINTWIN_VOICE_RATE_LIMIT`.

API cục bộ hiện **chưa có** endpoint cấp credential cho voice công khai. Chỉ thêm endpoint này sau khi đã có spike chọn provider, và phải bảo vệ bằng xác thực, giới hạn tốc độ theo từng session, và mức trần chi phí (spend cap).

## Đề xuất v0.2 cho kế hoạch release (CHƯA triển khai)

Ba track triển khai theo [`release-plan-be.md`](release-plan-be.md), [`release-plan-fe.md`](release-plan-fe.md), [`release-plan-ai.md`](release-plan-ai.md). Bảng này khóa hướng giao diện để FE/AI không tự phát minh route; phải cập nhật schema chi tiết và test contract trước khi code các endpoint. Những route ở bảng v0.1 phía trên mới là hiện trạng.

| Method | Path dự kiến | Request → response / lỗi quan trọng |
| --- | --- | --- |
| GET | `/readyz` | Readiness cho Docker/orchestrator: 200 khi DB và migration version dùng được; 503 khi chưa sẵn sàng. `/health` vẫn là liveness. |
| POST | `/profile/drafts` | Body chứa thay đổi balance/reserve/cashflow items/goals đã validate → `draft_id`, `base_version`, `snapshot_id`, `preview`, `status=pending`. Không đổi profile. |
| POST | `/profile/drafts/{draft_id}/confirm` | Header `Idempotency-Key`; transaction kiểm owner/version → receipt `profile_snapshot_id`, `version`, `status=committed`. Replay cùng key cùng draft trả cùng receipt; draft cũ/key khác draft → 409. |
| POST | `/tools/financial-summary` | `horizon_date` → `snapshot_id`, `as_of`, `balance_vnd`, `reserve_vnd`, `available_vnd`, `shortfall_vnd`, `minimum_balance_vnd`, `series`. Dùng cùng engine `safe_to_spend`. |
| POST | `/tools/compare-options` | `scenario_ids[]` (tối thiểu 2) + `horizon_date` → `snapshot_id`, các phương án và đánh đổi. Từ chối scenario ngoài session/khác snapshot hoặc horizon. |
| POST | `/tools/optimize-goals` | `goal_ids[]`, ràng buộc/deadline typed → `snapshot_id`, `feasible`, `allocation`, `unmet_goals`, `reason`; không âm thầm hạ reserve. |
| POST | `/plans/{plan_id}/restore-drafts` | **Đã triển khai (B07.3).** Tạo draft (`kind='restore'`) từ plan cũ thuộc session hiện tại; 404 nếu plan thuộc phiên khác hoặc không tồn tại, không tiết lộ cái nào. Không sửa plan cũ. Dùng lại `POST /plans/{draft_id}/confirm` sau click UI để append phiên bản mới (`plans.previous_plan_id` trỏ về plan cũ). |
| POST | `/realtime/session` | Bearer app session + `sdp_offer` → `sdp_answer` và ID phiên nội bộ; backend trao đổi SDP với provider và giữ API key gốc. Rate limit/quota. Tên field provider cụ thể nằm trong adapter, không lộ qua contract này. |
| POST | `/agent/turns` | **Đã triển khai** — xem mục riêng phía trên. |

`POST /tools/simulate-purchase` (B05.3) và `POST /tools/optimize-goals` (B06.3) đã trả `scenario_id` do server tạo; mọi scenario chỉ đọc được bởi owner cùng session (`ScenarioNotFound` → 404, không tiết lộ tồn tại hay không). `PATCH /profile` đã bị xoá hoàn toàn (B04), không còn route này để bypass xác nhận.

**Đã triển khai (B07.1):** `POST /plans/drafts` nhận `PlanDraftRequest` (`scenario_id`, `note`, `base_snapshot_id`, `base_version`) — đây là cắt đứt tương thích ngược (hard cutover) khỏi shape `PurchaseRequest` phẳng cũ, không giữ song song hai shape (cùng tiền lệ B04 xoá hẳn `PATCH /profile`; xem `HANDOFF.md` cho lý do: chưa có call site FE nào phụ thuộc shape cũ). Server đọc lại scenario thuộc owner (`get_scenario`), kiểm `base_snapshot_id`/`base_version` khớp snapshot/version hiện tại (409 nếu cũ) và kiểm `scenario.snapshot_id` khớp snapshot hiện tại (409 nếu scenario đã tính từ snapshot cũ) trước khi lưu draft — `preview` luôn được tính lại từ scenario đã lưu trên server, không bao giờ tin số tiền client gửi lại. Route chỉ tạo được draft; không có tool nào xác nhận (confirm) được gọi từ model. Test: `tests/test_api.py` (`test_plan_draft_rejects_scenario_owned_by_another_session`, `test_plan_draft_rejects_scenario_from_a_stale_snapshot`, `test_plan_draft_rejects_stale_base_version_at_creation`, `test_plan_draft_preview_is_rederived_from_the_stored_scenario`). Provider key chỉ được cấp lúc container chạy qua secret store; không nằm trong Docker image hay response browser.

Mọi phép ghi (kể cả sửa hồ sơ và khôi phục plan) là **draft → click/tap xác nhận trong UI → transaction idempotent → receipt**. Không có tool AI cho confirm. Trả góp thiếu `term_months`, `total_fees_vnd` hoặc `first_due_date` phải hỏi lại/422; không tự suy ra phí. Event UI chỉ dùng allowlist v0.1, mang đủ `(session_id, turn_id, snapshot_id)` và bị loại nếu cũ.

### Wire shape v0.2 để BE/FE/AI triển khai

Tính đến B07: `ProfileDraftRequest`/`ProfileDraftResponse` (B04), `ScenarioResult` (B05/B06), `PlanDraftRequest`/`PlanDraftResponse` và `POST /plans/{plan_id}/restore-drafts` (B07.1/B07.3) đã triển khai đúng shape dưới đây. `OptimizeGoalsRequest` vẫn lệch (xem B06's handoff note: route hiện chỉ nhận `{horizon_date}`, tối ưu toàn bộ goal trong snapshot, không nhận `goal_ids[]`) và `CompareOptionsResult`/`realtime`/`agent` vẫn chưa triển khai.

Các object dưới đây dùng `snake_case` nguyên dạng trên wire. Trường tiền là JSON integer VND, không nhận số thực/chuỗi; ngày là `YYYY-MM-DD` theo lịch Asia/Ho_Chi_Minh. Mọi request có bearer app session; server tự suy owner. Không có `session_id` trong body. Trường không biết bị từ chối bằng 422.

| Object | Trường bắt buộc | Quy tắc |
| --- | --- | --- |
| `CashflowItemInput` | `kind` (`income` hoặc `expense`), `amount_vnd` (>0), `due_date`, `label` | `recurrence` mặc định `none`, chỉ `none` hoặc `monthly`; `essential` mặc định false. `due_date` không trước `as_of`. |
| `GoalInput` | `name`, `target_vnd` (>0), `funded_vnd` (>=0), `deadline`, `priority` (1..5) | `funded_vnd <= target_vnd`; `hard_deadline` mặc định false. |
| `ProfileDraftRequest` | `balance_vnd` (>=0), `reserve_vnd` (>=0), `as_of`, `items[]`, `goals[]` | Gửi **toàn bộ** hồ sơ mới, không phải patch một phần; client lấy snapshot hiện tại rồi chỉnh form. `base_snapshot_id` và `base_version` bắt buộc để chống ghi đè. |
| `ProfileDraftResponse` | `draft_id`, `status=pending`, `base_snapshot_id`, `base_version`, `preview` | `preview` là hồ sơ đầy đủ đã validate; tạo draft không đổi `GET /profile`. |
| `ScenarioResult` | `scenario_id`, `snapshot_id`, `assumptions`, `result`, `created_at` | `result` chứa shape hiện tại của simulate-purchase, không đổi tên trường tiền. Mọi scenario chỉ đọc được bởi owner cùng session. |
| `PlanDraftRequest` | `scenario_id`, `note` (có thể rỗng, tối đa 500 ký tự), `base_snapshot_id`, `base_version` | **Đã triển khai (B07.1).** Server đọc scenario thuộc owner, tính/kiểm lại theo snapshot/version; không nhận số tiền do model tự gắn vào plan. `note` không bao giờ được ghi vào `audit_events` (free text, có thể chứa PII). |
| `PlanDraftResponse` | `draft_id`, `status=pending`, `base_snapshot_id`, `base_version`, `preview` | `preview` là kết quả đã xác minh và giả định cần hiện trong UI trước click (`scenario_id`, `assumptions`, `result` của scenario đã lưu). |
| `Receipt` | `draft_id`, `status=committed`, `version`, `committed_at` | Profile receipt thêm `profile_snapshot_id`; plan receipt thêm `plan_id`. Replay cùng key/draft trả **cùng toàn bộ receipt**, kể cả `committed_at` (B07.2: sửa lỗi route cũ tính lại `committed_at` mới mỗi lần replay thay vì trả giá trị đã lưu — nay cả hai route confirm đều lưu `committed_at` trong receipt idempotency và trả lại đúng giá trị đó). |

`POST /tools/simulate-purchase` v0.2 giữ request v0.1 và trả `ScenarioResult`; `POST /tools/compare-options` nhận `scenario_ids` (2..5) và `horizon_date`, từ chối scenario khác session/snapshot/horizon bằng 404 hoặc 409 như bảng lỗi dưới. `POST /tools/optimize-goals` trả `scenario_id` cho kết quả tối ưu để dùng chung PlanDraftRequest. `GET /profile` trả snapshot đang hiệu lực gồm `items[]`, `goals[]` và `version`.

| Trường hợp | HTTP | Ý nghĩa |
| --- | --- | --- |
| Không có/sai/hết hạn bearer | 401 | Không tạo draft, không gọi provider. |
| Draft/scenario/plan thuộc phiên khác | 404 | Không tiết lộ object có tồn tại hay không. |
| Snapshot/version cũ, replay key cho draft khác, scenario khác snapshot/horizon | 409 | Client refetch profile/scenario rồi yêu cầu người dùng xem lại. |
| Input sai kiểu/thiếu điều khoản trả góp/horizon sai | 422 | Không tính hoặc lưu dữ liệu đầu vào không hợp lệ. |
| Vượt quota/rate limit | 429 | Không tự retry write với key mới. |

`GET /readyz` chỉ trả `{"status":"ready"}` khi DB kết nối và migration ở version code yêu cầu; nếu không trả 503. `GET /health` tiếp tục là liveness không phụ thuộc DB. Các route này không trả thông tin secret, tên bảng hay dữ liệu tài chính.
