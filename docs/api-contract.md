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
| POST | `/agent/turns` | Text fallback: `input_text` → `turn_id`, `assistant_text`, `events[]` theo cùng tool router; server gắn session và turn. Không nhận `session_id`/`user_id` từ body. |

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

## Đề xuất v0.3 — tầng mở rộng (CHƯA triển khai)

Theo kế hoạch ở [`docs/release-plan-intelligence.md`](release-plan-intelligence.md) và kiến trúc ở [`docs/architecture-intelligence-layers.md`](architecture-intelligence-layers.md) (IL01/IL02/IL03). Khóa trước ở đây để Finance/Backend-data/AI không tự phát minh shape khác nhau khi mỗi bên bắt đầu code song song; bảng v0.1/v0.2 phía trên vẫn là hiện trạng/đề xuất đã chốt trước đó, không đổi gì ở đó.

| Method | Path dự kiến | Request → response / lỗi quan trọng |
| --- | --- | --- |
| POST | `/tools/query-metric` | **Đã triển khai (Backend/data — route wiring vào `app.py`).** `metric` (str), `filters` (dict[str,str], mặc định `{}`), `period`, `compare?` (str, tuỳ chọn) → toàn bộ field của `semantic.registry.MetricResult`: `session_id`, `snapshot_id`, `metric`, `value`, `unit` (`vnd` hoặc `ratio`), `period`, `period_start`, `period_end`, `filters`, `compare_period`, `compare_value`, `delta`. Response thực tế rộng hơn 5 field tóm tắt ở trên (được giữ nguyên làm tài liệu lịch sử) vì `compare`/`delta` không có chỗ trả về nếu chỉ dùng đúng 5 field đó — xem `docs/codemap.md`'s mục `app.py` cho ghi chú lệch này. Semantic Layer nội bộ (IL01) sinh SQL tham số hoá; route này là **tool allowlist mới cho model**, không phải lối tắt SQL — input không hợp lệ (metric/category lạ, period sai định dạng) → 422 (`SemanticLayerError` → `HTTPException`), không âm thầm bỏ qua filter. `session_id` chỉ lấy từ bearer (`current_session()`), không nhận từ body. Đọc-chỉ (`engine.connect()`), không ghi `audit_events`, không có tool confirm. Test: `tests/test_api.py` (`test_query_metric_matches_hand_verified_fixture`, `test_query_metric_rejects_unknown_metric_category_and_malformed_period`, `test_query_metric_requires_bearer`, `test_query_metric_and_forecast_cashflow_are_session_isolated`). |
| POST | `/tools/forecast-cashflow` | **Đã triển khai (Backend/data — route wiring vào `app.py`).** `horizon_date` → `snapshot_id`, `as_of`, `horizon_date`, `basis`, `series[]` mỗi điểm có `date`, `median_vnd`, `p10_vnd`, `p90_vnd`. Không bao giờ trả một con số duy nhất không kèm khoảng bất định (IL02). `basis` hôm nay luôn `"synthetic"` (chưa có đường code tạo `"historical"` — xem `forecasting.py`'s module docstring); FE/voice phải hiển thị/nói khác nhau tuỳ `basis`, không trình bày synthetic như đã đo thật. `session_id` chỉ lấy từ bearer. Đọc-chỉ, **không lưu scenario/plan nào** (khác `/tools/simulate-purchase`) — kết quả chỉ để hiển thị/giải thích, không tham chiếu lại bằng id. horizon trước `as_of` → 422. Test: `tests/test_api.py` (`test_forecast_cashflow_series_band_contains_median_and_rejects_past_horizon`, `test_forecast_cashflow_requires_bearer`, `test_query_metric_and_forecast_cashflow_are_session_isolated`). |
| POST | `/ingestion/csv-drafts` | Multipart CSV → danh sách dòng đã parse, mỗi dòng có `status: "ok"` (map được vào `CashflowItemInput`) hoặc `status: "needs_review"` kèm `reason`. Response này **không tạo profile draft**; client phải gọi `POST /profile/drafts` riêng với các dòng `"ok"` sau khi người dùng xem/sửa — ingestion không bỏ qua bước xác nhận đã có (IL03). **Chưa triển khai** — `ingestion/csv_parser.py` (IL03) có hàm `parse_csv()` thuần nhưng chưa có route nào trong `app.py` gọi tới nó; ngoài phạm vi của lần wiring BE này (không đụng tới `ingestion/`). |

Ba route trên là tool mới cho model (L7) nếu lộ ra qua tool router — `query-metric`/`forecast-cashflow` đã triển khai ở `app.py` nhưng **chưa** được thêm vào allowlist tool nào (chưa có tool router/AI layer nối vào trong repo); một phiên AI tương lai nối hai route này vào tool router phải thêm tên tool vào đúng allowlist ở `docs/release-plan-ai.md` (A03) trước, không tự thêm tool ở tầng adapter mà không cập nhật ranh giới đó. `query-metric`/`forecast-cashflow` không có tool confirm tương ứng — kết quả của chúng chỉ là input hiển thị hoặc input cho `POST /plans/drafts`, không bao giờ tự commit; đây không phải là một ngoại lệ tạm thời, cả hai route **không bao giờ** nên có tool confirm (xem `AGENTS.md`'s draft → confirm → commit invariant).
