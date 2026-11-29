# Hợp đồng API v0.1

Mọi trường tiền đều là VND dạng số nguyên. Ngày theo định dạng `YYYY-MM-DD` theo giờ Asia/Ho_Chi_Minh. Lỗi trả về là HTTP 4xx kèm `detail`. Không truyền user ID hoặc session ID trong tham số của tool tài chính; bearer token mới là thứ xác định quyền sở hữu.

| Method | Path | Mục đích |
| --- | --- | --- |
| GET | `/health` | Kiểm tra sống (liveness) |
| POST | `/demo/session` | Tạo snapshot demo riêng biệt; trả về bearer token một lần duy nhất |
| GET | `/profile` | Đọc snapshot của session hiện tại; thay đổi chỉ qua `/profile/drafts` rồi xác nhận |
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
| POST | `/agent/turns` | Text fallback (wire shape khóa ở v0.6 bên dưới): `{input_text, snapshot_id}` → server-minted `turn_id`, `assistant_text`, `events[]` schema v1; bearer xác định session. Không nhận `session_id`/`user_id` từ body. |

`POST /tools/simulate-purchase` (B05.3) và `POST /tools/optimize-goals` (B06.3) đã trả `scenario_id` do server tạo; mọi scenario chỉ đọc được bởi owner cùng session (`ScenarioNotFound` → 404, không tiết lộ tồn tại hay không). `PATCH /profile` đã bị xoá hoàn toàn (B04), không còn route này để bypass xác nhận.

**Đã triển khai (B07.1):** `POST /plans/drafts` nhận `PlanDraftRequest` (`scenario_id`, `note`, `base_snapshot_id`, `base_version`) — đây là cắt đứt tương thích ngược (hard cutover) khỏi shape `PurchaseRequest` phẳng cũ, không giữ song song hai shape (cùng tiền lệ B04 xoá hẳn `PATCH /profile`; xem `HANDOFF.md` cho lý do: chưa có call site FE nào phụ thuộc shape cũ). Server đọc lại scenario thuộc owner (`get_scenario`), kiểm `base_snapshot_id`/`base_version` khớp snapshot/version hiện tại (409 nếu cũ) và kiểm `scenario.snapshot_id` khớp snapshot hiện tại (409 nếu scenario đã tính từ snapshot cũ) trước khi lưu draft — `preview` luôn được tính lại từ scenario đã lưu trên server, không bao giờ tin số tiền client gửi lại. Route chỉ tạo được draft; không có tool nào xác nhận (confirm) được gọi từ model. Test: `tests/test_api.py` (`test_plan_draft_rejects_scenario_owned_by_another_session`, `test_plan_draft_rejects_scenario_from_a_stale_snapshot`, `test_plan_draft_rejects_stale_base_version_at_creation`, `test_plan_draft_preview_is_rederived_from_the_stored_scenario`). Provider key chỉ được cấp lúc container chạy qua secret store; không nằm trong Docker image hay response browser.

Mọi phép ghi (kể cả sửa hồ sơ và khôi phục plan) là **draft → click/tap xác nhận trong UI → transaction idempotent → receipt**. Không có tool AI cho confirm. Trả góp thiếu `term_months`, `total_fees_vnd` hoặc `first_due_date` phải hỏi lại/422; không tự suy ra phí. Event UI chỉ dùng allowlist v0.1, mang đủ `(session_id, turn_id, snapshot_id)` và bị loại nếu cũ.

### Wire shape v0.2 để BE/FE/AI triển khai

Tính đến B07: `ProfileDraftRequest`/`ProfileDraftResponse` (B04), `ScenarioResult` (B05/B06), `PlanDraftRequest`/`PlanDraftResponse` và `POST /plans/{plan_id}/restore-drafts` (B07.1/B07.3) đã triển khai đúng shape dưới đây. `OptimizeGoalsRequest` vẫn lệch (xem B06's handoff note: route hiện chỉ nhận `{horizon_date}`, tối ưu toàn bộ goal trong snapshot, không nhận `goal_ids[]`). Route `/realtime/session` chưa triển khai; `/agent/turns` đã có text-only deterministic local adapter theo v0.6, chưa phải provider-backed agent.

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
| POST | `/ingestion/csv-drafts` | **Đề xuất cũ, hoãn ngoài phạm vi mock:** không triển khai route hoặc UI upload. Module parser CSV còn trong repo nhưng không tham gia quy trình hiện tại; xem [mock-data.md](mock-data.md). |

`GET /profile` vẫn là API bearer đọc profile; nó chưa được khai báo như một tool riêng. Text gateway v0.6 chỉ có deterministic local intents gọi `financial-summary`, `simulate-purchase` và `POST /plans/drafts`; `query-metric`/`forecast-cashflow` cũng chưa được nối. Đây chưa phải provider-backed agent, chưa có voice router chung, và không hoàn thành toàn bộ A03/A04. Các tool đọc/forecast không có tool confirm — kết quả chỉ để hiển thị hoặc làm input cho `POST /plans/drafts`, không tự commit (xem `AGENTS.md`'s draft → confirm → commit invariant).

### L6.1b — nối `forecast_risk` vào `/tools/optimize-goals` (đã triển khai)

**Điều kiện tạo draft tối ưu.** `POST /plans/drafts` lấy snapshot, horizon và phân bổ từ trạng thái phía server. Với scenario tối ưu, server kiểm tra stress của tháng trọn vẹn đầu tiên sau snapshot và đối chiếu lại phân bổ VND nguyên với reserve trước khi tạo draft. Điều kiện này áp dụng cả khi caller đã tạo scenario mà bỏ qua `forecast_month_start`. Dữ liệu thiếu hoặc horizon không bao phủ cả tháng trả 422. Scenario lệch snapshot, phân bổ không hợp lệ hoặc vi phạm reserve trả 409. Các lỗi giữ nguyên số draft. Scenario mua hàng tiếp tục luồng draft hiện hành.

**Đã triển khai (Finance, `optimizer.py`, và Backend/data, route wiring vào `app.py`).** `optimize_goals()` nhận tham số tuỳ chọn thứ năm, `forecast_risk: forecast_risk.ForecastRiskComparison | None = None` (mặc định `None`, không đổi hành vi của mọi lệnh gọi hiện có — xem `tests/test_optimizer.py::test_optimize_goals_without_forecast_risk_is_byte_for_byte_unchanged`). Khi được truyền, đây là một gate đọc-chỉ chạy **sau** khi mọi kết quả khác đã tính xong: nó không tự tính lại hay sửa `allocation`/`reserve_vnd`, chỉ đọc `forecast_risk.stress.shortfall_vnd` (đã tính sẵn bởi `forecast_risk.compare_monthly_forecast_risk()`) và, nếu dương trong khi `feasible` baseline là `True`, ép `feasible` thành `False`, giữ giá trị gốc ở `baseline_feasible`, và thêm các field minh bạch `forecast_risk_checked`, `forecast_stress_breach`, `forecast_basis_calibrated` (luôn `False` hôm nay vì `basis` luôn `"synthetic"` — xem `forecasting.py`), `forecast_risk_basis`, `forecast_risk_source`, `forecast_risk_seed_version`, `forecast_risk_cutoff_date`, `forecast_month_start`. `forecast_risk.snapshot_id`/`horizon_date` không khớp lệnh gọi → `ValueError` (422 ở route, cùng quy ước các `ValueError` khác của module này).

**Route (`app.py`'s `optimize_goals_route`): `POST /tools/optimize-goals` nhận thêm trường tuỳ chọn `forecast_month_start: date | None = None`.** Bỏ qua trường này (mặc định) giữ hành vi route y hệt trước khi có field này — không gọi `forecast_ledger()`, không gate, cùng object `forecast_risk=None` qua `optimize_goals()` (xem `tests/test_api.py::test_optimize_goals_route_without_forecast_month_start_matches_pre_l61b_behavior`). Khi có, route tự gọi `forecast_ledger()` (đọc trong cùng connection với `_load_profile`/`fetch_draft_history`) để lấy baseline thu/chi trung vị 3 tháng gần nhất.

**Review round 3 resolution (đã triển khai, thay thế hoàn toàn round 2's equality check):** round 2 từng yêu cầu `request.forecast_month_start` phải khớp đúng `forecast_ledger()`'s own `forecast_month` (tháng kế tiếp sau tháng hoàn chỉnh gần nhất) — nhưng tháng đó, với dữ liệu demo hiện tại, luôn trùng tháng chứa `snapshot.as_of` (vì `demo_datasets` có CHECK constraint `history_end < as_of_date` trong `db_schema.py`), trong khi `compare_monthly_forecast_risk()` (`forecast_risk.py`, do Finance giữ, **không bị sửa ở đây**) luôn yêu cầu `forecast.month_start` phải **sau** `snapshot.as_of`. Hai ràng buộc đó không thể cùng thoả — route sẽ luôn 422 ở bước `compare_monthly_forecast_risk()` dù caller gửi đúng tháng `forecast_ledger()` dự báo (xem lịch sử sửa đổi của file này, "review round 2" cũ, nay đã bỏ).

Thay vào đó, route tự tính `eligible_month_start` — **ngày 1 của tháng dương lịch trọn vẹn đầu tiên sau `as_of`** (ví dụ `as_of` trong tháng 11 → `eligible_month_start` là 1/12), dùng `finance._add_months(date(as_of.year, as_of.month, 1), 1)` (tái dùng helper cộng tháng đã có, không viết logic cộng tháng mới) — đảm bảo luôn thoả `eligible_month_start > as_of`, tức luôn qua được điều kiện của `compare_monthly_forecast_risk()` mà không cần sửa file đó. Route đối chiếu `request.forecast_month_start` với `eligible_month_start`; khác → 422 với message nêu rõ tháng đúng (`"forecast_month_start must equal the nearest eligible future month (<eligible_month_start>); ..."`). Chỉ khi khớp, route mới dựng `forecast_risk.MonthlyForecast` với `month_start=eligible_month_start`, dùng `predicted_income_vnd`/`predicted_expense_vnd` trung vị 3-tháng của `forecast_ledger()` làm **độ lớn ước lượng kiểu "một tháng điển hình" áp cho tháng tương lai gần nhất đủ điều kiện** — không phải tuyên bố `forecast_ledger()` dự báo riêng cho chính tháng dương lịch đó; `basis="synthetic"` và `forecast_basis_calibrated=False` (đã có sẵn trong response) đã truyền tải đúng mức độ chưa-calibrate này. (`source="synthetic_ledger"`, `basis`/`seed_version` lấy nguyên từ kết quả `forecast_ledger()`, `cutoff_date=None` vì `LedgerForecastResult` không có field này.) Sau đó route gọi `compare_monthly_forecast_risk(snapshot, forecast, request.horizon_date)`, truyền kết quả vào `optimize_goals(..., forecast_risk=...)` trước khi lưu `scenario` (assumptions ghi thêm `forecast_month_start` khi có). Mọi lỗi tính hợp lệ khác từ `compare_monthly_forecast_risk()` (ví dụ `horizon_date` không phủ hết tháng đó) vẫn là `ValueError` con, map 422 theo đúng quy ước các route khác — nhưng với `eligible_month_start` luôn hợp lệ theo điều kiện "future month", nhánh đó không còn luôn-422 như round 2.

**Quyết định UX cho `InsufficientLedgerHistoryError` (Backend/data, đã chốt): trả 422 với message rõ ràng, không âm thầm bỏ qua gate.** Lý do: `forecast_month_start` là một yêu cầu tường minh "hãy risk-check tháng này"; nếu `forecast_ledger()` không đủ lịch sử (< 4 tháng hoàn chỉnh) để tạo baseline, route không có gì để risk-check, và trả `feasible` (dù `True` hay `False`) trong trường hợp đó sẽ là một tuyên bố ngầm rằng gate đã chạy khi thực ra nó không chạy được — vi phạm trực tiếp nguyên tắc AGENTS.md "không để kết quả tuyên bố nhiều hơn những gì đã được xác minh". 422 cũng khớp quy ước `ValueError`→422 sẵn có của module này (`InsufficientLedgerHistoryError` là một `ValueError`), và khớp quy ước `/tools/forecast-ledger`'s own mapping của chính lỗi này. `LedgerDatasetNotFoundError` (phiên không có ledger) map 404, cùng quy ước route đó — trong thực tế không thể xảy ra qua luồng `/demo/session` bình thường vì mọi phiên demo đều được seed ledger, nhưng được giữ lại phòng hờ. Test: `tests/test_api.py` (`test_optimize_goals_route_without_forecast_month_start_matches_pre_l61b_behavior`, `test_optimize_goals_forecast_month_start_with_insufficient_ledger_history_returns_422`, `test_optimize_goals_forecast_month_start_mismatch_returns_422`, `test_optimize_goals_forecast_gate_fires_through_route_on_stress_breach`, `test_optimize_goals_forecast_gate_does_not_fire_without_stress_breach`, `test_optimize_goals_forecast_gate_is_session_isolated`).

## v0.4 — bộ hồ sơ mock và ledger lịch sử tổng hợp (đã triển khai)

Mục tiêu là có dữ liệu đủ phong phú để dựng demo và thử pipeline phân tích/model, không giả làm dữ liệu người dùng thật. Không cần CSV hay credential nguồn dữ liệu. Mọi giao dịch tạo bởi luồng này phải được gắn `basis="synthetic"`; không dùng kết quả này để tuyên bố độ chính xác với người dùng thật. Các API catalog/history trong mục này dành cho backend QA và pipeline, không phải luồng hiển thị trong UI sản phẩm.

| Method | Path | Request → response / lỗi quan trọng |
| --- | --- | --- |
| GET | `/demo/profiles` | **Đã triển khai.** Danh mục hồ sơ giả lập, trả `profiles[]` với `profile_id`, `label`, `description`, `basis="synthetic"` (kèm `basis="synthetic"` ở envelope); không chứa số liệu của phiên nào. |
| POST | `/demo/session` | **Đã triển khai.** Body `{ "profile_id": "standard" }` (tuỳ chọn, mặc định `standard`) → như response hiện tại, cộng `profile_id`, `basis="synthetic"`, `history_start`, `history_end`, `transaction_count`. Chọn ID ngoài danh mục → 422. Mỗi session vẫn có bearer token ngẫu nhiên riêng; template không chứa credential hay thông tin định danh. |
| GET | `/ledger/history` | **Đã triển khai.** Bearer bắt buộc; chỉ đọc ledger mock thuộc session hiện tại. Trả `dataset` (profile, seed version, khoảng ngày, số giao dịch, số dư mở đầu, snapshot gốc) + `monthly[]` (income/expense/net/closing balance) + `transactions[]` (ngày, chiều, số tiền VND nguyên, category code, nhãn tổng hợp). Không nhận `session_id` từ query/body. Session cũ không có ledger trả 404. |

Profile cố định gồm `standard` (giữ nguyên fixture B01 cho các tool tài chính hiện hữu), `steady_salary`, `variable_income`, `tight_budget`. Seed `demo-ledger-v2` tạo 3–5 giao dịch mỗi ngày trong 365 ngày; số dòng cố định lần lượt là 1.440, 1.467, 1.475 và 1.456 theo thứ tự profile trên. Tổng tháng theo từng category vẫn giữ nguyên với fixture v1. Mỗi profile có 12 tháng lịch sử hoàn chỉnh trước `as_of`; seed xác định lặp lại được theo `session_id` và `seed_version`, gọi lại không nhân đôi dòng. Giao dịch là append-only, gắn session/dataset bằng khóa ngoại ghép, có category chuẩn hoá, và không lưu tên người bán, tài khoản, ghi chú tự do hay dữ liệu định danh. `opening_balance_vnd + Σ(income) - Σ(expense)` phải bằng `balance_vnd` của snapshot mock ban đầu; endpoint trả cờ reconciliation để người xem kiểm tra. Ledger vận hành hiện chưa được chuyển thành star schema `fact_*`/`dim_*`.

`transactions[]` hiện trả `transaction_date`, `direction` (`income`/`expense`), `amount_vnd`, `category` và `label`. Các trường loại nghiệp vụ của bảng bổ sung dùng nội bộ. Transfer, refund, trả gốc nợ và receivable cần quy tắc kế toán riêng trước khi thêm vào contract.

Đây là nguồn dữ liệu tổng hợp cho việc dựng pipeline và kiểm tra wiring. Tách tháng theo thứ tự thời gian khi backtest (không shuffle các giao dịch); benchmark trên dữ liệu giả chỉ chứng minh pipeline chạy đúng, không chứng minh model dự báo tốt ngoài đời. Ghi dữ liệu mock vào ledger là một phần trong transaction tạo session; không liên quan đến ghi kế hoạch tài chính của người dùng và không tạo đường tắt nào quanh draft/confirm cho `plans`.

## v0.5 — metric và baseline từ mock ledger (đã triển khai)

Contract được ghi trước khi IL01/IL02 làm song song. Cả hai chỉ đọc ledger của session xác thực; không nhận `session_id`, `dataset_id` hoặc SQL từ model/body. Dữ liệu lịch sử ở đây là synthetic, nên kết quả ledger mang `basis="synthetic"` và `seed_version`. Không suy diễn độ chính xác trên dữ liệu thật từ backtest này.

| Method | Path | Request → response / lỗi quan trọng |
| --- | --- | --- |
| POST | `/tools/query-metric` | Thêm body `source?: "planned" \| "ledger"`, mặc định `planned` để giữ kết quả route cũ. `source="ledger"` tổng hợp `net_cashflow`, `actual_expense`, `savings_rate` từ `ledger_transactions` của session, dùng category chuẩn hóa của ledger; period và compare giữ cách hiểu cũ theo snapshot `as_of`. Response thêm `source`, `basis` và `seed_version` (hai trường sau có giá trị với ledger). Category/filter lạ → 422; session không có ledger → 404; kỳ ngoài lịch sử có tổng 0, không tự lấy cashflow dự kiến bù vào. |
| POST | `/tools/forecast-ledger` | Body không có ID. Backend đọc 12 tháng ledger đã hoàn chỉnh của session, tính baseline cho thu/chi tháng kế bằng trung vị **3 tháng hoàn chỉnh gần nhất** (VND nguyên), trả `forecast_month`, `predicted_income_vnd`, `predicted_expense_vnd`, `predicted_net_vnd`, `basis="synthetic"`, `seed_version` và `backtest` với các fold walk-forward theo thứ tự thời gian, MAE VND và số fold. Backtest dùng đúng các tháng trước mỗi tháng kiểm tra, không đọc tháng tương lai; ít hơn 4 tháng hoàn chỉnh → 422; session không có ledger → 404. Route chỉ đọc; không thay đổi projection theo ngày của `/tools/forecast-cashflow` vì hai đầu ra có đơn vị thời gian khác nhau. |

Không đưa hai route này vào UI dưới dạng nút QA. Ledger metric có thể được khai báo trong agent tool allowlist khi gateway hoàn thành. `/tools/forecast-ledger` hiện là baseline và báo cáo backtest cho QA/pipeline; chỉ đưa con số dự báo tháng vào hội thoại khi đã có cách biểu diễn bất định được kiểm chứng và component allowlist phù hợp.

Registry hiện có ba metric. `savings_rate` trả `0.0` khi tổng thu bằng 0 và giới hạn kết quả vào `[0,1]`. PDF đề xuất null khi mẫu số bằng 0. Quy tắc cho tỷ lệ âm và phiên bản metric đang mở.

### Phiên bản metric v2 (đề xuất cho L3.3)

`POST /tools/query-metric` nhận `metric_version?: "v1" | "v2"` và giữ mặc định `v1`. V2 công bố `metric_version` trong kết quả. `savings_rate` dùng `(income - expense) / income` và giữ tỷ lệ âm khi chi vượt thu. Thu nhập bằng 0 trả `null`. Nếu một trong hai kỳ so sánh trả `null`, `delta` cũng là `null`. V2 ledger loại chuyển nội bộ và thu hồi phải thu khỏi thu nhập và chi tiêu, đồng thời ghi giảm chi khi hoàn tiền được ghi nhận. Bảng ánh xạ loại nghiệp vụ sẽ được chốt cùng L2.2. Khi bỏ qua version, giữ response hiện hành của route.

### Ưu tiên tường minh cho mục tiêu mềm (đề xuất cho L5.2)

Preference đi qua luồng profile draft và xác nhận UI. Backend lưu lựa chọn đã xác nhận cùng snapshot hoặc phiên bản hồ sơ, giữ lựa chọn khi caller cũ gửi draft mà bỏ qua trường mới. Chế độ mặc định dùng tín hiệu đã xác nhận. Người dùng có thể chọn chỉ dùng ưu tiên khai báo của các goal. Kết quả tối ưu ghi nguồn và phiên bản lựa chọn đã dùng để giải thích. Pha deadline cứng tiếp tục dùng mức ưu tiên khai báo.

### Loại giao dịch nội bộ của ledger

`ledger_transaction_semantics` bổ sung một dòng theo ID của giao dịch nguồn. `direction` dùng `income` hoặc `expense`. `transaction_type` dùng `salary_income`, `freelance_income`, `allowance_income` theo category của dòng thu và `expense` cho dòng chi. Migration `0003_ledger_semantics` tạo bảng. Khi đọc dữ liệu cũ, LEFT JOIN bảng này và dùng mapping direction/category nếu chưa có dòng tương ứng. Dòng tiền theo dấu lấy từ direction, chi tiêu lấy từ loại nghiệp vụ. Endpoint lịch sử classic giữ shape giao dịch hiện tại. Các liên kết bổ sung nằm trong contract expanded bên dưới.

#### Loại nghiệp vụ bổ sung

`ledger_extended_transaction_semantics` ghi `internal_transfer`, `refund`, `debt_principal_repayment`, `paid_on_behalf` và `receivable`. Legacy reader lấy loại từ bảng hiện có hoặc suy từ direction/category. Chi tiêu ledger trừ hoàn tiền vào kỳ và danh mục ghi nhận, kể cả khi tổng chi trở thành số âm. Chuyển nội bộ, chi hộ, trả gốc và thu hồi phải thu không tính vào tiêu dùng. Tổng các nhóm chi tiêu khớp giá trị scalar.

Mart analytics logic là truy vấn nội bộ. `build_transaction_mart(session_id)` dựng CTE theo phiên và giữ khóa nguồn để đối soát mỗi giao dịch một lần. Không có endpoint truy vấn mart.

### Ledger mở rộng cho mock

`POST /demo/session` hỗ trợ thêm `ledger_variant?: "classic" | "expanded"`. Mặc định classic giữ seed v2. Expanded dùng `demo-ledger-expanded-v1` và thêm 7 dòng ví dụ vào profile được chọn. Fact có một dòng trên mỗi chuyển động tiền mặt của tài khoản. Chuyển nội bộ có hai vế cùng số tiền và ngày, ở hai tài khoản khác nhau thuộc cùng phiên và dataset. Hoàn tiền liên kết với khoản chi gốc, giảm chi tiêu tính theo ngày ghi nhận hoàn tiền. Chi hộ làm tăng phải thu và thu hồi giảm phải thu. Cả hai làm đổi tiền mặt theo chiều của giao dịch. Khoản thu hồi không là thu nhập và khoản chi hộ không là chi tiêu tiêu dùng. Tổng hoàn tiền hoặc tổng thu hồi bị giới hạn theo giao dịch gốc. Metric ledger tính dòng tiền ròng từ khoản tiền vào/ra bên ngoài. Công thức `savings_rate` hiện hành vẫn giữ giới hạn 0–1 và trả 0 khi không có thu nhập. Phiên bản metric v2 còn mở.

`GET /ledger/history` giữ shape classic. Khi dataset expanded, trả thêm `accounts[]`, `transfers[]`, `receivables[]` và thông tin loại nghiệp vụ, tài khoản, tham chiếu trên giao dịch. Migration `0005_ledger_links` tạo bảng bổ sung. `0004_ledger_types` là tên revision ngắn dùng được với PostgreSQL. Tổng dòng tiền theo tháng bao gồm thay đổi tiền mặt từ hoàn tiền, chi hộ và thu hồi phải thu. Khoản chuyển nội bộ bị loại khỏi tổng tiền vào/ra toàn phiên. Số dư cuối khớp snapshot gốc theo phép đối soát toàn phiên và từng tài khoản.

### Forecast có provenance trong optimizer (đề xuất cho L4.2b và L6.1b)

`POST /tools/optimize-goals` giữ `horizon_date` và nhận `forecast_source?: "synthetic_ledger" | null`. Bỏ qua trường này dùng planned. Khi chọn forecast, artifact ghi dataset và seed version, phương pháp và version, cutoff và các tháng quan sát, tháng mục tiêu, lead và khoảng trống dữ liệu. Tính artifact theo đúng phiên/snapshot và lưu kết quả cùng scenario. Tháng mục tiêu là tháng trọn vẹn đầu tiên sau snapshot. Horizon thiếu ngày cuối tháng hoặc thiếu lịch sử phù hợp trả 422. Baseline synthetic được mang tới tháng mục tiêu theo lead đã ghi. Kết quả holdout một tháng không được dùng để khẳng định độ chính xác tại lead dài hơn.

Backend dùng cả planned và stress trên cùng snapshot/horizon. Ràng buộc khả năng chi lấy số dư thấp hơn trên từng mốc. Sau tối ưu, kiểm tra lại VND nguyên của phân bổ và reserve trên cả hai dòng tiền. Scenario forecast không đủ điều kiện tạo draft trả 409. Commit qua UI confirm theo contract hiện hành.

### Mở rộng v0.5 — nhóm chi tiêu ledger

`POST /tools/query-metric` nhận thêm `group_by?: "date" | "category"` cho `metric="actual_expense"` và `source="ledger"`. Khi có `group_by`, response bổ sung `group_by` và `groups: [{key, value}]`. Key là ngày ISO hoặc mã category. Các nhóm có giao dịch được sắp xếp theo key, dùng cùng bộ lọc, kỳ và session với `value`. Tổng các nhóm bằng `value`. Kỳ rỗng trả `groups: []` và `value: 0`. Gửi `compare` đồng thời với `group_by`, dùng sai metric/source, hoặc dimension ngoài hai giá trị trên trả 422. Request scalar giữ response hiện hành.

### Registry nội bộ của các tool đọc

`agent/read_tools.py` bind context từ session đã xác thực và snapshot của lượt hội thoại. `profile.read` nhận object rỗng và trả snapshot, ngày chụp, số dư và reserve. `metric.query` nhận metric, source tường minh, kỳ và bộ lọc theo allowlist. Với ledger, cả kỳ phải nằm trong manifest. `forecast.monthly_ledger` nhận object rỗng và trả tổng dự báo tháng cùng basis synthetic, seed version, snapshot nguồn và ngày cuối của lịch sử hoàn chỉnh đã dùng. Registry chỉ nhận các tên tool trên và từ chối trường dư. Hồ sơ chi tiết và ledger đầy đủ được đọc ở backend. Provider realtime sẽ đăng ký tool khi adapter được triển khai.

## Realtime WebRTC (đề xuất cho L7.2)

`POST /realtime/session` lấy bearer của phiên FinTwin, nhận `sdp_offer` và trả `sdp_answer` cùng `realtime_session_id` nội bộ. Server ghim snapshot hiện hành từ phiên được xác thực rồi trao đổi SDP với provider. Key của provider nằm ở server. Luồng sideband dự kiến kiểm tra session, snapshot và turn trước khi thực thi tool đọc được phép. Khi provider chưa cấu hình, endpoint phản hồi lỗi có cấu trúc để trình duyệt giữ luồng text.

**Phía frontend đã có chỗ gắn (F07, chưa có route thật ở trên tồn tại):** `services/web/src/voice/providerAdapter.ts`'s `RealtimeSessionHandshake` là type-only contract khớp request/response mô tả ở trên, để một adapter thật tương lai không cần đổi kiểu khi route này được code. `selectVoiceAdapter()`'s `UnavailableRealtimeAdapter` hôm nay luôn từ chối kết nối (`no_provider_configured`) vì route `/realtime/session` ở trên **chưa triển khai** — không có gì ở `app.py` để gọi. Xem `docs/codemap.md`'s mục "Frontend — voice provider adapter boundary" và `HANDOFF.md` cùng ngày.

## v0.6 — Text gateway contract (`POST /agent/turns`)

Đây là contract cho lát text-only; adapter hiện tại là local deterministic demo, chưa phải provider-backed agent. Wire này dùng bearer app session hiện có và không nhận provider credential, session/user ID, URL, SQL, tool name hay lệnh confirm từ body.

### Request

```json
{
  "input_text": "Tôi còn bao nhiêu tiền có thể chi an toàn?",
  "snapshot_id": "snapshot-id-từ-GET-profile"
}
```

`input_text` là chuỗi UTF-8 không rỗng, tối đa 2.000 ký tự. `snapshot_id` bắt buộc và phải trùng snapshot hiện tại của bearer session; lệch snapshot → 409, trước khi route gọi tool. Field dư bị từ chối bằng 422. Không lưu hoặc log raw text.

### Response

```json
{
  "schema_version": 1,
  "session_id": "session-do-server-xac-dinh",
  "turn_id": 1,
  "snapshot_id": "snapshot-id-hien-tai",
  "assistant_text": "Theo hồ sơ hiện tại, ...",
  "events": [
    {
      "schema_version": 1,
      "session_id": "session-do-server-xac-dinh",
      "turn_id": 1,
      "tool_call_id": "id-do-server-sinh",
      "snapshot_id": "snapshot-id-hien-tai",
      "type": "ui.cashflow",
      "payload": {
        "source": "financial_summary",
        "snapshot_id": "snapshot-id-hien-tai",
        "horizon_date": "2026-11-28",
        "reserve_vnd": 15000000,
        "series": [{"date": "2026-11-28", "balance_vnd": 35000000, "reserve_gap_vnd": 20000000}],
        "summary": {
          "as_of": "2026-11-28",
          "balance_vnd": 35000000,
          "available_vnd": 20000000,
          "shortfall_vnd": 0,
          "minimum_balance_vnd": 35000000
        }
      }
    }
  ]
}
```

`events[]` chỉ chứa envelope được `events.py` allowlist. `ui.cashflow.payload` luôn có `source`, `snapshot_id`, `reserve_vnd` và `series[]` từ tool. Với `source="financial_summary"`, payload thêm `horizon_date` đã dùng để gọi tool; `summary` chứa nguyên các field `as_of`, `balance_vnd`, `available_vnd`, `shortfall_vnd`, `minimum_balance_vnd`. `series[]` chỉ có các mốc snapshot/cashflow, nên điểm cuối có thể trước `horizon_date`; không tự tạo terminal point. Với `source="simulate_purchase"`, `scenario` chứa `payment_type`, `amount_vnd`, `total_cost_vnd`, `fees_vnd`, `minimum_balance_vnd`, `reserve_shortfall_vnd`. Đây là hai shape FE registry kiểm tra. `ui.draft.payload` dùng nguyên `PlanDraftResponse` (`draft_id`, `status=pending`, `base_snapshot_id`, `base_version`, `preview`). `tool_call_id` và `turn_id` do server sinh. Không phát `plan.committed` từ text gateway. Clarification/intent không hỗ trợ trả cùng envelope response nhưng `events=[]` và không gọi tool.

### Local deterministic intents và side effects

Lượt hỏi chi tiêu lịch sử nhận mẫu như “Tổng chi tiêu thực tế tháng 10/2026 là bao nhiêu?” hoặc “Tháng 10/2026 tôi đã chi bao nhiêu?”. Server đọc `actual_expense` nguồn ledger theo bearer. `assistant_text` ghi tổng VND và nhãn dữ liệu tổng hợp. Nếu thiếu tháng/năm, kỳ vượt manifest hoặc phiên thiếu ledger, phản hồi giải thích dữ liệu còn thiếu và không đưa số tiền. Kết quả này không phát UI event.

- Câu hỏi tóm tắt tài chính/chi tiêu an toàn gọi typed `financial-summary`. Nếu người dùng không nêu ngày hoặc khoảng thời gian, router dùng `as_of` của snapshot làm mốc hiện tại và nói rõ mốc đó; không mặc định 30 ngày. Ngày ISO hoặc khoảng thời gian được nêu rõ (`N ngày/tháng tới`, `tháng này`, `hết năm sau`) được giải thành ngày cụ thể trong adapter và kiểm tra ở server.
- Ý định mô phỏng mua hàng chỉ gọi typed `simulate-purchase` khi có đủ số tiền VND dương, hình thức thanh toán, ngày mua và horizon. Trả góp còn cần `term_months`, `total_fees_vnd`, `first_due_date`; nếu thiếu trường nào thì hỏi lại và không ghi scenario/draft.
- Ý định tạo bản nháp chỉ gọi theo thứ tự `simulate-purchase` → `POST /plans/drafts` với `scenario_id` và snapshot/version server đọc lại. Tạo draft không xác nhận hoặc commit; UI vẫn phải yêu cầu click/tap xác nhận qua route confirm hiện có.
- Text khác hoặc không parse được yêu cầu clarification; không tự chọn horizon, amount, payment type, SQL, URL hay tool khác. Các số cuối chỉ lấy từ response tool BE đã xác minh. Transcript không lưu.

Bearer sai/hết hạn → 401; stale `snapshot_id` → 409; request body sai shape/giới hạn → 422; vượt `FINTWIN_AGENT_TURN_RATE_LIMIT` trong `FINTWIN_AGENT_TURN_RATE_WINDOW_S` → 429; tool validation/ownership errors giữ status 4xx của route BE tương ứng. Nếu snapshot đổi trong lúc xử lý, gateway trả 409 và không phát event cho snapshot cũ. `turn_id` và rate limit hiện dùng trạng thái process-local; triển khai nhiều worker cần shared turn sequencing/rate limiting trước public release.
