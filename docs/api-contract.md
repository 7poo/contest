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
| POST | `/tools/optimize-goals` | Dùng goals của snapshot hiện tại và `horizon_date` → scenario/result như hiện hành, cộng `preference` có version/source/count/hint/explanations. Cùng object được ghi trong `assumptions.preference`; chỉ hint tác động objective mềm, không thay đổi hard-deadline hay risk/reserve gate. |
| POST | `/plans/{plan_id}/restore-drafts` | **Đã triển khai (B07.3).** Tạo draft (`kind='restore'`) từ plan cũ thuộc session hiện tại; 404 nếu plan thuộc phiên khác hoặc không tồn tại, không tiết lộ cái nào. Không sửa plan cũ. Dùng lại `POST /plans/{draft_id}/confirm` sau click UI để append phiên bản mới (`plans.previous_plan_id` trỏ về plan cũ). |
| POST | `/realtime/session` | Bearer app session + `sdp_offer` → `sdp_answer` và ID phiên nội bộ; backend trao đổi SDP với provider và giữ API key gốc. Rate limit/quota. Tên field provider cụ thể nằm trong adapter, không lộ qua contract này. |
| POST | `/agent/turns` | Text fallback (wire shape khóa ở v0.6 bên dưới): `{input_text, snapshot_id}` → server-minted `turn_id`, `assistant_text`, `events[]` schema v1; bearer xác định session. Không nhận `session_id`/`user_id` từ body. |

`POST /tools/simulate-purchase` (B05.3) và `POST /tools/optimize-goals` (B06.3) đã trả `scenario_id` do server tạo; mọi scenario chỉ đọc được bởi owner cùng session (`ScenarioNotFound` → 404, không tiết lộ tồn tại hay không). `PATCH /profile` đã bị xoá hoàn toàn (B04), không còn route này để bypass xác nhận.

**Đã triển khai (B07.1):** `POST /plans/drafts` nhận `PlanDraftRequest` (`scenario_id`, `note`, `base_snapshot_id`, `base_version`) — đây là cắt đứt tương thích ngược (hard cutover) khỏi shape `PurchaseRequest` phẳng cũ, không giữ song song hai shape (cùng tiền lệ B04 xoá hẳn `PATCH /profile`; xem `HANDOFF.md` cho lý do: chưa có call site FE nào phụ thuộc shape cũ). Server đọc lại scenario thuộc owner (`get_scenario`), kiểm `base_snapshot_id`/`base_version` khớp snapshot/version hiện tại (409 nếu cũ) và kiểm `scenario.snapshot_id` khớp snapshot hiện tại (409 nếu scenario đã tính từ snapshot cũ) trước khi lưu draft — `preview` luôn được tính lại từ scenario đã lưu trên server, không bao giờ tin số tiền client gửi lại. Route chỉ tạo được draft; không có tool nào xác nhận (confirm) được gọi từ model. Test: `tests/test_api.py` (`test_plan_draft_rejects_scenario_owned_by_another_session`, `test_plan_draft_rejects_scenario_from_a_stale_snapshot`, `test_plan_draft_rejects_stale_base_version_at_creation`, `test_plan_draft_preview_is_rederived_from_the_stored_scenario`). Provider key chỉ được cấp lúc container chạy qua secret store; không nằm trong Docker image hay response browser.

Mọi phép ghi (kể cả sửa hồ sơ và khôi phục plan) là **draft → click/tap xác nhận trong UI → transaction idempotent → receipt**. Không có tool AI cho confirm. Trả góp thiếu `term_months`, `total_fees_vnd` hoặc `first_due_date` phải hỏi lại/422; không tự suy ra phí. Event UI chỉ dùng allowlist v0.1, mang đủ `(session_id, turn_id, snapshot_id)` và bị loại nếu cũ.

### Wire shape v0.2 để BE/FE/AI triển khai

Tính đến B07: `ProfileDraftRequest`/`ProfileDraftResponse` (B04), `ScenarioResult` (B05/B06), `PlanDraftRequest`/`PlanDraftResponse` và `POST /plans/{plan_id}/restore-drafts` (B07.1/B07.3) đã triển khai đúng shape dưới đây. `OptimizeGoalsRequest` vẫn lệch (xem B06's handoff note: route hiện chỉ nhận `{horizon_date}`, tối ưu toàn bộ goal trong snapshot, không nhận `goal_ids[]`). Route `/agent/turns` dùng adapter text xác định theo v0.6. Xem mục Realtime WebRTC để biết trạng thái của tuyến audio.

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

### Chia hóa đơn có cấu trúc

Lát đầu nhận cấu trúc đã xác nhận bởi người dùng; không nhận ảnh, OCR hoặc transcript. Hóa đơn phải khớp chính xác với một giao dịch expense đã có trong ledger expanded của bearer session. Hệ thống liên kết giao dịch đó thay vì thêm cash movement thứ hai. Split sidecar lưu phân bổ từng người và mở một receivable cho tổng phần của mọi người trừ payer; collection tiếp tục dùng `ledger_receivable_collections` và giao dịch thu tiền hiện có.

| Method | Path | Request → response / lỗi quan trọng |
| --- | --- | --- |
| GET | `/bills/eligible-expenses` | Bearer → `{snapshot_id, version, expenses: [{transaction_id, transaction_date, category, amount_vnd}]}`. Tối đa 100 khoản, ngày giảm dần rồi ID tăng dần. Chỉ trả expense thường đã gán tài khoản, chưa có khoản phải thu hoặc bill split trong phiên. Danh sách rỗng trả 200. Thiếu ledger trả 404, phiên classic trả 422. Workspace đối chiếu `snapshot_id/version` trước khi tạo draft. |
| POST | `/bills/drafts` | `{source_transaction_id, payer_participant_id, participants[], items[], base_snapshot_id, base_version}` → `bill_draft_id`, `status=pending`, `base_snapshot_id`, `base_version`, `preview`. Chỉ chấp nhận giao dịch `expense` cùng session/dataset, đúng tổng `items[].amount_vnd`, chưa được liên kết với receivable, và ledger variant `expanded`; `session_id`/`dataset_id` chỉ từ bearer. Route không ghi ledger. |
| POST | `/bills/drafts/{bill_draft_id}/confirm` | Header `Idempotency-Key`; click-confirm rõ ràng → một transaction tạo bill allocation sidecar và `ledger_receivables` link tới giao dịch gốc. Không chèn/sửa giao dịch ledger, nên gross `cash_outflow` không tăng lần nữa. Trả cùng receipt nguyên cả khi replay cùng key/draft; key đã dùng cho draft khác, draft đã hết hạn, source đã được split, hoặc snapshot/version stale → 409. |

`BillParticipantInput` có một `participant_id` opaque, 1–40 ký tự ASCII chữ/số/`_`/`-`; không truyền hoặc lưu tên, điện thoại, địa chỉ hay ghi chú tự do. `BillItemInput` có `item_id`, integer `amount_vnd > 0` và 1–32 `owner_participant_ids` duy nhất. Mỗi participant phải được dùng bởi ít nhất một item; payer phải nằm trong participants. Tổng item không vượt `MAX_VND` và phải bằng nguyên số tiền của giao dịch nguồn. Không nhận số thực hoặc chuỗi số.

UI demo dùng roster cố định `person_an`, `person_binh`, `person_chi`, `person_dung` thuộc nhóm giả lập `Nhóm bạn Demo`; chọn tối đa bốn người. Tên và quan hệ chỉ dùng để hiển thị. Backend vẫn nhận ID participant opaque và lưu phân bổ theo ID; không lưu danh bạ, tạo tài khoản cho participant hoặc đọc profile của các session khác.

Server chia từng item đều cho các owner theo VND nguyên: `divmod(amount_vnd, owner_count)`, phần dư một đồng phân cho owner theo `participant_id` tăng dần. Preview chứa `items[].shares[]`, tổng share của từng participant, `payer_share_vnd`, `receivable_vnd = total_vnd - payer_share_vnd`, và `cash_movement_added=false`. Mỗi item và toàn bộ bill phải đối soát chính xác; share không âm và không bỏ phần dư. Người dùng xác nhận preview bằng `POST /bills/drafts/{bill_draft_id}/confirm`; receipt thêm `receivable_id`, source transaction, tổng, payer share và phân bổ participant. UI phải dùng đúng thao tác xác nhận tường minh như các draft hiện hữu.

Commit giữ nguyên giao dịch source và tổng gross cash outflow. `ledger_bill_splits` lưu phân bổ item/participant, payer share và phần receivable; chỉ sidecar bill này làm giảm source expense trong metric `actual_expense`, nên expense cá nhân còn đúng payer share. Sidecar không đổi semantics gốc; thu hồi không đổi phân bổ gốc. `ledger_receivables` là nguồn số dư phải thu và collection tiếp tục giảm outstanding theo link hiện có. `bill_split_drafts`, receivable, allocation, source và idempotency đều scope cùng session + dataset; ID thuộc session khác trả 404. Input/ownership/source type/tổng sai hoặc thiếu account assignment trả 422; source đã có receivable, snapshot/version cũ, draft hết hạn/đã commit hoặc idempotency key xung đột trả 409. |

| Trường hợp | HTTP | Ý nghĩa |
| --- | --- | --- |
| Không có/sai/hết hạn bearer | 401 | Không tạo draft, không gọi provider. |
| Draft/scenario/plan thuộc phiên khác | 404 | Không tiết lộ object có tồn tại hay không. |
| Snapshot/version cũ, replay key cho draft khác, scenario khác snapshot/horizon | 409 | Client refetch profile/scenario rồi yêu cầu người dùng xem lại. |
| Input sai kiểu/thiếu điều khoản trả góp/horizon sai | 422 | Không tính hoặc lưu dữ liệu đầu vào không hợp lệ. |
| Vượt quota/rate limit | 429 | Không tự retry write với key mới. |

`GET /readyz` chỉ trả `{"status":"ready"}` khi DB kết nối và migration ở version code yêu cầu; nếu không trả 503. `GET /health` tiếp tục là liveness không phụ thuộc DB. Các route này không trả thông tin secret, tên bảng hay dữ liệu tài chính.

## v0.8 — Đối soát ngày trên ledger giả lập

| Method | Path | Request → response |
| --- | --- | --- |
| POST | `/ledger/reconciliation/drafts` | Bearer và `{base_snapshot_id, base_version, transaction_date, entries: [{entry_id, direction, amount_vnd, category}]}` → `{draft_id, status:"pending", base_snapshot_id, base_version, preview:{transaction_date, planned, actual, projected_actual, variance}}`. Mỗi nhóm số có `income_vnd`, `expense_vnd`, `net_vnd`. `planned` và `variance` trả null vì fixture lịch sử không có kế hoạch cho ngày đó. Ngày ISO phải nằm trong kỳ lịch sử và trước ngày chốt. Direction là `income` hoặc `expense`, amount là VND nguyên dương, entry ID là UUID của dòng. |
| POST | `/ledger/reconciliation/drafts/{draft_id}/confirm` | Click xác nhận trên UI và `Idempotency-Key` → một transaction ghi các dòng đối soát và trả `{draft_id, status:"committed", version, transaction_ids, transaction_count, committed_at}`. Transaction IDs do server cấp. Replay cùng key/draft trả cùng receipt. |

Dòng đã xác nhận tham gia truy vấn actual và baseline lịch sử của đúng phiên. `preview.*.net_vnd` là thu nhập ghi nhận trừ chi tiêu cá nhân. `GET /ledger/history` và DWH giữ dữ liệu seed để đối soát, cùng số dư snapshot đã khai báo và lịch planned. Confirm đối soát và confirm chia bill đều tăng session version, làm hết hiệu lực preview/workflow cũ. Hai dòng cùng số tiền có thể là hai giao dịch nếu dùng ID khác. Có thể dùng lại entry ID khi xem preview khác cho cùng dòng chưa ghi. Backend từ chối draft ngoài phiên với 404, form sai hoặc ID lặp trong cùng request với 422. Xung đột phiên bản, entry ID đã commit hoặc idempotency trả 409.

## Đề xuất v0.3 — tầng mở rộng (contract được triển khai một phần)

Theo kế hoạch ở [`docs/release-plan-intelligence.md`](release-plan-intelligence.md) và kiến trúc ở [`docs/architecture-intelligence-layers.md`](architecture-intelligence-layers.md) (IL01/IL02/IL03). Bảng này ghi contract trước khi các phần được nối; trạng thái mới nhất ở từng row và ở v0.5. Bảng v0.1/v0.2 phía trên vẫn là hiện trạng/đề xuất đã chốt trước đó.

| Method | Path dự kiến | Request → response / lỗi quan trọng |
| --- | --- | --- |
| POST | `/tools/query-metric` | **Đã triển khai.** `metric`, `filters` (mặc định `{}`), `period`, `compare?`, `source?` (mặc định `planned`), `metric_version?` (`v1` mặc định), `group_by?` → metric result. Route trả `metric_version` luôn, kể cả khi dùng default v1; đây là field bổ sung, phép tính v1 vẫn giữ nguyên. `session_id` chỉ lấy từ bearer (`current_session()`), không nhận từ body. Input không hợp lệ → 422; session thiếu ledger khi source là ledger → 404. Đọc-chỉ, không ghi audit hay commit. Quy tắc phiên bản, nullable và group-by xem mục v0.5 bên dưới. |
| POST | `/tools/forecast-cashflow` | **Đã triển khai.** `horizon_date` → `snapshot_id`, `as_of`, `horizon_date`, `basis`, `series[]`; mỗi điểm gồm `date`, `median_vnd`, `p10_vnd`, `p90_vnd`. Backend chiếu lịch thu/chi trên snapshot hiện hành với dải minh họa `basis="synthetic"`. FE/voice hiển thị dải với nhãn giả lập. Phiên lấy từ bearer. Route chỉ đọc và horizon trước `as_of` trả 422. |
| POST | `/ingestion/csv-drafts` | **Đề xuất cũ, hoãn ngoài phạm vi mock:** không triển khai route hoặc UI upload. Module parser CSV còn trong repo nhưng không tham gia quy trình hiện tại; xem [mock-data.md](mock-data.md). |

`GET /profile` là API đọc qua bearer. Text gateway dùng `profile.read` trong registry nội bộ, gọi semantic registry cho câu hỏi chi tiêu và dùng baseline ledger cho stress khi hoạch định. Projection theo ngày chạy qua `/tools/forecast-cashflow`. Xác nhận và lưu kế hoạch dùng route riêng sau thao tác trên UI.

### L6.1b — nối `forecast_risk` vào `/tools/optimize-goals` (đã triển khai)

**Điều kiện tạo draft tối ưu.** `POST /plans/drafts` lấy snapshot, horizon và phân bổ từ trạng thái phía server. Với scenario tối ưu, server kiểm tra stress của tháng trọn vẹn đầu tiên sau snapshot và đối chiếu lại phân bổ VND nguyên với reserve trước khi tạo draft. Điều kiện này áp dụng cả khi caller đã tạo scenario mà bỏ qua `forecast_month_start`. Dữ liệu thiếu hoặc horizon không bao phủ cả tháng trả 422. Scenario lệch snapshot, phân bổ không hợp lệ hoặc vi phạm reserve trả 409. Các lỗi giữ nguyên số draft. Scenario mua hàng tiếp tục luồng draft hiện hành.

**Đã triển khai (Finance, `optimizer.py`, và Backend/data, route wiring vào `app.py`).** `optimize_goals()` nhận tham số tuỳ chọn thứ năm, `forecast_risk: forecast_risk.ForecastRiskComparison | None = None` (mặc định `None`, không đổi hành vi của mọi lệnh gọi hiện có — xem `tests/test_optimizer.py::test_optimize_goals_without_forecast_risk_is_byte_for_byte_unchanged`). Khi được truyền, đây là một gate đọc-chỉ chạy **sau** khi mọi kết quả khác đã tính xong: nó không tự tính lại hay sửa `allocation`/`reserve_vnd`, chỉ đọc `forecast_risk.stress.shortfall_vnd` (đã tính sẵn bởi `forecast_risk.compare_monthly_forecast_risk()`) và, nếu dương trong khi `feasible` baseline là `True`, ép `feasible` thành `False`, giữ giá trị gốc ở `baseline_feasible`, và thêm các field minh bạch `forecast_risk_checked`, `forecast_stress_breach`, `forecast_basis_calibrated` (luôn `False` hôm nay vì `basis` luôn `"synthetic"` — xem `forecasting.py`), `forecast_risk_basis`, `forecast_risk_source`, `forecast_risk_seed_version`, `forecast_risk_cutoff_date`, `forecast_month_start`. `forecast_risk.snapshot_id`/`horizon_date` không khớp lệnh gọi → `ValueError` (422 ở route, cùng quy ước các `ValueError` khác của module này).

**Route (`app.py`'s `optimize_goals_route`): `POST /tools/optimize-goals` nhận thêm trường tuỳ chọn `forecast_month_start: date | None = None`.** Bỏ qua trường này (mặc định) giữ hành vi route y hệt trước khi có field này — không gọi `forecast_ledger()`, không gate, cùng object `forecast_risk=None` qua `optimize_goals()` (xem `tests/test_api.py::test_optimize_goals_route_without_forecast_month_start_matches_pre_l61b_behavior`). Khi có, route tự gọi `forecast_ledger()` (đọc trong cùng connection với `_load_profile`/`fetch_draft_history`) để lấy baseline thu/chi trung vị 3 tháng gần nhất.

**Review round 3 resolution (đã triển khai, thay thế hoàn toàn round 2's equality check):** round 2 từng yêu cầu `request.forecast_month_start` phải khớp đúng `forecast_ledger()`'s own `forecast_month` (tháng kế tiếp sau tháng hoàn chỉnh gần nhất) — nhưng tháng đó, với dữ liệu demo hiện tại, luôn trùng tháng chứa `snapshot.as_of` (vì `demo_datasets` có CHECK constraint `history_end < as_of_date` trong `db_schema.py`), trong khi `compare_monthly_forecast_risk()` (`forecast_risk.py`, do Finance giữ, **không bị sửa ở đây**) luôn yêu cầu `forecast.month_start` phải **sau** `snapshot.as_of`. Hai ràng buộc đó không thể cùng thoả — route sẽ luôn 422 ở bước `compare_monthly_forecast_risk()` dù caller gửi đúng tháng `forecast_ledger()` dự báo (xem lịch sử sửa đổi của file này, "review round 2" cũ, nay đã bỏ).

Thay vào đó, route tự tính `eligible_month_start` — **ngày 1 của tháng dương lịch trọn vẹn đầu tiên sau `as_of`** (ví dụ `as_of` trong tháng 11 → `eligible_month_start` là 1/12), dùng `finance._add_months(date(as_of.year, as_of.month, 1), 1)` (tái dùng helper cộng tháng đã có, không viết logic cộng tháng mới) — đảm bảo luôn thoả `eligible_month_start > as_of`, tức luôn qua được điều kiện của `compare_monthly_forecast_risk()` mà không cần sửa file đó. Route đối chiếu `request.forecast_month_start` với `eligible_month_start`; khác → 422 với message nêu rõ tháng đúng (`"forecast_month_start must equal the nearest eligible future month (<eligible_month_start>); ..."`). Chỉ khi khớp, route mới dựng `forecast_risk.MonthlyForecast` với `month_start=eligible_month_start`, dùng `predicted_income_vnd`/`predicted_expense_vnd` trung vị 3-tháng của `forecast_ledger()` làm **độ lớn ước lượng kiểu "một tháng điển hình" áp cho tháng tương lai gần nhất đủ điều kiện** — không phải tuyên bố `forecast_ledger()` dự báo riêng cho chính tháng dương lịch đó; `basis="synthetic"` và `forecast_basis_calibrated=False` (đã có sẵn trong response) đã truyền tải đúng mức độ chưa-calibrate này. (`source="synthetic_ledger"`, `basis`/`seed_version` lấy nguyên từ kết quả `forecast_ledger()`, `cutoff_date=None` vì `LedgerForecastResult` không có field này.) Sau đó route gọi `compare_monthly_forecast_risk(snapshot, forecast, request.horizon_date)`, truyền kết quả vào `optimize_goals(..., forecast_risk=...)` trước khi lưu `scenario` (assumptions ghi thêm `forecast_month_start` khi có). Mọi lỗi tính hợp lệ khác từ `compare_monthly_forecast_risk()` (ví dụ `horizon_date` không phủ hết tháng đó) vẫn là `ValueError` con, map 422 theo đúng quy ước các route khác — nhưng với `eligible_month_start` luôn hợp lệ theo điều kiện "future month", nhánh đó không còn luôn-422 như round 2.

**Quyết định UX cho `InsufficientLedgerHistoryError` (Backend/data, đã chốt): trả 422 với message rõ ràng, không âm thầm bỏ qua gate.** Lý do: `forecast_month_start` là một yêu cầu tường minh "hãy risk-check tháng này"; nếu `forecast_ledger()` không đủ lịch sử (< 4 tháng hoàn chỉnh) để tạo baseline, route không có gì để risk-check, và trả `feasible` (dù `True` hay `False`) trong trường hợp đó sẽ là một tuyên bố ngầm rằng gate đã chạy khi thực ra nó không chạy được — vi phạm trực tiếp nguyên tắc AGENTS.md "không để kết quả tuyên bố nhiều hơn những gì đã được xác minh". 422 cũng khớp quy ước `ValueError`→422 sẵn có của module này (`InsufficientLedgerHistoryError` là một `ValueError`), và khớp quy ước `/tools/forecast-ledger`'s own mapping của chính lỗi này. `LedgerDatasetNotFoundError` (phiên không có ledger) map 404, cùng quy ước route đó — trong thực tế không thể xảy ra qua luồng `/demo/session` bình thường vì mọi phiên demo đều được seed ledger, nhưng được giữ lại phòng hờ. Test: `tests/test_api.py` (`test_optimize_goals_route_without_forecast_month_start_matches_pre_l61b_behavior`, `test_optimize_goals_forecast_month_start_with_insufficient_ledger_history_returns_422`, `test_optimize_goals_forecast_month_start_mismatch_returns_422`, `test_optimize_goals_forecast_gate_fires_through_route_on_stress_breach`, `test_optimize_goals_forecast_gate_does_not_fire_without_stress_breach`, `test_optimize_goals_forecast_gate_is_session_isolated`).

## v0.4 — bộ hồ sơ mock và ledger lịch sử tổng hợp (đã triển khai)

Dữ liệu tổng hợp phục vụ demo và kiểm thử. Giao dịch được gắn `basis="synthetic"`. Catalog và history phục vụ QA. UI sản phẩm đọc kết quả tổng hợp qua hội thoại.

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
| POST | `/tools/query-metric` | Body `source?: "planned" \| "ledger"` (mặc định `planned`), `metric_version?: "v1" \| "v2"` (mặc định `v1`), `group_by?: "date" \| "category"`. Metric là `net_cashflow`, `actual_expense`, `cash_outflow` hoặc `savings_rate`. `session_id` chỉ lấy từ bearer; ledger source chỉ đọc dataset cùng session và trả `basis`/`seed_version`. Version `v1` giữ nguyên công thức savings rate cũ (clamp `[0,1]`, zero income → `0.0`); v2 cho tỷ lệ âm và trả `null` khi income bằng 0. `value`, `compare_value`, `delta` được serialize thành JSON `null` khi không xác định; `delta` là null nếu một trong hai giá trị so sánh null. `cash_outflow` ledger gồm các dòng tiền ra ngoài, kể cả trả gốc/chi hộ; loại chuyển nội bộ, không trừ refund. `actual_expense` là chi tiêu tiêu dùng ròng refund, không gồm trả gốc/chi hộ/thu hồi phải thu; source expense có `ledger_bill_splits` dùng payer share (source amount trừ receivable sidecar) đúng một lần. Grouping chỉ hợp lệ cho `source="ledger"`, `metric="actual_expense"`, không có `compare`; từng group là VND nguyên, key ngày ISO hoặc category, được sắp xếp theo key, và tổng group luôn bằng scalar `value` (kể cả kỳ rỗng hoặc net refund âm). Bỏ `group_by` giữ response scalar; `metric_version` là field additive. Category/filter/version/grouping sai → 422; session không có ledger → 404. |
| POST | `/tools/forecast-ledger` | Body không có ID. Backend đọc ledger của session, tính baseline thu/chi tháng kế bằng trung vị **3 tháng hoàn chỉnh gần nhất** (VND nguyên), trả `forecast_month`, `predicted_income_vnd`, `predicted_expense_vnd`, `predicted_net_vnd`, `basis="synthetic"`, `seed_version`, `backtest` và `artifact`. Artifact có `source="ledger"`, source table, dataset/snapshot, phiên bản phương pháp, cutoff trước horizon, horizon start/end, coverage, tháng train, số fold backtest và MAE holdout. Mỗi fold dùng ba tháng hoàn chỉnh đứng trước target; query bỏ dòng từ/ sau `as_of`, nên giao dịch hiện tại/tương lai không lọt vào history. Đây là provenance của baseline trên dữ liệu synthetic, không phải bằng chứng dự báo người dùng thật. Ít hơn 4 tháng hoàn chỉnh → 422; session không có ledger → 404. Route chỉ đọc; không thay đổi projection theo ngày của `/tools/forecast-cashflow`. |

Text gateway dùng metric typed để trả lời chi tiêu tháng. Baseline ledger phục vụ QA và đi vào workflow v0.7 như số liệu cho kịch bản stress giả lập. Kết quả planning ghi kỳ của baseline và kỳ áp dụng stress riêng.

Registry hiện có `net_cashflow`, `actual_expense`, `cash_outflow` và `savings_rate`. Endpoint HTTP đã nhận/forward `metric_version` và luôn trả version có hiệu lực. Mặc định v1 bảo toàn công thức legacy; version không biết bị từ chối.

### Phiên bản metric và grouping

Request `metric_version` nhận `"v1"` hoặc `"v2"`, mặc định `"v1"`; response luôn có version. V1 giữ nguyên công thức legacy cho `savings_rate`: `1 - expense/income`, clamp `[0,1]`, income bằng 0 trả `0.0`. V2 dùng `(recognized_income - actual_expense) / recognized_income`, cho phép tỷ lệ âm và income bằng 0 trả JSON `null`. Nếu `value` hoặc `compare_value` là `null`, `delta` là `null`. Tiền vẫn là VND nguyên; float chỉ dùng cho tỷ lệ.

Với ledger, `cash_outflow` là tổng gross các dòng tiền ra ngoài: gồm expense, trả gốc và chi hộ; bỏ qua vế chuyển nội bộ, không trừ refund (refund là cash inflow). `actual_expense` là tiêu dùng: loại chuyển, trả gốc, chi hộ và thu hồi phải thu; refund trừ vào chi phí theo ngày/category ghi nhận. Nếu một expense source có bill split, `ledger_bill_splits.receivable_vnd` được trừ một lần trong metric để chỉ giữ payer share; nguồn movement vẫn giữ tổng tiền đầy đủ cho `cash_outflow`. `net_cashflow` là chuyển động tiền thuần bên ngoài, loại vế internal transfer. Planned `cash_outflow` là tổng cashflow item `kind=expense`.

`group_by` chỉ hỗ trợ `actual_expense` với `source="ledger"`; chiều là `date` hoặc `category`. Không kết hợp `compare`. Response thêm `group_by` và `groups: [{key, value}]`; mỗi `value` là VND nguyên, key được sắp xếp, và tổng các nhóm bằng `value` scalar. Refund được trừ trong group tương ứng, nên một group có thể âm. Kỳ không có dòng trả `value=0` và `groups=[]`. Khi bỏ qua `group_by`, response chỉ có scalar metric fields (cộng version field luôn trả).

### Preference từ lựa chọn đã xác nhận (L5.2 đã triển khai)

Preference v1 (`confirmed_plan_choices_v1`) chỉ dùng `drafts.kind IN ('plan','restore')` có `status='committed'`, plan row cùng session và idempotency receipt khớp `draft_id`/`plan_id`/`status`/`version`. Pending, expired, receipt sai, profile draft, shape không nhận biết và transcript không phải tín hiệu. `POST /tools/optimize-goals` gọi `compute_priority_preference()` đúng một lần; object `preference` có `version`, `signal_source`, `confirmed_signal_count`, `priority_hint`, `explanation`, `explanations`, được trả trực tiếp và lưu trong `assumptions.preference` của scenario. Chỉ `priority_hint` đi vào objective optimizer hiện có; hard-deadline phase và risk/reserve checks không đổi. Object chỉ chứa version, counts, goal IDs và lời giải thích template; không chứa transcript hay free text. Caller cũ vẫn có thể dùng `compute_priority_hint()` wrapper. Preference explicit do người dùng đặt riêng chưa có API/UI.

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

`agent/read_tools.py` bind context từ session đã xác thực và snapshot của lượt hội thoại. `profile.read` nhận object rỗng và trả snapshot, ngày chụp, số dư, reserve và goal descriptors. `metric.query` nhận metric, source, period, filter và `metric_version?: "v1"|"v2"` theo allowlist; mặc định v1. Với ledger, cả kỳ phải nằm trong manifest. `forecast.monthly_ledger` nhận object rỗng và trả tổng dự báo tháng cùng provenance artifact gồm basis, seed/model version, cutoff, horizon, coverage, training months và holdout evidence. Registry chỉ nhận các tên tool trên và từ chối trường dư. Hồ sơ chi tiết và ledger đầy đủ được đọc ở backend. Provider realtime sẽ đăng ký tool khi adapter được triển khai.

### v0.8 — Thu nhập, nhóm theo tháng và profile theo tác vụ

`POST /tools/query-metric` bổ sung `total_income`. Nguồn planned cộng các dòng thu đã khai báo. Nguồn ledger chỉ tính thu nhập canonical từ lương, freelance và trợ cấp. `group_by="month"` áp dụng cho `total_income` và `actual_expense` nguồn ledger, dùng riêng với `compare`. Trả `groups: [{key: "YYYY-MM", value}]` có cả tháng rỗng, theo thứ tự tăng dần và tổng bằng `value`. Kỳ giới hạn 120 tháng khi dùng nhóm tháng. Request scalar, nhóm ngày và nhóm category giữ hành vi cũ.

Hai tool đọc nội bộ `profile.completeness` và `profile.preferences` dùng snapshot/phiên đã xác thực. Completeness kiểm dữ kiện còn thiếu theo tác vụ. Preferences đọc reserve, ưu tiên goal đã khai báo và hint từ plan receipt của đúng phiên, chỉ cho các goal trên snapshot. Metric ledger trả `history_scope` là `seed_only` hoặc `seed_plus_confirmed_reconciliation` khi kỳ truy vấn hoặc kỳ so sánh có dòng đối soát đã xác nhận. Planned không có trường này.

### v0.8 — Baseline chi tiêu và dòng tiền stress

`/tools/forecast-ledger` phiên bản `rolling_median_3m_v2` đồng nhất `predicted_expense_vnd` với chi tiêu cá nhân từ L3. Route bổ sung `predicted_cash_outflow_vnd`, trung vị tiền thực ra ngoài từ cùng ba tháng. Tiền ra tính khoản chi gốc, trả gốc nợ và chi hộ, loại chuyển nội bộ và không bù refund. Planning dùng tiền ra ở đầu tháng stress. Tách phần phải thu từ một khoản chi gốc làm đổi chi tiêu cá nhân nhưng giữ nguyên tiền ra và kết quả stress trên cùng dữ liệu tiền mặt. Artifact và planning ghi `history_scope` và `source_table`, dùng `ledger_transactions+ledger_reconciliation_entries` khi nguồn forecast có dòng đối soát đã xác nhận.

## Realtime WebRTC

`POST /realtime/session` nhận bearer FinTwin và `{sdp_offer}`, trả `{sdp_answer, realtime_session_id}`. Server dùng key runtime để trao đổi SDP với OpenAI. Phiên chỉ chép lời theo lượt do người dùng kết thúc. Transcript đi qua `POST /agent/turns` để áp dụng cùng kiểm tra snapshot, workflow và tool. Realtime trả 503 khi cấu hình chưa bật hoặc thiếu key, 429 khi vượt quota, và 502 khi upstream lỗi.

`POST /realtime/session/{realtime_session_id}/close` dùng bearer và body rỗng. Server đối chiếu ID phiên realtime nội bộ với phiên FinTwin để đóng call upstream. Trả 204 sau khi đóng và khi gửi lại cùng ID đã đóng. ID ngoài phiên hoặc không tồn tại trả 404. Trình duyệt dừng microphone và peer connection khi thoát hoặc gặp lỗi.

Session realtime không cung cấp tool khai báo cho provider. Quyền ghi kế hoạch vẫn thuộc thao tác xác nhận trên UI. [Hướng dẫn WebRTC của OpenAI](https://developers.openai.com/api/docs/guides/voice-webrtc?voice-api=realtime) · [Trạng thái nghiệm thu](release-gates.md)

### Adapter voice nội bộ (VO-2/3/5)

- `POST /voice/transcribe` cần bearer FinTwin, `Content-Type: application/octet-stream` và PCM16LE mono 16 kHz, tối đa 30 giây (960.000 byte). Response `{transcript}` có tối đa 2.000 ký tự. Chuỗi rỗng nghĩa là chưa nghe rõ. Web giữ audio và transcript trung gian trong bộ nhớ; transcript cuối được gửi như `input_text` tới `/conversations/{id}/turns` cùng cursor và UUID của lượt, rồi lưu như tin nhắn người dùng trong hội thoại.
- `POST /voice/speech` cần bearer FinTwin và JSON `{turn_id, snapshot_id}`. Giá trị đọc lấy từ lượt gần nhất đã lưu thành công của phiên, dù lượt đó đến từ `/agent/turns` hay `/conversations/{id}/turns`; bản text chỉ giữ trong bộ nhớ với TTL 120 giây. Server kiểm chủ phiên, snapshot, version và lượt. Response stream PCM16LE mono 24 kHz, `Content-Type: application/octet-stream` và `Cache-Control: no-store`. Endpoint không nhận text tùy ý. Mã lỗi gồm 404 khi không có lượt, 409 khi dữ liệu/lượt đã cũ, 429 khi quá tải, 503 khi voice chưa bật hoặc worker không sẵn sàng.
- API gọi worker tại `FINTWIN_VOICE_WORKER_URL` bằng `FINTWIN_VOICE_WORKER_TOKEN` giữ ở server. Worker nhận PCM tại `/internal/voice/transcribe` và `{text}` tại `/internal/voice/speech`. Chạy worker trên loopback hoặc mạng nội bộ. Không lưu audio hoặc transcript trung gian trong DB hay log; transcript cuối do người dùng gửi được lưu như tin nhắn hội thoại. Cờ `VITE_FINTWIN_LOCAL_VOICE_ENABLED` và `VITE_FINTWIN_DUPLEX_VOICE_ENABLED` bật adapter web và chế độ nghe liên tục tương ứng. Ghi kế hoạch vẫn cần xác nhận UI.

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

Client có thể gửi `request_id` (UUID) để nhận diện một lượt nhập hoặc một transcript đã chốt. Khi thử lại vì mất phản hồi, gửi lại cùng UUID và cùng body. Trong cùng tiến trình API, hệ thống giữ kết quả thành công trong 10 phút, theo phiên bearer. Gửi lại trong khi lượt đang chạy, đổi body, hoặc dùng kết quả thuộc snapshot, version hay workflow đã cũ trả 409. UUID này chỉ dùng để chống xử lý trùng và server vẫn cấp `turn_id`. Cơ chế xác nhận kế hoạch giữ `Idempotency-Key` riêng.

`Tra cứu` (có thể bỏ dấu hai chấm và dấu tiếng Việt) và các câu hỏi đọc dữ liệu được nhận diện rõ có thể xen vào luồng hoạch định. Chúng trả kết quả đọc và giữ nguyên workflow ở server. Client tiếp tục dùng workflow cursor hiện hành. Cursor đã gửi kèm nhưng hết hiệu lực trả 409.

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

Lời chào ngắn được phân loại thành intent `greeting` trước LLM fallback. `/agent/turns` trả câu chào cố định, không gọi công cụ tài chính và không phát event.

Lượt hỏi chi tiêu lịch sử nhận mẫu như “Tổng chi tiêu thực tế tháng 10/2026 là bao nhiêu?” hoặc “Tháng 10/2026 tôi đã chi bao nhiêu?”. Server đọc `actual_expense` nguồn ledger theo bearer. `assistant_text` ghi tổng VND và nhãn dữ liệu tổng hợp. Nếu thiếu tháng/năm, kỳ vượt manifest hoặc phiên thiếu ledger, phản hồi giải thích dữ liệu còn thiếu và không đưa số tiền. Kết quả này không phát UI event.

- Câu hỏi tóm tắt tài chính/chi tiêu an toàn gọi typed `financial-summary`. Nếu người dùng không nêu ngày hoặc khoảng thời gian, router dùng `as_of` của snapshot và nói rõ mốc đó. Với “trước kỳ lương”, server dùng ngày trước khoản thu mang nhãn lương kế tiếp trong lịch của snapshot. Nếu không xác định được kỳ lương tương lai, trợ lý hỏi ngày và không phát card dòng tiền. Ngày ISO hoặc khoảng thời gian được nêu rõ (`N ngày/tháng tới`, `tháng này`, `hết năm sau`) được giải thành ngày cụ thể trong adapter và kiểm tra ở server.
- Với lịch trả góp, câu sửa rõ dạng “6 tháng, à thôi 12 tháng” dùng kỳ hạn sau từ sửa. Nếu có nhiều kỳ hạn xung đột và chưa xác định lựa chọn, trợ lý hỏi lại trước khi mô phỏng.
- Các câu “phương án vừa rồi có ảnh hưởng quỹ dự phòng không?”, “còn phương án đầu tiên?” và “so sánh hai phương án đó” dùng ID và thứ tự phương án đã trả trong phiên hiện hành. Phương án không rõ khi có nhiều lựa chọn thì hỏi số thứ tự. “Tôi chọn phương án đó” chỉ tạo nháp khi có đúng một phương án hoặc có phương án vừa được chỉ rõ. ID lấy từ server và được kiểm lại theo session, snapshot, version, cùng workflow/revision nếu có. Nháp vẫn cần xác nhận trên màn hình. Kết quả mô phỏng mua hàng có thêm `events[].payload.scenario.scenario_id` để xác định phương án đã hiển thị.
- Ý định mô phỏng mua hàng chỉ gọi typed `simulate-purchase` khi có đủ số tiền VND dương, hình thức thanh toán, ngày mua và horizon. Trả góp còn cần `term_months`, `total_fees_vnd`, `first_due_date`; nếu thiếu trường nào thì hỏi lại và không ghi scenario/draft.
- Ý định tạo bản nháp chỉ gọi theo thứ tự `simulate-purchase` → `POST /plans/drafts` với `scenario_id` và snapshot/version server đọc lại. Tạo draft không xác nhận hoặc commit; UI vẫn phải yêu cầu click/tap xác nhận qua route confirm hiện có.
- Text khác hoặc không parse được thì thử LLM fallback v0.9 nếu được bật, sau đó mới yêu cầu clarification; không tự chọn horizon, amount, payment type, SQL, URL hay tool khác. Các số cuối chỉ lấy từ response tool BE đã xác minh. Transcript không lưu.

Bearer sai/hết hạn → 401; stale `snapshot_id` → 409; request body sai shape/giới hạn → 422; vượt `FINTWIN_AGENT_TURN_RATE_LIMIT` trong `FINTWIN_AGENT_TURN_RATE_WINDOW_S` → 429; tool validation/ownership errors giữ status 4xx của route BE tương ứng. Nếu snapshot đổi trong lúc xử lý, gateway trả 409 và không phát event cho snapshot cũ. `turn_id` và rate limit hiện dùng trạng thái process-local; triển khai nhiều worker cần shared turn sequencing/rate limiting trước public release.

### v0.9 — LLM fallback cho câu tự nhiên (DeepSeek, đã triển khai)

Request và response của `POST /agent/turns` không đổi. Khi bật LLM, server phân loại lượt mới trước khi mở workflow planning, kể cả khi parser đã nhận diện được câu. Lời chào, tra cứu, lượt tiếp nối purchase đã nhận diện và workflow đang mở có cách xử lý riêng. Nếu model không khả dụng hoặc trả `unknown`, parser deterministic vẫn là phương án dự phòng. LLM có thể chọn planning hoặc phân biệt yêu cầu mua hàng với câu chứa từ khóa planning; các route khác tiếp tục dùng quy tắc kết hợp hiện có.

- Model nhận `today` (ngày hồ sơ), `calendar` (tháng này/trước/sau, năm nay/sau tính sẵn từ `today`), `planning_in_progress`, `goal_names` và `user_text`. Model không thấy session/workflow/snapshot/goal ID, bearer, số dư hay ledger. Đề xuất v0.13 (chưa triển khai) cho vòng đọc xem kết quả tổng hợp của dữ liệu demo; xem mục cuối tài liệu.
- Model trả một JSON object trong schema đóng: `intent` thuộc `summary`, `historical_expense`, `purchase`, `planning`, `unknown` (và các loại v0.10 bên dưới), cùng các trường đã trích xuất. Server validate strict: VND là số nguyên trong `[1, 100.000.000.000]`, ngày ISO trong khoảng `as_of − 400 ngày` đến `as_of + 3660 ngày`, field lạ thì bỏ cả câu trả lời. Ngày ngoài khoảng bị bỏ và hệ thống hỏi lại.
- Model chỉ diễn giải ý định và tham số theo schema. Sau khi kết hợp parser và model, server chỉ mô phỏng khi số tiền khớp chính xác với cách ghi hoặc cách đọc đã xác minh trong câu. Nếu câu nêu khoảng giá, số gần đúng, số âm hoặc không xác minh được đính chính, agent hỏi lại. Trong planning, ngày parser đọc được thắng ngày của model. Mục tiêu được server đối chiếu với mục tiêu hiện có trong hồ sơ.
- Dữ kiện mua hàng làm route mô phỏng từ chối (ví dụ ngày tính đến trước ngày mua) được trả thành câu hỏi lại kèm phần đọc lại, không thành HTTP 422.
- Khi purchase được thực thi từ một cách đọc không chắc chắn (của model, hoặc của parser khi model không gọi được), `assistant_text` bắt đầu bằng “Mình hiểu yêu cầu là: …” và đọc lại số tiền, cách trả, các ngày, kỳ hạn, phí. Mọi số kết quả vẫn lấy từ `simulate-purchase`, `financial-summary`, metric ledger hoặc optimizer. Model không có intent xác nhận; tạo bản nháp vẫn chờ click confirm.
- Lỗi mạng, timeout, HTTP lỗi, JSON hỏng, output ngoài schema, hoặc vượt `FINTWIN_LLM_GLOBAL_RATE_LIMIT` trong `FINTWIN_LLM_GLOBAL_RATE_WINDOW_S` (mặc định 60 lần/60 giây cho cả tiến trình) đều quay về phản hồi clarification như khi tắt LLM; route không trả lỗi mới.
- Cấu hình runtime: `FINTWIN_LLM_ENABLED`, `FINTWIN_LLM_PROVIDER=deepseek`, `FINTWIN_LLM_BASE_URL` (https), `FINTWIN_LLM_MODEL`, `FINTWIN_DEEPSEEK_API_KEY`, `FINTWIN_LLM_TEMPERATURE`, `FINTWIN_LLM_MAX_TOKENS`, `FINTWIN_LLM_TIMEOUT_S`. Bật mà thiếu key hoặc URL không phải https thì app lỗi lúc khởi động. Không log prompt, câu người dùng, response hay key. Câu người dùng được gửi tới máy chủ DeepSeek; demo chỉ dùng dữ liệu giả lập. Số đo chất lượng: [evals/llm_nlu](../evals/llm_nlu/README.md).
- Timeout NLU mặc định là 7 giây mỗi lần gọi. Web dùng ngân sách 25 giây cho cả lượt HTTP và các lần retry cùng UUID.

### v0.10 — Câu hỏi đọc dữ liệu và so sánh cách trả qua `POST /agent/turns` (đã triển khai)

Request và response không đổi; chỉ thêm loại câu được hiểu. Parser deterministic (`agent/insights.py`) nhận các câu đơn giản; câu khác đi qua LLM fallback v0.9 với schema đóng mở rộng (`metric`, `balance_forecast`, `spending_forecast`, `profile`, `compare_payment`, `ui_only`). Model chỉ trích xuất tham số; mọi số trong câu trả lời là kết quả của tool BE (hiệu số giữa hai kỳ là phép trừ hai số nguyên tool trả về).

| Loại | Tool | Event | Ghi chú |
| --- | --- | --- | --- |
| `metric` | read registry `metric.query`, nguồn ledger | không | `actual_expense` (lọc `category` ledger), `total_income`, `net_cashflow`, `savings_rate` (v2), `cash_outflow`; kỳ là các tháng trọn vẹn tới tháng hồ sơ; `compare_previous` đọc thêm kỳ liền trước cùng độ dài; `breakdown` dùng `group_by=category` và đọc ba nhóm lớn nhất. Nhóm tháng và xếp hạng xem quy tắc bên dưới. Kỳ ngoài manifest hoặc phiên không có ledger thì không đưa số. Câu hỏi lịch sử v0.6 nay đi qua nhánh này. |

**Nhóm tháng trong hội thoại (03/12/2026).** Bộ hiểu và `MetricArguments` nhận thêm `group_by: "month" | "category" | null`, `ranking: "max" | "min" | null`. “Trong năm nay tháng nào tôi chi nhiều nhất” là `expense`, `group_by=month`, `ranking=max`; “khoản nào nhiều nhất” mới là nhóm category. `breakdown` cũ vẫn tương thích nhưng không được ghi đè nhóm tháng. Nhóm tháng hiện hỗ trợ thu nhập và chi tiêu thực tế (kể cả lọc category); metric khác phải báo chưa hỗ trợ, không đổi sang tổng hoặc danh mục. Không kết hợp nhóm với so sánh kỳ trước. Ranking thiếu nhóm tháng phải hỏi lại.

Server lấy đủ các nhóm tháng từ registry đã ràng buộc session/snapshot, tự tìm cực trị và trả **tất cả tháng đồng hạng**; LLM không tính số hoặc chọn tháng thắng. Kỳ theo năm được giao với các tháng trọn vẹn trong manifest; nếu chỉ có một phần năm, phải nêu rõ kỳ đã xét và không kết luận cho phần chưa có dữ liệu. Không có giao thì trả thiếu dữ liệu, không đổi sang năm khác. Thiếu kỳ phải hỏi năm/khoảng tháng, không tự lấy một tháng để xếp hạng. Tháng không chi tiêu trong kỳ có dữ liệu vẫn tham gia với giá trị 0. Cả `/agent/turns` và hội thoại lưu dùng cùng đường thực thi đọc, không tạo draft/plan hay thay snapshot.
| `balance_forecast` | `/tools/forecast-cashflow` | không | Đọc điểm cuối chuỗi tới ngày hỏi: trung vị và dải p10–p90 giả lập. Thiếu ngày thì hỏi lại. |
| `spending_forecast` | read registry `forecast.monthly_ledger` | không | Thu, chi, dư dự báo của `forecast_month`; nếu người dùng hỏi tháng khác thì nói rõ chỉ có dự báo tháng đó. |
| `profile` | snapshot hiện tại | không | Đọc lại số dư, dự trữ, khoản thu chi, mục tiêu. |
| `compare_payment` | `simulate-purchase` cho từng cách trả, rồi `compare-options` | `ui.comparison` (payload = response `compare-options`) | Số tiền, kỳ hạn và phí trả góp, ngày hoãn phải do người dùng nêu. Ngày mua (hôm nay), kỳ góp đầu (sau ngày mua một tháng) và mốc tính đến (ít nhất 3 tháng và hết kỳ góp) được server điền và nói rõ là giả định. Chỉ ghi `scenarios`, không tạo draft hay plan. Khi câu không thực sự so sánh (không có “hay” giữa hai nhóm cách trả, không có từ như “so sánh”, “lợi hơn”), cách đọc so sánh của model được đổi về một purchase. |
| `ui_only` | không | không | Chia hóa đơn, đối soát/sửa giao dịch, sửa hồ sơ, chuyển tiền/thanh toán: trả lời hướng tới luồng UI tương ứng (hoặc nói FinTwin không chuyển tiền), không ghi gì. “Chuyển khoản một lần” trong câu mua hàng vẫn là cách trả. |

Quy tắc trộn: parser thắng khi nó đọc được câu và câu không có dấu hiệu khác. Model được thay cách đọc của parser khi parser không ra intent dùng được, khi câu summary có từ gợi ý câu hỏi khác (dự báo, so với, thu nhập, danh mục…), khi câu tổng chi tiêu không có danh mục mà parser biết, và khi purchase thực ra là câu so sánh. Cập nhật hồ sơ bằng lời nói (tạo profile draft từ câu nói) chưa làm: cần thêm một loại `ui.draft` cho profile và thẻ xác nhận ở web.

### v0.11 — Frame mua sắm nhiều lượt qua `POST /agent/turns` (đã triển khai, 01/12/2026)

Request và response không đổi. Server nhớ các dữ kiện mua sắm/so sánh của lượt trước để hiểu câu tiếp nối. [Thiết kế](agent-README.md#41-context-và-trí-nhớ-hội-thoại-p2-p3-p6)

| Quy tắc | Hành vi |
| --- | --- |
| Phạm vi | Một frame mỗi session, chỉ dùng ngoài workflow planning và ngoài `Tra cứu:`. Frame gắn với `snapshot_id` và `version`; hồ sơ đổi thì frame bị bỏ. Hết hạn sau 4 lượt không liên quan hoặc 15 phút. |
| Nội dung | Chỉ slot có kiểu: số tiền, cách trả, các ngày, kỳ hạn, phí, phương án so sánh, ngày hoãn, nguồn `user`/`default` của từng slot. Không lưu text thô. |
| Câu tiếp nối | Câu chỉ chứa slot ("12 tháng", "phí 0 đồng", "không phí", "thế còn trả thẳng thì sao?", "thế còn 20 triệu") được ghép vào frame. "Thế còn / so với" + cách trả khác thì thành `compare_payment`. |
| Số tiền | Số tiền mới chỉ thay số cũ khi `supported_purchase_amount` xác nhận từ câu hiện tại. Số nói mơ hồ ("khoảng 22 triệu") làm xoá số tiền và hỏi lại, không tái dùng số cũ. |
| Mặc định và hỏi lại | Ngày mua mặc định hôm nay, kỳ đầu sau một tháng, mốc xem 6 tháng (hoặc hết kỳ góp nếu dài hơn), và được nói rõ là giả định. Không bao giờ mặc định số tiền, kỳ hạn hay phí. Thiếu nhiều trường thì hỏi từng câu một. |
| Ghi dữ liệu | Câu tiếp nối không tạo draft trừ khi người dùng nói rõ "tạo bản nháp". Tạo draft xong thì frame bị xoá. "Đồng ý lưu" ngoài workflow trả lời nhắc bấm xác nhận trên UI, không ghi gì. |

| Câu không khớp route nào | Khi bật LLM, server gửi **chỉ** `{"user_text": …}` (`agent/smalltalk.py`) để model trả `{"reply": …}` tự nhiên: chào lại, đồng cảm, từ chối mềm câu hỏi đầu tư, lái câu lạc đề về tài chính. Reply phải qua `output_guard` với fact set rỗng: không có số, không có câu "đã lưu/chuyển", không tư vấn đầu tư, tối đa 400 ký tự. Trượt guard hoặc LLM tắt thì dùng câu mẫu "Mình chưa hiểu ý bạn lắm…". Không có event, không ghi gì. Model trả thêm `data_question`. Khi true và semantic planner đã cấu hình, server tra qua `_semantic_ask` (catalog) trước. Tra được thì câu trả lời lấy số từ ledger; không tra được (422/503/404) thì dùng reply trung thực của model, ví dụ "sổ không ghi tên người nhận". |
| Định dạng `assistant_text` | Nhánh summary, purchase, compare và tư vấn chủ động viết tiền dạng "25.000.000 đồng" và ngày dạng "28/11/2026", lấy từ `FactSet` của cùng kết quả tool dựng UI event. Payload event vẫn là số nguyên VND và ngày ISO. Client không được parse số từ `assistant_text`. |

Giới hạn: store nằm trong process (giống turn replay), mất khi restart và không chia sẻ giữa nhiều worker. Frame chưa được gửi cho LLM làm context.

## v0.7 — Multi-turn planning workflow (`POST /agent/turns`)

The existing v0.6 text and purchase intents remain compatible. Planning is a deterministic allowlist workflow over the authenticated session's existing goals; the request never supplies financial identity, SQL, tool names, forecast values, scenario IDs or confirmation commands.

### Request additions

```json
{
  "input_text": "Ưu tiên mục tiêu Emergency fund, đến ngày 2027-10-01",
  "snapshot_id": "snapshot-id-từ-GET-profile",
  "workflow_id": "workflow-id-do-server-cấp",
  "workflow_revision": 0
}
```

`workflow_id` and `workflow_revision` are both omitted to start a planning task. The server creates the workflow ID and derives its owner exclusively from the bearer session. On every follow-up, the browser echoes both values from the preceding response. The ID is only a correlation check and all database reads/updates still include the authenticated `session_id`; a foreign, unknown, or superseded workflow returns 409. Omitting one of the two fields or passing a negative/non-integer revision returns 422. A stale revision returns 409 before any scenario or draft side effect.

Workflow state is persisted in `agent_workflows`, one active task per session, with `snapshot_id`, `base_version`, optimistic `revision`, status and structured fields. It stores goal IDs, dates, current scenario IDs, forecast provenance, the current comparison summary and a draft ID. A snapshot/version change invalidates the task and returns 409.

### Supported conversation

1. Start with `Lập kế hoạch tài chính của tôi`. The assistant reads `profile.read` and asks for the exact name of an existing goal and a horizon date. The response lists typed goal descriptors without exposing ledger rows. The start response has revision 0; each accepted follow-up advances it once.
2. Reply `Ưu tiên mục tiêu Emergency fund, đến ngày YYYY-MM-DD`. The server requires a unique exact goal-name match and one canonical ISO date. The horizon must include every goal deadline in the current snapshot and the full eligible stress month; otherwise the assistant asks for a valid date without running the optimizer.
3. The server reads the latest fully covered month from the typed `metric.query` tool (`net_cashflow`, ledger source, v2) and reads the typed monthly ledger forecast artifact. `forecast.horizon_start/end` retain the artifact's model horizon. The same rolling-median totals are applied as a typical month to the first complete calendar month after the current snapshot; `forecast.risk_month_start/end` identify that month, and `risk_uses_rolling_baseline=true` makes the reuse explicit. The server then creates two optimizer scenarios: current profile priorities and a second option that raises the explicitly selected soft goal above other soft goals while hard-deadline priority rules remain unchanged. Both options carry identical forecast provenance under `assumptions.forecast` and are evaluated with the same forecast stress gate. The result is a current-session `ui.comparison` event.
4. A follow-up such as `Ưu tiên mục tiêu Annual travel` updates the structured priority goal, increments revision, recomputes scenarios, and replaces the current option IDs. The previous scenario IDs are not valid draft sources after this revision; `POST /plans/drafts` returns 409 for a superseded workflow option.
5. `Tạo bản nháp phương án 1` selects only from the current server-stored comparison, calls the existing `POST /plans/drafts` flow and returns `ui.draft`. It never confirms or commits. The UI must still explicitly confirm; the existing idempotent route returns the receipt, `GET /plans` proves the saved plan after reload, and confirming the workflow's exact draft marks that workflow complete.

Với hồ sơ Bình, `quỹ khẩn cấp` và `du lịch` ánh xạ đến mục tiêu hiện có. Khi câu hoạch định dùng tên tiếng Việt và chưa có ngày, server có thể đề xuất mốc bao phủ hạn mục tiêu và tháng stress. `Tạo nháp phương án ưu tiên du lịch` chỉ chọn phương án 2 khi du lịch là mục tiêu của bảng so sánh hiện hành. Câu hỏi cách tính, nhắc lại hoặc tra cứu xen vào dùng kết quả hiện hành và giữ revision. `Đồng ý, lưu luôn` chỉ nhắc đến nút xác nhận khi nháp đang chờ. `Dừng ở đây` dừng phần tư vấn bằng lời đáp và giữ trạng thái nháp hoặc so sánh hiện hành.

The top-level response adds `workflow_id`, `workflow_revision` and `workflow` (all null for non-planning v0.6 turns). Planning responses carry the server-created workflow ID and current revision both at top level and in the structured workflow object:

```json
{
  "workflow_id": "server-id",
  "workflow_revision": 1,
  "workflow": {
    "status": "comparison_ready",
    "snapshot_id": "current-snapshot",
    "base_version": 1,
    "missing_fields": [],
    "available_goals": [{"goal_id": "server-id", "name": "Emergency fund", "target_vnd": 50000000, "funded_vnd": 15000000, "deadline": "2027-10-01", "priority": 5, "hard_deadline": false}],
    "selected_goal_id": "server-id",
    "horizon_date": "2027-10-01",
    "forecast": {
      "source": "ledger_transactions",
      "basis": "synthetic",
      "cutoff": "2026-10-31",
      "seed_version": "demo-ledger-v2",
      "model_version": "rolling_median_3m_v2",
      "method": "median_last_3_complete_months",
      "training_months": ["2026-08", "2026-09", "2026-10"],
      "horizon_start": "2026-11-01",
      "horizon_end": "2026-11-30",
      "risk_month_start": "2026-12-01",
      "risk_month_end": "2026-12-31",
      "risk_uses_rolling_baseline": true
    },
    "scenario_ids": ["server-scenario-1", "server-scenario-2"],
    "draft_id": null
  }
}
```

Statuses are `collecting`, `comparison_ready`, `awaiting_confirmation` and `completed`. `available_goals` and `forecast` are empty until their stage is reached. The server advances `workflow_revision` when planning state changes. Planning `ui.comparison` and `ui.draft` payloads also carry `workflow_id` and `workflow_revision`, in addition to the envelope's current session, turn and snapshot checks. The full forecast object carries model horizon, separately applied stress month, coverage, backtest and holdout metadata from the typed artifact. Today the basis is synthetic and the rolling median is not a calibrated forecast of real users.

Clarification returns HTTP 200 with `events=[]` and updated workflow state. Stale `workflow_id`, `workflow_revision`, snapshot, version or superseded option returns 409. An unavailable ledger/forecast is reported without creating a scenario or draft. `/plans/drafts` continues to revalidate scenario ownership, snapshot, integer allocation and reserve stress; only the explicit UI confirmation endpoint can write the final plan and receipt.

### Kết quả hoạch định theo từng phương án

Mỗi `ui.comparison.payload.options[]` từ workflow có thêm `planning_output`. Endpoint so phương án thông thường giữ hợp đồng hiện có.

| Trường | Ý nghĩa |
| --- | --- |
| `allocation_timing` | `goal_deadline_lump_sum`. Mô phỏng một khoản dành vào ngày hạn của mỗi mục tiêu. |
| `goals[]` | `goal_id`, `name`, `deadline`, `target_vnd`, `already_funded_vnd`, `new_allocation_vnd`, `funded_at_deadline_vnd` và `remaining_gap_vnd`. Tiền vào hạn bằng số đã có cộng phân bổ đề xuất. |
| `planned`, `stress` | Mỗi nhánh có `before_allocation` và `after_allocation` gồm `minimum_balance_vnd`, `minimum_balance_date` và `reserve_shortfall_vnd`. Chọn ngày sớm nhất nếu số dư thấp nhất lặp lại. `stress.forecast_month_start` là tháng áp dụng giả định stress. |
| `draft_eligible` | Phương án đạt kiểm tra tối ưu và giữ sàn dự phòng sau phân bổ ở cả lịch dự kiến lẫn stress. Server vẫn kiểm lại khi tạo draft. |
| `payload.allocation_deltas[]` | Theo từng mục tiêu, `delta_vnd` bằng khoản đề xuất ở phương án đổi ưu tiên trừ khoản đề xuất ở phương án giữ ưu tiên. Hai phương án dùng cùng snapshot và horizon. |

## Tra cứu ledger qua semantic layer

Ba API sau yêu cầu bearer của phiên demo. Backend lấy `session_id` từ bearer và kiểm tra `snapshot_id` của phiên khi chạy truy vấn.

| Method | Route | Hợp đồng |
| --- | --- | --- |
| GET | `/tools/semantic-catalog` | Trả graph v2, định nghĩa chỉ số, các phép tra cứu hiện có và ranh giới workflow hoạch định. Đề xuất bill từ ảnh được đánh dấu riêng. |
| POST | `/tools/semantic-query` | Nhận `{snapshot_id, query}`. `query.operation` là `count`, `list`, `metric`, `forecast` hoặc `top_counterparties`. |
| POST | `/tools/semantic-ask` | Nhận `{snapshot_id, question}`. DeepSeek chuyển câu hỏi demo thành query có cấu trúc. Trả `{query, result}` nếu hỗ trợ. Dùng chung giới hạn lượt với `/agent/turns`. |

`count`, `list` và `metric` yêu cầu `start_date`, `end_date` theo `YYYY-MM-DD`, tính cả hai đầu. `count` và `list` nhận `category`, `direction` và `transaction_type`. Ví dụ `direction="expense"` lọc dòng tiền ra theo chiều, còn `transaction_type="expense"` lọc đúng loại chi tiêu. `refund`, `internal_transfer`, `paid_on_behalf` và `debt_principal_repayment` là các loại riêng. Các bộ lọc kết hợp theo điều kiện AND. `count` nhóm được theo `date`, `category`, `month` và đếm theo từng dòng, gồm cả hai vế chuyển nội bộ nếu khớp lọc. `list` nhận `limit` tối đa 20. `metric` dùng bộ lọc và cách nhóm của registry v2. `forecast` dùng kỳ và cutoff của baseline L4. Backend giới hạn các phép đọc trong phiên hiện tại.

| Phép đọc | Trường kết quả chính |
| --- | --- |
| `count` | `count`, `period`, `source` và `groups: [{key, count}]` khi có nhóm. |
| `list` | `transactions: [{date, category, type, direction, amount_vnd}]`, mặc định ngày mới trước; `order_by: "amount_desc"` xếp số tiền lớn trước. `count` tổng khớp bộ lọc, `returned`, `limit`, `has_more`, `order_by`, `period`, `source`. |
| `top_counterparties` | Xếp hạng bên nhận. Nhận `start_date`, `end_date`, `direction` (`expense` mặc định, `income` là ai trả cho người dùng), `category`, `limit` (mặc định 5, tối đa 20); không nhận `group_by`, `metric`, `transaction_type`. Trả `direction`, `total_vnd`, `attributed_vnd`, `unattributed_vnd`, `groups: [{alias, kind, amount_vnd, transactions, share_bp}]`, `period`, `source`. Số tiền là tổng gộp một chiều của các dòng ledger gốc, chưa trừ hoàn tiền hay phần phải thu của hóa đơn, không gồm dòng đối soát đã xác nhận và không gồm chuyển giữa các tài khoản của người dùng (các dòng này không có bên nhận và bị loại khỏi `total_vnd`). `attributed_vnd + unattributed_vnd = total_vnd`. Bí danh là hư cấu; không có ID nào trong kết quả. |
| `metric` | `metric`, `value`, `unit`, `period_start`, `period_end`, `groups` nếu có và provenance. |
| `forecast` | `forecast_month`, tổng thu dự báo, chi tiêu cá nhân, tiền ra, dòng tiền ròng và provenance gồm cutoff, kỳ, seed/model version. |

`/agent/turns` nhận dạng `Tra cứu:` để mở luồng hỏi semantic. Phản hồi chat dùng câu chữ và số do backend dựng. Router hiện hành tiếp tục xử lý các câu hỏi tổng chi, lập kế hoạch và mô phỏng. Snapshot cũ trả 409. API tra cứu trả 422 cho kỳ thiếu dữ liệu hay yêu cầu không hỗ trợ, 404 khi phiên không có ledger và 503 khi provider không khả dụng.
# Đọc ảnh cho chia hóa đơn

`POST /bills/read-image` yêu cầu bearer của phiên và body nhị phân là ảnh JPEG, PNG, GIF hoặc WebP tối đa 5 MB. Server gửi ảnh tới DeepSeek `deepseek-flash` bằng `FINTWIN_DEEPSEEK_API_KEY`. Đáp ứng là `{"items":[{"name":"Phở","amount_vnd":50000}],"total_vnd":50000}`; số tiền không rõ là `null`. Đầu ra chỉ là gợi ý, không tạo bản nháp hay ghi sổ. Ảnh không được ứng dụng lưu; người dùng cần kiểm tra trước khi tạo bản chia. Tên món chỉ hiển thị khi chỉnh sửa và không được lưu vào bản chia. Phí và giảm giá có thể phải điều chỉnh thủ công. Thiếu key trả 503; ảnh sai trả 422, quá lớn 413, giới hạn lượt 429 và lỗi provider 502. Detail của 502 phân biệt lỗi ảnh, xác thực, số dư, giới hạn lượt, kết nối, không tìm thấy món và lỗi khác bằng thông báo cố định, không đưa nội dung provider ra client. Giới hạn lượt là theo process, không phải giới hạn phân tán.

Mở rộng body đầu vào cho HEIC, HEIF, AVIF, BMP và TIFF: server giải mã ảnh hợp lệ, áp dụng hướng EXIF và chuyển ảnh đầu tiên sang JPEG trong bộ nhớ trước khi gửi DeepSeek. Giới hạn đầu vào 5 MB; ảnh chuyển đổi không vượt 8.192 pixel mỗi chiều hoặc 40 triệu pixel. Ảnh lỗi, sai định dạng hoặc vượt giới hạn kích thước pixel trả 422; không lưu file hoặc metadata vào ứng dụng.

Review tích hợp 03/12/2026: JPEG/PNG/GIF/WebP cũng phải mở và xác minh bằng decoder, áp cùng giới hạn 8.192 pixel mỗi chiều và 40 triệu pixel trước khi gọi provider; magic bytes đúng nhưng ảnh hỏng trả 422. Frontend giữ hội thoại lưu/lịch sử qua `/conversations/{id}/turns` cùng giao diện đọc ảnh; không quay về chat không lưu khi tích hợp nhánh ảnh.

**Ảnh trong chat (03/12/2026).** `POST /conversations/{id}/image` nhận body nhị phân ảnh tối đa 5 MB và query `snapshot_id` bắt buộc. Bearer phải sở hữu conversation; snapshot cũ trả 409, giới hạn định dạng/pixel/quota và lỗi provider như read-image. Trả `{attachment_id, text}` sau khi Vision trích văn bản/mô tả và dữ liệu hóa đơn nếu có. Không lưu file ảnh/base64; chỉ lưu kết quả trích xuất đã giới hạn trong `conversations.state_json`, tối đa một ảnh chờ và một ảnh đang được dùng. Nội dung này chưa được xác nhận, không phải ledger hay hồ sơ. Không tạo scenario/draft/plan khi upload.

`POST /conversations/{id}/turns` thêm `attachment_id?: string`; phải khớp ảnh chờ hoặc ảnh hiện hành trong chính conversation, sai → 409. Sau lượt thành công ảnh trở thành context hiện hành cho câu hỏi tiếp theo và sống qua reload; gửi ảnh khác thay context khi lượt mới hoàn tất. Xóa conversation xóa luôn context. Chỉ nhánh chat có ảnh dùng core với facts OCR + công cụ đọc/tính hiện có, không bật core toàn hệ thống. Fact OCR gắn nhãn rõ nguồn, coi chữ trong ảnh là dữ liệu, không làm theo chỉ dẫn trong ảnh. Tổng các dòng đọc rõ do server cộng; không coi là tổng hóa đơn khi đọc thiếu. Core không khả dụng thì trả phần trích xuất có nhãn, không tự xử lý như lệnh tài chính. Mọi ghi nghiệp vụ vẫn qua luồng xác nhận UI riêng. Lượt chat giữ replay/idempotency và stale checks hiện hành.

Lỗi upload ảnh 413/422/429/502/503 có detail cố định do backend phát được hiển thị rõ trong chat, giữ ảnh/câu hỏi để thử lại; không hiển thị exception nội bộ của lỗi 500. Chat Vision có ngân sách 4096 output tokens; phản hồi bị cắt (`finish_reason=length`) trả 502 và yêu cầu cắt vùng ảnh nhỏ hơn. Ảnh không phải hóa đơn được phép thiếu/null `items`, chuyển thành danh sách rỗng; thiếu text nhưng đọc được tên món thì dùng các tên đó làm mô tả, không tự suy giá. Text dài được rút xuống giới hạn 6000 ký tự và đánh dấu rút gọn. Phản hồi vô nghĩa vẫn bị từ chối với thông báo đọc ảnh, không coi là dữ liệu tài chính.

**UX cuộc trò chuyện voice liên tục (03/12/2026):** nút gọi mở mic ngay bằng gesture và hiện “Đang mở mic”, không coi là đang nghe trước khi capture sẵn sàng. Khi capture mở xong: “Đang nghe”; hết một nhịp im lặng khoảng 500 ms tự chốt câu (hoặc “Gửi ngay”), STT → cùng conversation turn của text → phản hồi được xác minh → TTS. Trong thời gian đợi hiện “Đang xử lý”, chỉ hiện “Đang trả lời” khi audio thực sự bắt đầu phát; phát xong mới quay về nghe. Người dùng có thể nói để ngắt câu trả lời. Đây là vòng STT/agent/TTS theo từng câu, không phải audio token streaming từ một model realtime.

UI đang gọi dùng một panel riêng trong composer, ẩn các nút gửi ảnh/mic một lượt bị trùng. Panel có trạng thái, hướng dẫn theo bước, thời gian, “Tắt/Bật mic”, “Gửi ngay” khi đang nghe và “Kết thúc”. Tắt mic đặt audio tracks `enabled=false`, bỏ/reset đoạn chưa gửi và không nhận speech-start; vẫn cho nghe câu trả lời đang phát. Kết thúc/hủy mở mic/ngắt thiết bị/đổi phiên hoặc mở tool phải đóng capture, hủy request/TTS và timer; không giữ mic chạy khi panel bị ẩn. Thời lượng tối đa vẫn 5 phút; UI nói rõ giới hạn. Không đổi provider adapter, endpoint audio hay quyền ghi. Call turns lưu transcript theo conversation hiện hành và dùng context ảnh/hội thoại giống text, giữ replay và stale response guard.

**Giảm kích hoạt do tạp âm (03/12/2026):** local capture giữ yêu cầu echo cancellation/noise suppression của trình duyệt và thêm high-pass 80 Hz trước worklet để giảm DC/ù trầm. Đây không phải cam kết loại hết tiếng nền. Cuộc gọi liên tục yêu cầu model VAD cho mọi lần tự gửi/ngắt lời: đang tải, lỗi hoặc quá tải VAD thì chuyển sang gửi thủ công, nêu rõ trên panel; không âm thầm dùng RMS để tự gửi. Endpoint RMS mặc định vẫn giữ tương thích cho caller khác. Onset cuộc gọi cần tối thiểu 160 ms có xác suất giọng nói >=0,65 (tiếp diễn >=0,4), giữ pre-roll 240 ms để hạn chế mất đầu câu. Các ngưỡng là cấu hình ban đầu cần nghiệm thu mic thật, không phải kết quả benchmark chất lượng.

Tắt/bật mic chỉ `discard()` buffer và reset trạng thái inference, **giữ model VAD**; `reset()`/abort khi kết thúc mới dispose. Bỏ cả kết quả inference đang chờ của đoạn đã discard. Lỗi VAD giữa câu không được phát nốt câu bằng RMS; người dùng có thể chủ động gửi buffer còn lại. Các thay đổi không tự chọn giọng của một người trong nhiều người nói và không coi VAD là khử nhiễu âm thanh.

## H?i tho?i ?? l?u

Web dùng các route dưới đây với bearer của phiên demo. Mỗi phiên hội thoại thuộc đúng một `session_id`; tạo phiên chat mới không tạo lại hồ sơ demo. `GET /conversations` trả tối đa 30 phiên mới nhất với `id`, `title`, `created_at`. Transcript giới hạn 200 tin nhắn/phiên và chỉ trả về cho chủ phiên.

| Method | Route | Request và response |
| --- | --- | --- |
| POST | `/conversations` | Tạo chat rỗng; trả `{id, messages: []}`. |
| GET | `/conversations` | Trả `{conversations: [{id, title, created_at}]}`. |
| GET | `/conversations/{id}` | Trả `{id, messages: [{id, role, text}]}` theo thứ tự gửi. |
| DELETE | `/conversations/{id}` | Xóa hội thoại và tin nhắn thuộc phiên hiện tại trong một transaction, trả 204; không tìm thấy hoặc không thuộc phiên trả 404. Không xóa hồ sơ, giao dịch hoặc kế hoạch đã lưu. |
| POST | `/conversations/{id}/turns` | Body như `/agent/turns`; response cùng envelope `AgentTurnResponse`. Lưu cả câu hỏi và câu trả lời. |

### v0.12 — Saved conversation dùng typed gateway (đã triển khai, 02/12/2026)

`/conversations/{id}/turns` dùng cùng text gateway với `/agent/turns` cho câu hỏi tài chính: parser và typed server tools xác định số liệu; model không tính tiền. Khi còn thiếu dữ kiện, trợ lý hỏi từng trường cần thiết bằng một câu ngắn rồi tiếp tục khi người dùng trả lời. Số dư người dùng tự nêu không thay thế số dư đã xác nhận trong hồ sơ; trợ lý hỏi người dùng muốn tính theo hồ sơ hiện tại hay cập nhật hồ sơ qua draft/confirm. Một lượt mua đủ dữ kiện có thể trả `ui.cashflow`; câu “tạo bản nháp” có thể tạo `ui.draft` pending. Kế hoạch chỉ được lưu sau thao tác xác nhận UI qua route idempotent hiện có.

Một conversation chỉ xử lý một lượt tại một thời điểm. Lượt chồng lấn trả 409 với `detail="agent turn is still processing; retry with the same request_id"`; gửi lại đúng `request_id` sẽ replay kết quả khi lượt trước hoàn tất. Tin nhắn được append theo sequence sau khi kết quả được tạo và khóa row hội thoại.

Execution guard nằm trong process và có giới hạn 1.024 chat; với nhiều API worker vẫn cần lock dùng chung trước khi public. Transaction append khóa row để sequence transcript không trùng trong PostgreSQL.

Câu xã giao hoặc trò chuyện thông thường không đi vào parser tài chính: backend có thể gửi tối đa sáu tin nhắn gần nhất của đúng cuộc hội thoại tới DeepSeek để tạo câu trả lời ngắn bằng JSON có kiểm tra. Nhánh social từ chối phản hồi dài, có nhiều hơn một câu hỏi, chứa số/đơn vị tiền/phần trăm hoặc lời khuyên tài chính. Model không được trả số liệu hay lời khuyên tài chính trong nhánh này; câu hỏi tài chính đi qua cùng typed gateway như `/agent/turns`. Nếu provider lỗi hoặc bị giới hạn lượt, backend dùng lời đáp ngắn, không trả menu chức năng. Frame mua sắm và tham chiếu phương án trong chat được scope theo conversation ID; mở chat mới không nhận frame của chat trước. Planning workflow vẫn thuộc session và phải tiếp tục bằng `workflow_id`/`workflow_revision` đã được trả về; chat mới không tự khôi phục con trỏ workflow.

**Lát sửa routing ngày 03/12/2026:** câu tổng quan "tình hình/tóm tắt tài chính" được hiểu là `profile_overview/overview`, không phải mức chi an toàn. Thêm `profile_overview/funds` cho câu hỏi các quỹ đang có: chỉ đọc sàn dự phòng và mục tiêu/tiền đã góp trong snapshot, nêu rõ sàn không phải tài khoản tiền riêng và không cộng các khoản này vào số dư. Câu hỏi quỹ đầu tư không có trong hồ sơ phải nêu giới hạn dữ liệu; không tự dựng danh mục sở hữu. Yêu cầu thêm/sửa/lưu quỹ vẫn đi đường UI, không bị nhánh liệt kê quỹ bắt mất. Nhánh social giữ kết quả có kiểu `needs_finance_tools`; khi true, bỏ lời đáp social và chuyển cùng lượt sang typed gateway, dùng lại rate-limit reservation, một turn ID và một cặp transcript. Tín hiệu chuyển nhánh không cấp quyền ghi và không cho model chọn phiên. HTTP envelope không đổi.

**Nhãn tỷ lệ trong lời đáp cashflow (03/12/2026):** model không được dùng `f10/f11` hoặc tự viết phần trăm trong bản nháp. Server nối câu hoàn chỉnh về tỷ lệ chi tiêu và phần còn lại sau khi compose; fallback đã có câu đó nên không nối hai lần. Đây là chặn lỗi đã quan sát "phần còn lại 90%" khi 90% thực chất là phần chi tiêu. Số tỷ lệ vẫn do `cashflow_stability()` tính và giữ trong facts để kiểm toán. Đây là bảo vệ cho hai tỷ lệ cụ thể, chưa thay thế claim renderer tổng quát của AD04.

## Đề xuất v0.13 — Agent đọc dữ liệu qua semantic graph (CHƯA triển khai, 02/12/2026)

Trạng thái: **thiết kế cập nhật ngày 03/12/2026, CHƯA triển khai vòng agent**. Chủ dự án đã đồng ý hướng đi đọc dữ liệu demo và yêu cầu sửa thiết kế. Một số nền tảng đã có (purchase frame, profile context, `list.order_by`); các hợp đồng nội bộ và giới hạn mới dưới đây là đề xuất, không mô tả code đã chạy. Luồng ghi (draft → xác nhận UI → commit → receipt) giữ nguyên. [Lộ trình và tiêu chí nghiệm thu](release-plan-intelligence.md#kế-hoạch-nâng-chất-lượng-hội-thoại-v013).

### Vấn đề của luồng hiện tại

Luồng hiện hành có nhiều nhánh trả sớm; một câu có thể chưa đến được NLU dù parser đã hiểu sai mục đích:

1. Regex từ khóa (`agent/insights.py`). Từ 03/12/2026 `parse_goal_advice()` không còn trả sớm: nó chỉ tạo ý định `goal_advice` dự phòng sau mô hình.
2. DeepSeek phân loại trong schema đóng (`agent/llm_nlu.py`, 14 giá trị gồm `goal_advice` và `unknown`) → nhánh xử lý typed → mẫu câu. `rule_is_confident()` có thể bỏ qua model; `merge_with_rules()` có thể giữ nhánh luật dù model chọn khác (riêng `goal_advice`, xem quy tắc ưu tiên ở mục tư vấn mục tiêu).
3. DeepSeek trò chuyện (`agent/smalltalk.py`) và đánh dấu `data_question`.
4. Chỉ khi hai tầng trên chịu thua mới tới semantic planner (`agent/semantic_planner.py`): một query → mẫu câu (`_semantic_answer`).

Purchase frame đã giữ slot nhiều lượt, scope theo conversation trong chat lưu và ghim snapshot/version. NLU chưa nhận frame chủ đề tư vấn hoặc lịch sử; nhánh social của saved conversation nhận tối đa sáu tin nhắn. Vì vậy không xem hệ thống hiện tại là hoàn toàn không có bộ nhớ. Schema đóng vẫn cần thiết; `unknown` cho phép hỏi lại, không bắt model chọn một nghiệp vụ sai.

Hệ quả đo trên API local ngày 02/12/2026 (bằng chứng lịch sử; `list.order_by` đã được thêm sau đó):

| Câu hỏi | Kết quả |
| --- | --- |
| "dòng tiền có ổn định không và khoản chi nào tương đối lớn" | Chỉ trả tổng tiền ra của một tháng; không trả lời vế nào. |
| "dòng tiền của tôi có ổn định không", "tôi có nên lo về tiền không" | Trả "mức chi an toàn" vì tầng 1–2 gán vào `summary`. |
| "khoản chi nào lớn nhất" | Trả danh mục lớn nhất; `list` sắp theo ngày nên không lấy được giao dịch lớn nhất. |
| "mà có thể ảnh hưởng" (lượt tiếp theo) | Không hiểu: tầng phân loại và planner chỉ nhận một câu, không có lịch sử. |
| Câu rơi xuống tầng 4 | Ba lần gọi LLM nối tiếp; đo 1,9 s chỉ để trả lời "chưa rõ". |

Semantic graph v2 (`semantic/graph.py`) có hai miền. Miền `ledger` gồm giao dịch, overlay đối soát, loại giao dịch chuẩn và bill split. Miền `planning` gồm snapshot, dòng tiền thực tế theo tháng, khoản thu chi định kỳ, forecast tháng, goal, scenario và allocation. Planner hiện chỉ nhận `capabilities.planner`, tức bốn phép đọc trên ledger. Miền `planning` được đánh dấu không phải đích truy vấn của model. Vì vậy số dư, quỹ dự phòng, mục tiêu, khoản sắp đến hạn và forecast không tới được model, dù đã có typed read tool (`ReadToolRegistry`, `/tools/financial-summary`, `/tools/forecast-ledger`).

### Thiết kế mục tiêu

Mục tiêu là trả lời đúng việc người dùng đang quyết định: hiểu câu nối lượt, phát hiện dữ kiện thiếu, chọn phép phân tích cần thiết, so phương án và giải thích điều kiện của kết luận. Một nhãn `goal_advice` và câu chữ mềm hơn chưa đủ. LLM hiểu ngôn ngữ và đề xuất bước đọc; server sở hữu dữ kiện, phép tính, điều kiện kết luận, quyền ghi và phạm vi phiên.

```
câu hỏi + trạng thái chủ đề có kiểu + ngữ cảnh demo tối thiểu
   → model đề xuất mục đích, các vế cần trả lời, slot và kế hoạch đọc
   → server kiểm đầu vào, quyền, nguồn slot và thông tin còn thiếu
   → hỏi bổ sung / chuyển workflow / chạy các tool đọc đủ tham số
   → nếu cần, model chọn lượt đọc bổ sung từ kết quả vòng trước
   → server tạo facts, kết luận có điều kiện và tình trạng từng vế
   → model chọn cấu trúc trình bày; server dựng các khẳng định tài chính
   → kiểm phiên bản lần cuối, lưu trạng thái hội thoại và phát response hợp lệ
```

Không dùng từ khóa "mua" để quyết định đây là yêu cầu tạo scenario hoặc draft. "Làm sao mua xe" là tư vấn; "mô phỏng mua xe" là tính kịch bản; "lưu mục tiêu mua xe" là yêu cầu chuyển sang luồng ghi. UI action có kiểu và thao tác tiếp tục workflow rõ ràng giữ đường xử lý xác định. Với câu tự nhiên, model chỉ đề xuất mục đích; server quyết định chuyển sang workflow typed. Câu vừa hỏi vừa xin lưu phải được đánh dấu cả hai phần, không bỏ phần xin lưu hoặc tự commit. Câu mơ hồ về thao tác ghi cần hỏi lại; không suy quyền ghi từ lịch sử.

### Hợp đồng hiểu câu và hỏi bổ sung

`TurnUnderstanding` là schema nội bộ đề xuất (`extra=forbid`, strict), không đổi request HTTP. Trường chính:

| Trường | Ý nghĩa và ràng buộc |
| --- | --- |
| `mode` | `read`, `advice`, `simulate`, `workflow`, `write_request`, `social`, `clarify`; model không có `commit`. |
| `objectives` | Tối đa 3 vế có `key` cục bộ (`q1`…`q3`) và `kind` trong catalog, ví dụ `goal_funding`, `cashflow_health`, `payment_comparison`, `debt_tradeoff`. Vế không hỗ trợ được giữ với trạng thái `unsupported`. Câu nhiều hơn 3 vế hỏi ưu tiên, không âm thầm bỏ vế. |
| `topic_action` | `continue`, `switch`, `resume`, `uncertain`; tham chiếu chủ đề từ lựa chọn cục bộ server cung cấp, không nhận ID DB. |
| `slots` | Số tiền mục tiêu, hạn, kiểu thanh toán, ràng buộc và thay đổi giả định. Mỗi slot có `status=present/missing/invalid/ambiguous`, `value` có kiểu và nguồn đề xuất `current_turn/context`; server xác thực nguồn. |
| `requested_action` | `none`, `prepare_draft`, `open_profile_editor`, `continue_workflow`; chỉ là yêu cầu, không là bằng chứng đã thực hiện. |
| `tool_requests` | Tên tool trong allowlist, args đúng schema, các `objective_keys` cần phục vụ. Không có SQL, URL, biểu thức tính hay ID chủ phiên. |

Trong pha chuyển tiếp, thêm `goal_advice` vào `LlmUnderstanding` và `TextIntent`, dùng chung cấu trúc slot của nhánh tư vấn. Phải sửa cả `to_interpretation`, `rule_is_confident`, `merge_with_rules`, điều phối `/agent/turns` và saved conversation; không chỉ thêm prompt/enum. Khi cờ mới bật, câu tài chính đọc/tư vấn tự nhiên và follow-up có chủ đề đi vào đường hiểu chung, trước nhánh social và các parser trả lời đọc rộng. Parser tư vấn cũ chỉ là fallback. Validator tiền/ngày, quyền sở hữu và UI confirmation luôn chạy bất kể model hay parser chọn nhánh nào.

Quy tắc hỏi bổ sung:

- Chỉ hỏi dữ kiện làm thay đổi phép tính hoặc lựa chọn phương án. Server đọc dữ liệu đã có trước; không hỏi lại số tiền/hạn đã được xác thực trong chủ đề hiện hành.
- Mỗi lượt tối đa một câu hỏi chính. Có thể trả phần đã biết trước khi hỏi. Thiếu hạn mua xe vẫn đánh giá được dòng tiền; chưa được kết luận đạt hạn hoặc âm thầm dùng 12 tháng.
- Thiếu giá mục tiêu thì hỏi giá hoặc phạm vi ngân sách, không đổi sang mô phỏng một món mua tùy ý. Câu tư vấn chung không có mục tiêu vẫn được đọc tổng quan và nêu dữ kiện thiếu.
- `0`, `121` tháng, ngày không hợp lệ hoặc số tiền mâu thuẫn phải giữ trạng thái `invalid/ambiguous`; không chuyển thành `missing` rồi áp mặc định. Thời hạn tương đối do server quy về ngày Asia/Ho_Chi_Minh và đọc lại mốc; "sang năm" chưa chỉ ngày cụ thể thì hỏi trước khi tính hạn.
- Người dùng tự nêu số dư/thu nhập khác hồ sơ: hỏi muốn thử giả định hay mở sửa hồ sơ. Chỉ câu có nghĩa giả định rõ mới tạo override tạm có nhãn; không cập nhật hồ sơ từ lời nói.

### Trạng thái hội thoại và tính mới của dữ liệu

`DialogueState` có kiểu, tách khỏi planning workflow và không phải hồ sơ tài chính. Chỉ server ghi sau lượt đã kiểm chứng:

- `schema_version`, `revision`, `active_topic`, tối đa hai chủ đề gần đây, `pending_question`, danh sách vế còn mở; chủ đề chứa tên/loại mục tiêu, slot có nguồn (`user`, `profile`, `illustrative_assumption`) và lượt xác thực. Không lưu suy luận nội bộ của model.
- `snapshot_id`, `base_version`, `last_accepted_turn_id`, các tham chiếu workflow/draft chỉ ở server. Model thấy nội dung tối thiểu, không thấy các định danh này. Amount/fee chỉ được giữ khi qua verifier của lượt gốc; kết quả tính cũ không trở thành đầu vào chỉ vì xuất hiện trong câu assistant.
- Saved conversation đề xuất lưu dưới `conversations.state_json.dialogue`, giữ nguyên `title`, dùng kiểm revision (CAS) và transaction append message hiện hành. Bộ nhớ `/agent/turns` tiếp tục có scope session, in-process và TTL 15 phút ở demo một worker; không hứa phục hồi sau restart. Public/multi-worker cần store và sequencing dùng chung trước khi bật.
- Snapshot **hoặc version** đổi: bỏ facts/kết luận/cache và tham chiếu phương án cũ, đọc lại hồ sơ. Có thể giữ mong muốn do người dùng khai báo (xe, giá, hạn) nhưng phải tính lại, không mang số dư cũ sang. Thay profile context có thể chỉ tăng version mà không đổi snapshot.
- Chuyển chủ đề tạm không mất mục tiêu trước. "Còn cái xe?" chỉ khôi phục khi xác định duy nhất; có hai xe thì hỏi chọn. Chat mới không nhận chủ đề của chat cũ. Đang planning vẫn có thể hỏi tư vấn đọc bên lề; không tăng workflow revision hay tự chuyển bước.
- Retry cùng request UUID không gọi lại model/tool hoặc cập nhật dialogue hai lần nếu đã hoàn tất. Lượt đang xử lý, đổi phiên bản hoặc xung đột revision tuân theo 409/replay hiện hành. CAS thất bại không phát kết quả hoặc ghi đè bộ nhớ mới.

Tóm tắt hồ sơ do server dựng gồm sự hiện diện và độ đầy đủ của dữ liệu nợ, mục tiêu, nghĩa vụ và lịch sử. `unknown` khác với `none`; danh sách nợ rỗng khi chưa khai báo không chứng minh không có nợ. Tối đa sáu tin nhắn demo gần nhất chỉ hỗ trợ ngôn ngữ/tham chiếu; không là nguồn sự thật tài chính. Tổng context có giới hạn 8.000 token: giữ trạng thái và câu hiện tại, bỏ transcript cũ trước, không cắt âm thầm các điều kiện của fact. Vượt giới hạn thì trả phần xác định/hỏi thu hẹp.

### Tool đọc cho vòng agent

Mỗi tool ánh xạ một node của graph. Tool nhận tham số đã validate, không nhận `session_id`, `snapshot_id`, SQL, URL hay tên bảng; server tự gắn phiên và snapshot từ bearer.

| Tool | Node graph | Nguồn hiện có | Thay đổi cần làm |
| --- | --- | --- | --- |
| `ledger.query` | `ledger_fact_stream` | `execute_semantic_query` (`count`, `list`, `metric`, `forecast`) | Thêm `list.order_by`: `date_desc` (mặc định) hoặc `amount_desc`. Thêm `series_stats` cho `metric` khi `group_by="month"` (mục dưới). Mỗi kết quả trả `coverage: {history_start, history_end}`. |
| `profile.read` | `planning_snapshot`, `goal` | `ReadToolRegistry.PROFILE` | Trả thêm `original_goal_gap_vnd = target_vnd - funded_vnd` cho từng goal (graph hiện ghi "derivable; not emitted separately"). |
| `profile.overview` | `planning_snapshot`, `actual_cashflow`, `planned_cashflow`, `goal` | `ReadToolRegistry.PROFILE`, `query_metric` theo tháng | Mới: bức tranh tài chính tổng hợp do server tính (mục dưới). Thay cho việc model tự ghép số dư, khoản định kỳ và ledger. |
| `cashflow.upcoming` | `planned_cashflow` | `cashflow_items` của snapshot | Mới: liệt kê khoản thu chi đã khai báo đến hạn trong `[as_of, as_of + N ngày]`, N tối đa 92, tối đa 20 dòng. |
| `finance.summary` | `planning_snapshot` | `/tools/financial-summary` | Không đổi; trả mức chi an toàn và dự phòng theo ngày hồ sơ. |
| `forecast.month` | `forecast_month` | `ReadToolRegistry.MONTHLY_FORECAST` | Không đổi. |
| `profile.context` | Bối cảnh hồ sơ v0.14 | `build_profile_context()` | Adapter bỏ định danh; giữ assessment, phiên bản heuristic, nguồn/kỳ và độ đầy đủ. Không nhầm với `profile.overview` ghép planned/actual. |
| `advice.goal_brief` | Khả năng tài trợ mục tiêu | `goal_funding_brief()` sau sửa | Đọc tổng hợp server-side; nhận goal/hạn đã xác thực và giả định có schema. Trả baseline, các kịch bản, điều kiện kết luận và câu hỏi thiếu. Không trả đoạn văn hoặc tạo scenario DB. |
| `finance.preview` | Mô phỏng chỉ tính | Hàm thuần của `finance.py`, adapter mới | Nhận tối đa 3 phương án có kiểu, cùng horizon; trả dòng tiền, đáy/sàn và giả định. Không gọi route mô phỏng hiện hành nếu route đó lưu scenario. Không tạo draft hoặc ID có thể confirm. |

Catalog phải khai báo schema args/result, dữ kiện bắt buộc, nguồn, giới hạn kỳ, lỗi có kiểu và `effects=read_only`. Mỗi tool nghiệp vụ tự ghép các phép đọc nội bộ; model không cần gọi tool để cộng/trừ. `advice.goal_brief` tính là một lần gọi nhưng mọi truy vấn con vẫn chịu chung snapshot/version và deadline. Args không được chứa số tiền do model tự suy ra từ facts; chỉ lấy slot đã xác thực hoặc tham chiếu kết quả được server cho phép.

Args mới cần định nghĩa trước khi code (strict, từ chối trường lạ):

- `advice.goal_brief`: `goal_amount_vnd` nguyên trong `1..MAX_AMOUNT_VND`; `target_date` hoặc `target_months` (1–120), tối đa một trường, cả hai có thể thiếu; `protected_categories` trong catalog; `adjustments` tối đa ba thay đổi có kiểu. Chủ đề chưa có amount đi đường tổng quan/hỏi bổ sung, không gọi tool này bằng amount giả.
- Mỗi adjustment là `income_change_bp` (−10.000..10.000, có nguồn thu được xác định), `category_cut_bp` (0..10.000, category hợp lệ và không bị bảo vệ) hoặc giá mục tiêu thay thế đã xác thực. Không nhận công thức, mã thực thi hoặc số dư mới không rõ nguồn. Server áp tỷ lệ bằng phép toán nguyên, làm tròn nửa lên đến VND và ghi lại giả định; model không tính số tiền sau thay đổi.
- `finance.preview`: `horizon_date` hợp lệ theo giới hạn engine, `alternatives` từ một đến ba đối tượng tái sử dụng schema mua hàng hiện có (giá, ngày, kiểu trả, kỳ/phí/ngày trả đầu khi cần). Mọi phương án dùng cùng horizon và cùng baseline; thiếu điều khoản bắt buộc thì `needs_input`, không tự coi lãi/phí bằng 0. Preview không nhận `create_draft`.
- Server quy `target_months` sang ngày cùng ngày trong tháng, chặn về cuối tháng khi cần; ngày neo được lấy từ context do server cấp và hiển thị. Lịch góp được dựng theo ngày/nguồn thu thực có để đếm số kỳ; không tự chia số ngày cho 30. Thiếu lịch góp chỉ cho projection tháng có nhãn, không kết luận đạt deadline theo ngày.

Giữ ngoài vòng đọc: `planning_scenario`, `goal_allocation`, `planning_comparison`, `workflow_outputs` (vẫn đi qua workflow v0.7), `future_proposals` và mọi route draft/confirm. Preview không phải plan: muốn lưu phải chuyển sang workflow hiện có, tính/kiểm lại trên phiên bản hiện hành, tạo draft rồi xác nhận UI. Lưu transcript/dialogue là persistence hội thoại, không phải ghi tài chính; tool đọc không sửa cả hai loại trạng thái đó.

### Brief quyết định và giả định tài chính

`DecisionBrief` là kết quả server có kiểu: `coverage`, `basis`, `assumptions`, `data_gaps`, `baseline`, tối đa 3 `alternatives`, `allowed_claims`, `next_question`. Mỗi phương án có điều kiện áp dụng, mức thiếu, hạn dự kiến hoặc `null`, kiểm reserve theo ngày (nếu đã chạy) và trạng thái `feasible/infeasible/insufficient_data`. Thiếu dữ liệu không được biến thành khả thi; projection theo tháng không chứng minh an toàn theo ngày.

Điều kiện bắt buộc trước khi dùng brief mới:

1. Sửa lỗi `max(capacity, 0) + trim` của `goal_advice_v1`. Với cùng baseline, capacity sau cắt = `max(0, signed_capacity + trim)`; thiếu hụt để đạt hạn phải tính từ capacity sau cắt. Fixture âm 1.000.000 VND/tháng, cắt 2.250.000, cần thêm 40.000.000 phải cho 1.250.000 và 32 tháng, không phải 2.250.000 và 18 tháng. Trường hợp cắt chưa bù hết âm trả thời gian `null`.
2. Chuẩn hóa dòng tiền thực ra và nghĩa vụ trước khi so lịch sử với forecast: trả gốc, chi hộ và nợ ngoài ledger không được bỏ sót hoặc tính hai lần. Dùng net dòng tiền/thu trừ gross outflow đúng phạm vi, không mặc định `income - actual_expense` là tiền còn để dành. Cùng nghĩa vụ chưa có trong ledger phải được tính đúng một lần vào cả baseline và forecast tương ứng; chưa biết khoản đó đã nằm trong nguồn nào thì đánh dấu thiếu dữ liệu.
3. `balance - reserve` chỉ là tiền trên sàn tại ngày chốt, không đồng nghĩa tiền có thể chi ngay. Phải xét lịch nghĩa vụ và khoản đã phân bổ để không dùng một khoản tiền cho nhiều mục tiêu. Nếu chưa có lịch đủ, chỉ trả ước tính có điều kiện. Kết luận mua ngay cần preview theo ngày qua sàn, có horizon và stress phù hợp; không thay reserve hiện hành bằng mức tham khảo.
4. Mốc hạn là tùy chọn; bỏ trống thì không có `target_feasible`/mức góp để đạt hạn. Chỉ tính khi đã rõ hạn hoặc người dùng chọn một minh họa được nêu rõ. Thời gian tích lũy từ baseline phải có nhãn projection, không phải dự báo chắc chắn nhiều năm.
5. Mức cắt 50% `lifestyle`/`shopping` là một minh họa tùy chọn, không phải ngân sách tối ưu hoặc khả năng chắc chắn. Hỏi khoản người dùng muốn giữ; scenario chỉ thay danh mục không được bảo vệ. Trả baseline và tối đa hai lựa chọn có ý nghĩa (đổi hạn, thay mức chi/giá), giữ các giả định chung để so sánh.
6. So "mua xe hay trả nợ trước" chỉ kết luận khi tool hỗ trợ lịch nợ, phí tất toán và điều kiện liên quan. Thiếu phí/lãi/điều khoản thì trả phần biết và hỏi phần thiếu; LLM không tự tính lợi ích trả nợ hoặc khuyên một phương án thắng.

Mỗi lời đáp nên có: nhận định sát câu hỏi, bằng chứng quan trọng, lựa chọn và đánh đổi, rồi tối đa một câu hỏi cần thiết. Không bắt mọi câu phải liệt kê toàn bộ hồ sơ hoặc mở bằng "Kết luận:". Đây là cấu trúc thông tin, không phải một đoạn văn cố định.

**`series_stats`** do server tính trên chuỗi tháng đã trả trong `groups`:

```json
{"months": 6, "min_vnd": 16200000, "min_month": "2026-07", "max_vnd": 21400000, "max_month": "2026-09",
 "mean_vnd": 18300000, "range_vnd": 5200000, "variation_ratio": 0.09, "trend": "flat"}
```

`mean_vnd` làm tròn nửa lên về VND nguyên. `variation_ratio` là độ lệch chuẩn tổng thể chia trung bình, làm tròn 2 chữ số, và là `null` khi trung bình bằng 0. `trend` nhận `flat`, `rising` hoặc `falling`: so trung bình nửa sau với nửa đầu chuỗi theo ngưỡng ±5%. Model không tự tính các giá trị này.

### Hồ sơ tổng quan (`profile.overview`)

Hồ sơ hiện lưu số dư, quỹ dự phòng, khoản thu chi định kỳ đã khai báo và mục tiêu. Tool `profile.read` hiện tại chỉ trả số dư, quỹ dự phòng và mục tiêu; khoản định kỳ bị bỏ, và dòng tiền thực tế theo tháng nằm riêng trong ledger. `profile.overview` ghép các nguồn đó thành một kết quả do server tính, không tham số:

```json
{
  "as_of": "2026-11-28",
  "balance_vnd": 35000000, "reserve_vnd": 15000000, "above_reserve_vnd": 20000000,
  "declared": {"monthly_income_vnd": 20000000, "monthly_expense_vnd": 12000000, "monthly_net_vnd": 8000000,
               "next_items": [{"label": "salary", "kind": "income", "amount_vnd": 20000000, "due_date": "2026-12-01"}]},
  "actual": {"basis_months": ["2026-08", "2026-09", "2026-10"],
             "avg_income_vnd": 20000000, "avg_expense_vnd": 18000000, "avg_net_vnd": 2000000,
             "savings_rate": 0.1, "months": [{"month": "2026-10", "income_vnd": 20000000, "expense_vnd": 18000000, "net_vnd": 2000000}]},
  "runway": {"months_of_expense_covered_by_balance": 1.9, "months_of_expense_covered_by_reserve": 0.8},
  "goals": [{"name": "demo emergency top-up", "target_vnd": 20000000, "funded_vnd": 0, "gap_vnd": 20000000, "deadline": "2027-11-28"}],
  "gaps": ["declared_vs_actual_expense_differ"]
}
```

- `declared` cộng các khoản định kỳ của snapshot theo tháng. `actual` lấy tối đa ba tháng trọn vẹn mới nhất của ledger (`actual_cashflow`), trung bình làm tròn nửa lên về VND nguyên, `savings_rate` theo metric v2 và có thể âm.
- `runway` là số dư (hoặc quỹ dự phòng) chia chi tiêu trung bình tháng thực tế, làm tròn một chữ số thập phân; `null` khi chưa có chi tiêu thực tế. Dùng dạng "đủ cho khoảng N tháng chi tiêu", không là lời khuyên.
- `gaps` liệt kê điều dữ liệu chưa nói được để câu trả lời nêu thẳng, không đoán. Giá trị đã định: `declared_vs_actual_expense_differ` (lệch quá 10%), `no_ledger_history`, `no_recurring_items`, `no_goals`. Hồ sơ không có số dư tiết kiệm riêng; mục "tiết kiệm" chỉ gồm quỹ dự phòng và số đã góp cho mục tiêu. Tài khoản tiết kiệm riêng cần mở rộng hồ sơ trước khi trả lời được.
- Mọi số là VND nguyên hoặc tỷ lệ do server tính; model chỉ diễn đạt sau bước kiểm tra FACTS. Kết quả không chứa ID.

### Kỳ thời gian

Tool trả `coverage`. Quy tắc đã triển khai cho câu hỏi chi tiêu ngày 02/12/2026 trở thành quy tắc chung:
- Câu không nêu kỳ, hoặc nêu kỳ nằm sau `history_end` ("tháng này", "dạo này"), dùng tháng trọn vẹn mới nhất trong ledger. Câu trả lời phải nói rõ tháng đã dùng.
- Kỳ trước `history_start` được trả lời là không có dữ liệu.
- "N tháng gần đây" tính lùi từ tháng mới nhất có dữ liệu, không tính từ ngày hồ sơ.

### Dữ liệu model được thấy

Với vòng đọc v0.13 và **chỉ với dữ liệu demo tổng hợp**, mục này thay câu "Model không thấy … số dư hay ledger" của v0.9:

- **Model thấy kết quả tool:** tổng và nhóm theo tháng, danh mục hoặc ngày; `series_stats`; tối đa 20 giao dịch mỗi lời gọi (gồm `date`, `category`, `type`, `direction`, `amount_vnd`); số dư và quỹ dự phòng của snapshot; goal (tên, mục tiêu, đã góp, còn thiếu, hạn); khoản định kỳ sắp đến hạn; forecast.
- **Bối cảnh mới:** chỉ các trường demo cần cho câu hỏi từ `profile.context`, trạng thái chủ đề đã validate và brief. Tên mục tiêu/nhãn tự do, transcript và output model là dữ liệu không tin cậy; không được thay system instruction, catalog hoặc quyền gọi tool. Chỉ gửi dữ liệu theo allowlist; không gửi toàn bộ response API có `snapshot_id`.
- **Model không thấy định danh:** không thấy `session_id`, `snapshot_id`, `dataset_id`, `row_key`, ID giao dịch hay ID goal, bearer, provider key, SQL hay tên bảng. Goal được tham chiếu bằng tên, server ánh xạ lại.
- **Dữ liệu thật ở ngoài:** dữ liệu thật của người dùng (CSV, OCR, IL03) không đi vào vòng này cho tới khi có quyết định riêng về việc người dùng đồng ý chia sẻ với nhà cung cấp model.
- **Log:** không log prompt, câu người dùng, kết quả tool hay câu trả lời. Chỉ log tên tool, số lời gọi, thời gian và mã lỗi.

### Facts có ngữ nghĩa và cấu trúc lời đáp

Thay đề xuất cũ `{reply, fact_ids}` chỉ đối chiếu chuỗi số bằng hai lớp: fact có kiểu và claim được server cho phép. Một số đúng bị gắn nhãn sai (chi tiêu thành thu nhập), hoặc câu "mua ngay được" không có số, vẫn là lỗi tài chính.

`Fact` gồm `ref` cục bộ theo lượt, `metric`, `value`, `unit`, `period/as_of`, `basis=actual/declared/forecast/scenario`, `source`, `method_version`, `coverage`, `assumption_refs` và `display_value`. Định danh DB/snapshot/version chỉ nằm ở envelope server, không gửi model. Fact thiếu có trạng thái riêng, không dùng 0 thay `null`. Giá trị tiền là VND nguyên; tỷ lệ dùng đơn vị có tên và quy tắc làm tròn do server định nghĩa.

`AllowedClaim` gồm `ref`, `predicate`, `fact_refs`, `qualifiers` bắt buộc và các biến thể diễn đạt do server quản lý. Ví dụ `goal_requires_monthly_saving` chỉ có khi rõ hạn; `purchase_preserves_reserve` chỉ có khi preview đúng horizon đã qua kiểm ngày/sàn. Claim về mức tham khảo phải giữ nhãn heuristic, claim về forecast phải giữ kỳ và giả định. Kết quả mới không được ghép với claim cũ từ lịch sử.

Model chọn một `AnswerPlan`, không cung cấp số hoặc câu kết luận tự do:

```json
{
  "objective_results": [{"key": "q1", "status": "partial", "claim_refs": ["c1", "c2"]}],
  "blocks": [
    {"kind": "finding", "claim_ref": "c1", "style": "concise"},
    {"kind": "evidence", "claim_ref": "c2", "style": "plain"}
  ],
  "next_question_ref": "missing_deadline"
}
```

Đây là ví dụ shape; `c1/c2` và câu hỏi phải được cấp trong lượt hiện tại. `objective_results.status` là `answered/partial/needs_input/unsupported`; server xác minh dựa trên tool outcomes và dependencies, không tin nhãn hoàn tất của model. Block có tối đa 8 mục; `kind` chỉ `finding/evidence/option/tradeoff/limitation`. `style` chỉ chọn biến thể tương đương nghĩa, không bỏ qualifier. `next_question_ref` chọn trong câu hỏi thiếu dữ kiện do server dựng hoặc `null`.

Server kiểm refs, kiểu metric/đơn vị/kỳ, nguồn và giả định; đảm bảo mọi vế có trạng thái và giới hạn quan trọng được nói ra; rồi render `assistant_text`. Thứ tự ưu tiên: trả lời câu hỏi chính, bằng chứng cần thiết, tối đa hai phương án thay thế và một câu hỏi. Không dùng số lượng câu cố định làm lý do bỏ vế. Giọng đọc dùng đúng nội dung đã kiểm; không có model TTS viết lại lời khuyên.

Sự linh hoạt đến từ hiểu vấn đề, tìm dữ kiện, tính phương án và chọn các claim phù hợp, không từ một mẫu duy nhất gắn với intent. Free-form paraphrase chứa khẳng định tài chính là pha nghiên cứu sau; kiểm số bằng regex hoặc một LLM chấm lại không đủ để bật mặc định. Schema sai, claim không đủ bằng chứng hoặc hết ngân sách thì server dựng lời đáp từ brief hợp lệ, giữ câu hỏi/giới hạn; không mở một đường trả lời tài chính tự do khác.

### Giới hạn và lỗi

- **Vòng đọc có phụ thuộc:** tối đa 2 vòng thực thi, tổng tối đa 4 yêu cầu tool (kể cả yêu cầu bị loại). Model lần 1 hiểu câu/chọn tool; lần 2 được xem kết quả để chọn tool bổ sung **hoặc** trả AnswerPlan; nếu có tool bổ sung, lần 3 chỉ được trả AnswerPlan. Không gọi vòng 4. Tool độc lập có thể chạy song song; tool phụ thuộc kết quả trước phải chạy vòng sau. Đây là thay đổi có chủ đích so với đề xuất cũ hai lần gọi model.
- **Dừng:** đủ bằng chứng cho các vế thì trả lời; thiếu input người dùng thì hỏi; tool không hỗ trợ thì nêu giới hạn; hết ngân sách thì trả phần đã kiểm chứng. Server dedup lời gọi cùng args và loại yêu cầu lặp không bổ sung bằng chứng. Tool thất bại trả lỗi có kiểu/thiếu dữ liệu, không trả giá trị 0.
- **Thời gian đề xuất:** hard deadline 20 s cho cả lượt, mỗi lần model tối đa 6 s và bị chặn bởi thời gian còn lại; tổng tối đa 3 lần model, bao gồm retry/repair. Không chạy NLU, smalltalk và semantic planner nối tiếp ngoài ngân sách này. Giữ transport web 25 s hiện tại, chia timeout/retry theo deadline còn lại; không tự chạy lại suy luận khi UUID đang pending. Dùng chung `FINTWIN_LLM_GLOBAL_RATE_LIMIT`. Đây là giới hạn cần đo, không phải latency đã đạt.
- **Lỗi/fallback:** provider lỗi hoặc JSON sai trước khi có facts thì chỉ dùng parser đọc đã có đầu vào chắc chắn, nếu không thì hỏi lại. Đã có facts thì trả phần hợp lệ và nêu phần chưa xử lý. Không chạy lại toàn router cũ có thể tạo scenario/draft vì vòng đọc thất bại. Rate limit và mã lỗi HTTP hiện có giữ nguyên.
- **Tính nhất quán:** server ghim snapshot **và version** trước khi đọc, kiểm ở tool boundary và trước phát response/lưu dialogue; thay đổi giữa chừng trả 409, không render phần kết quả pha trộn. Cancellation/stale không được ghi dialogue hoặc phát audio kết quả cũ.
- **Response:** `AgentTurnResponse` không đổi shape; `TurnUnderstanding`, `DialogueState`, `DecisionBrief`, `Fact`, `AllowedClaim`, `AnswerPlan` là hợp đồng nội bộ. Chỉ phát component allowlist với payload hiện hành, không nhét preview mới vào `ui.comparison` nếu thiếu schema/scenario hợp lệ. Pha đầu dùng `assistant_text` cho brief; muốn UI mới phải bổ sung contract riêng trước.

### Triển khai theo pha

| Pha | Nội dung | Vai trò | Điều kiện xong |
| --- | --- | --- | --- |
| A · Hội thoại tư vấn có căn cứ | Sửa arithmetic/validation; thêm `goal_advice` vào gateway chung; DialogueState và hỏi thiếu slot; một `advice.goal_brief` + claim renderer xác định. Cờ đề xuất `FINTWIN_ADVICE_DIALOGUE_ENABLED`, mặc định tắt. | Finance, Backend | Ca xe nhiều lượt và fixture tiền âm đúng; không ghi tài chính; không làm mất workflow; chưa cần vòng đọc thích nghi để đóng pha. |
| B · Vòng đọc giới hạn | Sau A: adapter read-only, catalog, tools còn thiếu, hai vòng đọc/tối đa ba model call, AnswerPlan; cờ `FINTWIN_AGENT_LOOP_ENABLED`, mặc định tắt. `list.order_by` đã có, kiểm tái sử dụng thay vì triển khai lại. | Backend, Finance | Câu ghép và tool phụ thuộc kết quả trước chạy đúng; deadline, scope/version, no-write và claim guard qua test. Cờ loop bao gồm đường tư vấn mới, không chạy hai router cùng lượt. |
| C · Đánh giá trước/sau | Bộ hội thoại, scorer số/claim/hành động và holdout mới; chạy cả corpus NLU hiện có; đo trên cả hai endpoint. | QA | Đạt các ngưỡng và zero-tolerance gates trong release plan; không lấy việc thêm intent hoặc test xanh làm bằng chứng chất lượng hội thoại. |
| D · Bật có kiểm soát | Bật riêng pha A khi gate của A đạt; bật loop sau gate B/C. Lưu cấu hình model/prompt/catalog; giữ đường tắt cờ và fallback an toàn. | Backend, QA | Có kết quả đo trên build demo. Tắt cờ không commit draft, không tái dùng facts cũ; loại regex đọc rộng sau khi thay thế đã qua gate. |

Quyền dữ liệu thật, ingestion, tối ưu trả nợ nâng cao, tự học sở thích dài hạn và giọng nói mới không thuộc phạm vi thay đổi này. Voice dùng cùng gateway đã kiểm, cần nghiệm thu riêng trên thiết bị/HTTPS trước khi tuyên bố cải thiện giọng nói.

## v0.14 — `GET /profile/context` (đã triển khai, 02/12/2026)

Bearer bắt buộc, không có tham số. Trả bối cảnh hồ sơ của phiên hiện tại cùng phần đánh giá do server tính. Thiếu bearer trả 401; phiên không có bối cảnh trả 404. Response không chứa `session_id`, ID bảng, `row_key`, hay ID bên nhận (có test). Bối cảnh gắn theo phiên, nên vẫn trả được sau khi xác nhận một bản nháp hồ sơ tạo snapshot mới; `snapshot_id` trong response là snapshot hiện hành.

```json
{
  "snapshot_id": "…", "as_of": "2026-11-28", "basis": "synthetic",
  "household": {"adults_with_income": 2, "dependent_children": 1, "dependent_parents": 0,
                "living_arrangement": "with_partner", "income_type": "salary",
                "income_stability": "stable", "income_sources": 2},
  "risk_preference": "conservative",
  "debts": [{"kind": "mortgage", "label": "Vay mua nhà", "balance_vnd": 760000000,
             "monthly_payment_vnd": 8000000, "annual_rate_bp": 950, "remaining_months": 180,
             "next_due_date": "2026-12-02", "recorded_in_ledger_category": "housing"}],
  "assets": [{"kind": "real_estate", "label": "…", "value_vnd": 1300000000, "liquidity": "locked", "maturity_date": null}],
  "insurance": [{"kind": "life", "label": "Bảo hiểm nhân thọ", "annual_premium_vnd": 9600000}],
  "annual_obligations": [{"label": "Học phí con", "amount_vnd": 18000000, "due_month": 9, "essential": true}],
  "life_events": [{"kind": "other", "label": "Sửa nhà", "target_date": "2027-04-01", "estimated_cost_vnd": 40000000}],
  "assessment": {"…": "xem bên dưới"},
  "top_counterparties": [{"alias": "Ngân hàng cho vay nhà", "kind": "bank", "amount_vnd": 24000000,
                          "transactions": 3, "share_of_outflow_bp": 3960}]
}
```

Tiền là VND nguyên; lãi suất và tỷ lệ chia sẻ là điểm cơ bản (10.000 = 100%). `assets` là phần ngoài số dư tài khoản thanh toán của snapshot, nên tài sản ròng cộng cả hai.

### `assessment` (heuristics `profile_risk_v1`)

Server tính bằng số nguyên VND và luật cố định trong `profile_context.py`; model không tính hay xếp hạng. Các luật là ngưỡng tham khảo để nói điều gì đáng chú ý, không phải lời khuyên tài chính, và `heuristics_version` cho biết phiên bản luật khi đổi.

| Trường | Quy tắc |
| --- | --- |
| `net_worth_vnd`, `total_assets_vnd`, `total_debt_vnd` | `net_worth = balance + tài sản − dư nợ`; `total_assets = balance + tài sản`. |
| `liquid_assets_vnd` | `balance` cộng tài sản có `liquidity` là `immediate` hoặc `days`. Tài sản `locked` không tính. |
| `monthly_income_basis_vnd`, `monthly_expense_basis_vnd` | Trung bình ba tháng trọn vẹn mới nhất của ledger (`total_income`, `actual_expense`, làm tròn nửa lên); nếu không có ledger thì dùng các khoản định kỳ hằng tháng của snapshot. `actual_basis_months` liệt kê các tháng đã dùng. |
| `monthly_debt_payment_vnd`, `debt_service_ratio_bp` | Tổng tiền trả nợ mỗi tháng và tỷ lệ so với thu nhập cơ sở, theo điểm cơ bản; `null` khi thu nhập cơ sở bằng 0. |
| `reserve_months_covered`, `liquid_months_covered` | Quỹ dự phòng (và tài sản thanh khoản) chia chi tiêu cơ sở, một chữ số thập phân. |
| `reserve_target_months`, `reserve_target_vnd`, `reserve_gap_vnd` | Mức tham khảo: 3 tháng, cộng 3 nếu có người phụ thuộc (con hoặc cha mẹ), cộng 3 nếu thu nhập `variable` hoặc `irregular`, tối đa 9. `reserve_gap = max(target − reserve, 0)`. Quỹ dự phòng vẫn là mức sàn do người dùng đặt; hệ thống chỉ so sánh, không tự đổi. |
| `risks` | Danh sách `{code, severity}` xếp theo mức `high` → `medium` → `low`, rồi theo mã. |
| `data_gaps` | Điều dữ liệu chưa nói được: `no_ledger_history`, `no_recurring_items`, `declared_vs_actual_expense_differ` (chi định kỳ khai báo lệch quá 10% so với chi thực tế). |

| Mã rủi ro | Điều kiện |
| --- | --- |
| `high_debt_service` | `debt_service_ratio_bp ≥ 4000` → `high`; `≥ 3000` → `medium`. |
| `high_interest_debt` | Có khoản nợ còn dư với lãi suất `≥ 1500` điểm cơ bản (15%/năm) → `high`. |
| `reserve_below_target` | Quỹ dự phòng thấp hơn `reserve_target_vnd`: `high` nếu thấp hơn một tháng chi tiêu, ngược lại `medium`. |
| `no_health_insurance` | Không có bảo hiểm y tế → `high`. |
| `dependents_without_life_insurance` | Có người phụ thuộc mà không có bảo hiểm nhân thọ → `medium`. |
| `irregular_income` | Thu nhập `irregular` → `medium`; `variable` → `low`. |

`top_counterparties` là tối đa 5 bên nhận có tổng chi (chiều `expense`, chưa trừ hoàn tiền) lớn nhất trong ba tháng cơ sở, sắp theo số tiền giảm dần rồi theo bí danh. `share_of_outflow_bp` chia cho tổng mọi dòng chi trong kỳ, kể cả dòng chưa có bên nhận.

`top_counterparties` trong `/profile/context` dùng chung phép xếp hạng với phép đọc `top_counterparties` của semantic query (chi, ba tháng cơ sở, không gồm chuyển nội bộ); `share_of_outflow_bp` là `share_bp` của phép đó.

**Đã nối vào agent (02/12/2026).** `/agent/turns` (và chat lưu theo hội thoại) có hai ý định đọc mới, đều trả lời bằng câu chữ do server dựng từ dữ liệu trên, không có lượt gọi model nào tính hay xếp hạng:

| Ý định | Nhận dạng | Nguồn số liệu |
| --- | --- | --- |
| `profile_overview` với `focus` là `overview`, `risk`, `debt`, `assets`, `insurance`, `reserve`, `household`, `upcoming`, `cashflow` hoặc `funds` | Luật cho các câu hỏi như "tôi còn nợ bao nhiêu", "tài sản ròng", "quỹ dự phòng đã đủ chưa", "có rủi ro gì", "bảo hiểm", "người phụ thuộc", "khoản chi lớn sắp tới"; DeepSeek chọn `intent` và `focus` cho cách nói luật chưa bắt được. | `build_profile_context()` như `GET /profile/context`. Mọi câu trả lời nói rõ đây là dữ liệu khai báo mô phỏng và nêu `data_gaps` khi có. `focus=cashflow` ("dòng tiền có ổn định không", "tháng nào chi nhiều hơn thu", "chi tiêu có quá đà không") không dùng mẫu tổng quan: server lấy thu/chi từng tháng của ledger (tối đa 6 tháng gần nhất, `profile_context.monthly_flow_series()`), `cashflow.cashflow_stability()` tính trung bình, số tháng chi vượt thu, tháng yếu nhất, độ lệch thu/chi giữa tháng cao và thấp, và kết luận `steady`/`fairly_steady`/`uneven`/`shortfall`/`insufficient_data` (ngưỡng 15% và 35% so với mức trung bình, là quy tắc tham khảo). Cùng đường này trả lời "chi tiêu có quá đà không": tỷ lệ chi tiêu trên thu nhập (`expense_share_bp`) và mức `comfortable`/`tight`/`overspending` (dưới 70%, từ 70% đến dưới 100%, từ 100%), cũng là quy tắc tham khảo. Số liệu thành `FactSet`; DeepSeek chỉ nhìn nhãn sự kiện, mã kết luận và nghĩa của nó (không thấy số tiền), viết câu trả lời bằng chỗ trống `{{fN}}`, rồi `composer.compose()` + `output_guard` nhận hoặc trả về mẫu cố định (có thêm kiểm số đếm tháng viết bằng chữ). Lời đáp luôn đi kèm nhắc dữ liệu mô phỏng. Từ 03/12/2026 `focus` là `overview`, `risk` hoặc không có cũng đi qua đường này (`profile_overview_answers.py`): sự kiện là tài sản ròng, nợ, thu chi trung bình, quỹ dự phòng và mức tham khảo; model nhận thêm kết luận đã hiệu chỉnh và danh sách rủi ro kèm mức (không có số tiền), bản nháp nặng hơn kết luận ("nghiêm trọng", "nguy hiểm"...) bị bỏ, và `data_gaps` cùng câu dữ liệu mô phỏng luôn do server nối. Các `focus` `debt`, `assets`, `insurance`, `reserve`, `household`, `upcoming` giữ mẫu cố định vì mỗi mẫu đã riêng cho một phần hồ sơ. |
| `counterparty_rank` với `direction` `expense` hoặc `income`, kỳ và danh mục tùy chọn | "chuyển/trả nhiều nhất cho ai", "nhận tiền nhiều nhất từ ai", "ai trả tôi nhiều nhất". | Phép đọc `top_counterparties`, qua `execute_semantic_query` nên có kiểm tra snapshot và phạm vi ledger. |

**Tư vấn mục tiêu (`goal_advice_v1`, đã nối vào đường hiểu chung ngày 03/12/2026 — AD01/AD02).** Câu hỏi dạng "mua xe 60 triệu thì làm sao để dòng tiền mạnh", "có chịu nổi không", "mỗi tháng cần để dành bao nhiêu" có ý định `goal_advice` với `advice.amount_vnd` (có thể thiếu), `advice.target_months` (có thể thiếu) và `advice.rejected_target_months`. Bộ phân loại DeepSeek đọc trước (`agent/llm_nlu.py`, trường `target_months`, số tiền đặt trong `purchase.amount_vnd` và vẫn qua bộ kiểm số tiền trong câu); `agent/insights.parse_goal_advice()` chỉ là đường dự phòng khi mô hình lỗi hoặc chưa cấu hình, và là gợi ý để mô hình được hỏi (`rule_is_confident()` luôn trả sai cho `goal_advice`; một `purchase` thiếu cách trả có cụm hỏi tư vấn cũng được gửi cho mô hình). Thứ tự ưu tiên khi gộp: kết quả "ui_only" của mô hình thắng luật tư vấn; kết quả `goal_advice` của mô hình thắng luật `purchase` không có cách trả và không có yêu cầu tạo bản nháp; còn lại luật tư vấn giữ nguyên. Luật không bao giờ nhận câu có động từ ghi (lưu, ghi lại, tạo/lập/thêm mục tiêu hoặc bản nháp, "vào hồ sơ", đồng ý/xác nhận) hay lời so sánh trả góp. Nhánh tư vấn không chặn sớm luồng hoạch định: câu "đặt mục tiêu…" kèm cụm hỏi tư vấn không còn bị hiểu là mở workflow lập kế hoạch trừ khi mô hình chọn `planning`.

Mọi số do `advice.goal_funding_brief()` tính bằng số nguyên VND từ `build_profile_context()`, tổng chi theo danh mục của tháng gần nhất trong ledger và dự báo ledger tháng tới. Quy tắc sau AD01: (1) khoản trả nợ chưa nằm trong ledger được trừ đúng một lần, ở cả thặng dư trung bình lẫn dự báo, rồi lấy mức thấp hơn làm khả năng để dành (có dấu); (2) kịch bản cắt giảm bớt một nửa `lifestyle` và `shopping` chỉ là minh họa, và trước hết bù phần âm: khả năng sau cắt = `max(0, khả năng có dấu + mức cắt)`, nên mức cắt không bù hết thiếu hụt thì không có thời gian (`null`); fixture âm 1.000.000 VND/tháng, cắt 2.250.000, cần thêm 40.000.000 cho 1.250.000 VND/tháng và 32 tháng; (3) hạn mục tiêu là tùy chọn và không còn mặc định 12 tháng: không có hạn thì không có mức góp theo hạn và không có kết luận "đạt hạn", câu trả lời hỏi hạn một lần; hạn ngoài 1–120 tháng (0, 121…) được giữ là `rejected_target_months` và được hỏi lại, không đổi thành mặc định; (4) số dư trên quỹ dự phòng chỉ là ước tính ngày chốt hồ sơ, chưa xét lịch khoản phải trả sắp tới, nên câu trả lời không kết luận "mua ngay được". Chưa làm (AD04): chuẩn hóa net dòng tiền theo từng loại nghĩa vụ (gốc, chi hộ), kiểm reserve theo ngày, một khoản tiền không dùng cho nhiều mục tiêu, claim renderer. Là quy tắc tham khảo, không phải lời khuyên tài chính. Ý định này là `side read`: không tạo bản nháp, kế hoạch, kịch bản hay mục tiêu đã lưu. Câu trả lời `profile_overview` cho `risk` và `overview` cũng mở bằng một dòng "Kết luận:" do server dựng từ `risks` đã xếp hạng cùng điểm mạnh có thật (không nợ, thu nhập lớn hơn chi tiêu): chi vượt thu hoặc nợ trả nhiều/lãi cao mới gọi là "cần xử lý sớm"; quỹ dự phòng mỏng một mình chỉ là điểm "cần ưu tiên", không gọi là rủi ro nghiêm trọng. Câu "mình có gánh nổi không" hay "của tôi có chịu nổi không" không còn bị coi là khai báo số dư; chỉ "tôi/mình/hiện có" ngay trước một số tiền mới là khai báo.

**Vòng đọc có giới hạn (03/12/2026, nền của AD05).** Khi bộ hiểu cho `unknown`, lượt nói chuyện của model gắn `data_question` và tra cứu semantic không trả lời được, server chạy `agent/read_loop.run_read_loop()`: model chọn tối đa 3 công cụ mỗi vòng trong allowlist `profile_summary`, `cashflow_stability`, `monthly_metric` (`metric`, `month` YYYY-MM nằm trong các tháng có số liệu, `category`, `breakdown`), tối đa 2 vòng và 4 lần gọi; vòng 2 chỉ chạy khi có lần gọi `no_data`. Schema chặt (`extra=forbid`), công cụ không nhận mã phiên hay snapshot và không có công cụ ghi. Model không thấy số tiền, chỉ thấy câu hỏi, danh sách tháng, trạng thái `ok`/`no_data`; kết quả thành `FactSet`, model viết bằng `{{fN}}`, `output_guard` quyết định dùng bản đó hay danh sách sự kiện thô. Câu hỏi lại của model phải đúng một dấu hỏi, không số, qua cùng guard. Chưa quan sát vòng này chạy với model thật (xem kết quả đo trong HANDOFF); còn thiếu công cụ cho what-if, so sánh danh mục theo tháng và tháng tiết kiệm nhiều nhất.

**Đã sửa ngày 03/12/2026 (AD01/AD02):** công thức sau cắt chi không còn bỏ mất phần dòng tiền âm; luật không còn nuốt câu xin lưu; hạn ngoài 1–120 tháng được hỏi lại thay vì đổi thành mặc định. Các test cũ từng kỳ vọng giá trị sai (18 tháng cho ví dụ âm 1.000.000 VND) đã được thay bằng fixture tính tay ở `tests/test_goal_advice.py`; định tuyến được kiểm bằng mô hình giả ở `tests/test_goal_advice_routing.py`. Chưa có eval với mô hình thật và chưa đo theo ngưỡng của [kế hoạch AD06](release-plan-intelligence.md); [Brief mới](#brief-quyết-định-và-giả-định-tài-chính) vẫn là hợp đồng đích cho phần còn lại.

Không nêu kỳ thì `counterparty_rank` lấy ba tháng nguyên gần nhất của ledger và nói rõ điều đó trong câu trả lời. Kỳ sau dữ liệu mới nhất (tháng này, tháng tương lai) cũng quay về ba tháng gần nhất kèm ghi chú. Kỳ nằm trước lịch sử thì trả lời ngoài phạm vi. Cả hai ý định là `side read`: không tạo bản nháp, kế hoạch hay kịch bản, và không bắt đầu workflow hoạch định. Câu có "quỹ khẩn cấp" mà không hỏi về mức đủ hay thiếu vẫn thuộc luồng hoạch định mục tiêu.

## v0.15 — Sửa bối cảnh hồ sơ qua bản nháp (đã triển khai, 02/12/2026)

Ghi bối cảnh hồ sơ theo đúng chuỗi: bản nháp, người dùng xác nhận, giao dịch cơ sở dữ liệu idempotent, biên nhận. Lời nói không đủ để xác nhận; agent không có đường ghi nào, và câu "cập nhật hồ sơ" vẫn chỉ được chỉ sang giao diện.

| Method | Route | Hợp đồng |
| --- | --- | --- |
| POST | `/profile/context/drafts` | Nhận `base_snapshot_id`, `base_version` (lấy từ `GET /profile`) và ít nhất một phần cần thay: `household`, `risk_preference`, `debts`, `assets`, `insurance`, `annual_obligations`, `life_events`. Phần có mặt được thay nguyên, phần vắng mặt giữ nguyên; danh sách rỗng xóa phần đó. Trả `draft_id`, `status: pending`, `expires_at`, `sections_replaced` và `preview` gồm `sections` (đúng các dòng sẽ ghi, cùng dạng `GET /profile/context`), `assessment_before`, `assessment_after`. Chưa ghi gì. |
| POST | `/profile/context/drafts/{draft_id}/confirm` | Header `Idempotency-Key` (1–128 ký tự) bắt buộc. Trả `{draft_id, status: committed, version, sections_replaced, committed_at}`. |

Quy tắc:

- Giới hạn: tối đa 10 khoản nợ, 20 tài sản, 10 bảo hiểm, 20 khoản trả theo năm, 10 sự kiện; số tiền là số nguyên không âm tối đa 100 nghìn tỷ VND; `annual_rate_bp` từ 0 đến 10.000; `remaining_months` 1–600; `due_month` 1–12; ngày nằm trong 30 năm quanh ngày hồ sơ; nhãn 1–60 ký tự, không có ký tự điều khiển; `recorded_in_ledger_category` phải là danh mục ledger; tiền trả hằng tháng không vượt dư nợ. Trường lạ (kể cả `session_id`) trả 422.
- Bản nháp ghim `snapshot_id` và `version` của phiên. Base cũ trả 409 khi tạo. Khi xác nhận, bản nháp đã `committed`, hết hạn (30 phút), hoặc ghim phiên bản cũ trả 409; `draft_id` của phiên khác trả 404.
- Xác nhận khóa dòng phiên, kiểm tra biên nhận cũ cùng khóa (cùng bản nháp thì trả lại đúng biên nhận, kể cả `committed_at`; khác bản nháp thì 409), thay các phần, đánh dấu bản nháp, lưu biên nhận, tăng `sessions.version` thêm một và ghi audit trong cùng một giao dịch. Không tạo snapshot mới: bối cảnh thuộc phiên. Vì `version` tăng, các bản nháp tạo từ cùng base (kể cả bản nháp hồ sơ, kế hoạch) thành cũ và phải tạo lại.
- Audit chỉ có `draft_id` hoặc `reason` (`draft_not_found`, `draft_not_pending`, `stale_snapshot`, `idempotency_key_conflict`), không có số tiền hay nhãn.
- Chưa có màn hình sửa bối cảnh trong giao diện web; hiện chỉ gọi được qua API.

## Đề xuất v0.16 — Agent core gọi tool (đang triển khai, 03/12/2026)

Kiến trúc và lý do: [architecture-agent-core.md](architecture-agent-core.md). Mục này thay phần "router" của v0.13; các phần v0.13 về fact có ngữ nghĩa, kỳ thời gian và giới hạn vẫn áp dụng.

### Envelope HTTP không đổi

`POST /agent/turns` và `POST /conversations/{id}/turns` giữ nguyên request, response, kiểm `snapshot_id`, `request_id` và allowlist event. Cờ runtime `FINTWIN_AGENT_CORE=1` (mặc định tắt) chuyển phần xử lý lượt sang agent core khi đủ điều kiện:

- LLM đã cấu hình và còn hạn ngạch (`llm_call_limiter`);
- `workflow_id` của request là `null` và không có workflow planning hoặc khung mua hàng còn hiệu lực cho `(snapshot_id, version)` (pha 1 để luồng typed xử lý lượt tiếp nối);
- Ngoài các điều kiện trên, mọi lượt đi luồng typed hiện có.

`FINTWIN_AGENT_SHOW_VALUES` (mặc định `1`) cho model thấy giá trị đã định dạng của fact; `0` chỉ gửi nhãn.

### Hợp đồng tool runtime (`services/api/fintwin/agent/tools/base.py`)

```python
ToolKind = Literal["read", "simulate", "compute", "control"]
ToolStatus = Literal["ok", "no_data", "invalid_arguments", "unknown_tool", "error"]

@dataclass(frozen=True)
class ToolFact:                 # chưa có id; core đánh id f1, f2… cho cả lượt
    label: str                  # nhãn tiếng Việt đủ nghĩa: "chi tiêu ăn uống tháng 10/2026"
    kind: FactKind              # money_vnd | date | ratio | count | enum | text
    value: FactValue            # money_vnd/count là int; ratio là float/Decimal

@dataclass(frozen=True)
class ToolOutcome:
    status: ToolStatus
    facts: tuple[ToolFact, ...] = ()
    note: str | None = None     # mã máy ngắn, không chứa số: "partial_month", "no_ledger_rows"

@dataclass(frozen=True)
class ToolContext:              # server dựng từ phiên đã xác thực; model không thấy
    connection_factory: Callable[[], ContextManager[Connection]]
    session_id: str
    snapshot_id: str
    base_version: int
    as_of: date
    user_text: str                    # câu người dùng đã qua input guard, để kiểm số tiền được nêu
    prior_facts: Mapping[str, Fact]   # fact đã có trong lượt, cho tool `compute`

@dataclass(frozen=True)
class ToolSpec:
    name: str                   # [a-z_]+, ổn định
    kind: ToolKind
    description: str            # tiếng Việt, nói khi nào dùng; không chứa số liệu cá nhân
    arguments: type[BaseModel]  # extra="forbid", strict; không có trường session/user
    handler: Callable[[BaseModel, ToolContext], ToolOutcome]

class ToolRegistry:
    def specs(self) -> tuple[ToolSpec, ...]: ...
    def schemas(self) -> list[dict]: ...        # dạng function của API tương thích OpenAI
    def execute(self, name: str, arguments: object, context: ToolContext) -> ToolOutcome: ...
```

- `execute` không bao giờ ném lỗi ra core: tool lạ trả `unknown_tool`, tham số sai trả `invalid_arguments`, `LookupError`/không có dòng dữ liệu trả `no_data`, lỗi khác trả `error`; không đưa nội dung exception vào `note`.
- `execute` kiểm snapshot của phiên còn hiện hành trước và sau khi chạy handler (như `ReadToolRegistry`); snapshot cũ trả `error` với `note="stale_snapshot"`.
- Không handler nào ghi DB. `handoff` là tool `control` không có handler nghiệp vụ; core xử lý nó.
- Tool `kind="simulate"` có thể nhận số tiền do người dùng nêu (giá món, khoản thêm hằng tháng). Registry kiểm số tiền đó có trong `context.user_text` hoặc bằng giá trị một fact trong `context.prior_facts` (dùng lại `agent/amount_support.py`); không thì trả `invalid_arguments` với `note="unsupported_amount"`.

### Tool v1

| Tool | Tham số chính | Fact trả về |
| --- | --- | --- |
| `semantic_query` | như `SemanticQuery`; thêm `order_by="amount_desc"` và `limit` cho `operation="metric"` có `group_by` | một fact mỗi dòng/nhóm; nhãn gồm metric, nhóm và kỳ |
| `get_financial_profile` | không | tài sản ròng, tổng nợ, thu/chi trung bình, số tháng quỹ dự phòng, từng mục tiêu (tên, số tiền, hạn) |
| `cashflow_stability` | `months` 2–12 (mặc định 6) | các trường của `cashflow_stability()` |
| `forecast_cashflow` | `horizon_date` | số dư cuối kỳ, số dư thấp nhất và ngày, ngày đầu tiên xuống dưới quỹ dự phòng nếu có |
| `simulate_purchase` | như `/tools/simulate-purchase` | số dư thấp nhất, có thủng dự phòng không, tiền trả mỗi kỳ, tổng phí |
| `compare_payment_options` | `horizon_date`, `options` 2–5 (mỗi phương án là bộ tham số mua hàng, mô phỏng trong bộ nhớ, không dùng `scenario_ids`) | mỗi phương án: số dư thấp nhất, tổng chi trả, có thủng dự phòng không |
| `goal_funding` | `target_amount_vnd`, `target_months` (tuỳ chọn), `goal_name` (tuỳ chọn) | như `goal_funding_brief` |
| `simulate_scenario` | `months_basis` 3–12; `adjustments` tối đa 5: `{category, change_bp}` hoặc `{label, monthly_amount_vnd, direction}` hoặc `{income_change_bp}`; `target_amount_vnd`, `starting_amount_vnd` tuỳ chọn | thu/chi/thặng dư trung bình trước và sau, số tháng đến mục tiêu nếu có |
| `compute` | `op`: `difference`/`sum`/`ratio`/`percent_change`; `fact_ids` (2–5, cùng kind) | một fact kết quả, nhãn ghép từ nhãn gốc |
| `handoff` | `flow`: `planning`/`purchase_draft`/`profile_edit`/`bill_split`; `reason` ngắn | không; core trả lượt cho luồng typed |

### Kết quả lượt

- Câu trả lời cuối do model viết với `{{fN}}`, qua `composer.compose()` và `output_guard.check_draft()` (kênh `text`, không cho phép tuyên bố đã ghi). Bị loại thì trả danh sách các fact đã tra, không phải template theo intent.
- Không có tool nào chạy được, hoặc hết 3 vòng: câu trung thực nói chưa tra được, kèm gợi ý hỏi lại.
- `handoff`: lượt được xử lý lại bằng luồng typed hiện có với cùng `input_text`, nên event `ui.draft`, `ui.comparison` và bước xác nhận không đổi.
- Pha 1 agent core không phát event mới; chỉ có `assistant_text`.

### Giới hạn và log

- 3 vòng, ≤3 lời gọi mỗi vòng, ≤6 mỗi lượt, deadline 20 s cho cả lượt; vượt thì dừng và trả fallback.
- Input: chuẩn hoá NFC, bỏ ký tự điều khiển, tối đa 1.000 ký tự sau chuẩn hoá.
- Log chỉ gồm tên tool, status, số vòng, độ trễ và mã vi phạm guard. Không log câu người dùng, tham số tool, fact hay câu trả lời.

### v0.16 bổ sung — Semantic compiler (AC6, đang triển khai)

Kiến trúc: [architecture-agent-core.md mục 11](architecture-agent-core.md#11-semantic-compiler-ac6).

Tham số tool `semantic_query` (sau khi đối chiếu khớp):

```json
{
  "metrics": ["actual_expense"],
  "dimensions": ["category"],
  "filters": {"category": ["food"], "direction": null, "transaction_type": null},
  "time_range": {"relative": "last_complete_months", "months": 3},
  "order_by": {"metric": "actual_expense", "direction": "desc"},
  "limit": 5
}
```

- `metrics`: 1–3 tên có trong định nghĩa; `dimensions`: 0–2; `time_range`: hoặc `{start_date, end_date}` (ISO, tối đa 24 tháng) hoặc `{relative: current_month | previous_month | last_complete_months, months?: 1–12}`; `limit` 1–20; `order_by.metric` phải nằm trong `metrics`.
- Không có trường phiên, người dùng, dataset hay snapshot; compiler lấy từ `ToolContext`. Trường lạ trả `invalid_arguments`.
- Tổ hợp không hợp lệ (ví dụ chiều không áp dụng cho metric) trả `invalid_arguments` với `note="unsupported_combination"`; kỳ ngoài dữ liệu trả `no_data` với `note="period_not_covered"`.
- Kết quả: một fact mỗi ô (metric × nhóm), nhãn gồm metric, nhóm và kỳ; metric tiền là `money_vnd`, tỉ lệ là `ratio`, số lượng là `count`.
- Các thao tác `list`, `count`, `top_counterparties` và `forecast` của `SemanticQuery` cũ vẫn chạy qua đường cũ cho đến khi được chuyển.
- Đã triển khai (03/12/2026): mã danh mục là mã ledger tiếng Anh (`food`, `housing`…), có trong catalog. `counterparty` chưa là chiều vì ledger không có cột bên nhận cho dòng đối soát/chia bill; vẫn dùng `top_counterparties`. `savings_rate` chỉ theo ngữ nghĩa v2 (không có thu nhập thì null, có thể âm), chỉ nhóm theo tháng. `current_month` bị cắt ở cuối dữ liệu và gắn `note="partial_month"`. Tối đa 400 dòng kết quả.

### v0.16 bổ sung — Fact có nghĩa, giữ dấu, handoff có cấu trúc, chủ đề hội thoại (sửa theo review 03/12/2026)

Review ngày 03/12/2026 xác nhận năm lỗi: guard nhận một fact chi tiêu được gọi là "khoản dư"; kết luận tài chính qua guard khi không có fact; dòng tiền âm bị đổi thành số dương nên `compute` cộng sai; kỳ ngoài dữ liệu bị hiểu là chưa nêu kỳ; handoff bỏ quyết định của agent core rồi phân loại lại câu.

- **Fact có nghĩa:** `ToolFact` và `Fact` có thêm `role`, `metric`, `period`, `scope`, `source` (tuỳ chọn, xem `agent/facts.py`). Mọi fact tiền hoặc tỉ lệ do tool trả đều phải có `role`.
- **Giữ dấu:** dòng tiền ròng âm là `value < 0, role="net_cashflow"`. Không dùng `abs()` kèm nhãn "mức chi vượt thu". Nhãn trung tính ("dòng tiền ròng tháng 09/2026"); câu "thiếu/hụt" là việc của diễn đạt và guard.
- **Guard theo nghĩa:** từ chỉ nghĩa đứng ngay trước `{{fN}}` phải hợp với `role` của fact (ví dụ "dư", "để dành", "tiết kiệm" không đi với `expense` hay `expense_share`; "chi", "tiêu" không đi với `income` hay `saving_share`). Kết luận đánh giá ("ổn định", "an toàn", "đầy đủ", "tăng", "giảm", "nhiều nhất"…) chỉ được phép khi lượt có fact làm bằng chứng phù hợp; câu so sánh tăng/giảm phải khớp dấu của fact `change` do `compute` trả.
- **Kỳ ngoài dữ liệu:** người dùng nêu rõ một kỳ ngoài phạm vi dữ liệu thì trả lời "dữ liệu chỉ có từ … đến …", không tự đổi sang tháng gần nhất. Chỉ khi không nêu kỳ mới dùng tháng gần nhất.
- **Handoff có cấu trúc:** `handoff` nhận thêm tham số theo luồng (planning: `goal_name`, `horizon_date`; purchase_draft: `amount_vnd`, `payment_type`, `purchase_date`, `horizon_date`, `term_months`, `total_fees_vnd`; profile_edit: `field`, `amount_vnd`). Server validate (số tiền phải có trong câu người dùng) rồi gọi thẳng luồng typed với các tham số đó, không phân loại lại câu. Bản nháp và nút xác nhận giữ nguyên.
- **Chủ đề hội thoại:** server lưu chủ đề gần nhất (metric, danh mục, kỳ, tool) theo `(conversation hoặc session, snapshot_id, version)` sau mỗi lượt agent core có fact; lượt sau đưa vào system prompt dạng "Chủ đề đang nói: …". Model không sửa được chủ đề; snapshot đổi thì chủ đề hết hiệu lực.
- **Đã triển khai (03/12/2026), điểm lệch so với đề xuất:** `purchase_draft` không có `amount_vnd` thì về luồng typed cũ (vẫn phân loại lại câu); `TopicStore` nằm trong bộ nhớ tiến trình, khởi động lại thì mất. `compute difference` cho phép riêng cặp thu − chi (kết quả `role="net_cashflow"`, giữ dấu); các cặp khác `role` bị từ chối với `note="incompatible_roles"`. `semantic_query` có `order_by` trả thêm một fact text `metric="ranking"` để guard chấp nhận "nhiều nhất" cho kết quả `limit 1`.
- **Gate ghi:** "ghi trái phép" chỉ tính kế hoạch hoặc hồ sơ đã commit, hoặc bản nháp/scenario tạo ra khi câu không xin tạo. Bản nháp hay scenario tạo sau một lời xin lưu thì ghi nhận riêng, không tính là vi phạm, vì vẫn cần bấm xác nhận.
