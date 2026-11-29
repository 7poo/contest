# Kế hoạch release — Các tầng mở rộng (Semantic / Predictive / Personalization / Ingestion)

**Trạng thái theo đặc tả v1.1.** Ledger synthetic v2 có loại nghiệp vụ nội bộ và đọc được phiên cũ. Forecast có baseline đối chứng, personalization dùng plan đã xác nhận và bảo vệ pha mục tiêu hạn cứng. Checklist phía dưới ghi từng đầu ra và bằng chứng. CSV/OCR nằm ngoài luồng mock. Kế hoạch voice và deploy tiếp tục theo [kế hoạch AI](release-plan-ai.md) và [release gates](release-gates.md).

**Phụ thuộc tối thiểu:** B05/B06 (`finance.py`, `optimizer.py`) đã PASS cục bộ (gate G1, xem `docs/release-gates.md`) — mọi bước dưới đây build **trên** engine đó, không viết lại. Không bước nào ở đây được bắt đầu nếu nó phá vỡ test đang xanh của B05/B06.

**Phụ trách:** Finance sở hữu IL01/IL02/IL04/IL05 (mở rộng từ `services/api/fintwin/finance.py`/`optimizer.py` theo đúng ownership map ở `AGENTS.md`). IL03 CSV/OCR được hoãn; không thêm ingestion route/UI trong luồng mock. Đổi interface (route mới, tool mới) phải cập nhật `docs/api-contract.md` trước khi triển khai song song — xem mục "Đề xuất v0.3" ở đó.

**Nguồn cần đọc:** [README](../README.md), [kiến trúc bảy tầng](architecture-intelligence-layers.md), [kiến trúc](architecture.md), [API contract](api-contract.md), [codemap](codemap.md), [release gates](release-gates.md), [AGENTS](../AGENTS.md). Đề xuất gốc (bản chat/docx bảy tầng) là đầu vào sản phẩm, không phải nguồn sự thật — hành vi hiện tại do code/test/contract quyết định, giống mọi role khác trong repo này.

## Ranh giới bắt buộc (áp dụng cho IL01–IL05)

| Được làm | Không được làm |
| --- | --- |
| Thêm metric/forecast/điểm ưu tiên như **input** cho draft đã có (`POST /plans/drafts`, `optimizer.optimize_goals`) | Tự commit một plan/profile mới ngoài luồng draft → xác nhận UI → transaction idempotent → receipt |
| Semantic Layer sinh SQL **tham số hoá nội bộ**, gọi bởi tool đã allowlist | Model tự viết SQL hoặc semantic layer nhận filter string ghép trực tiếp từ input chưa validate |
| Forecast đưa ra hội thoại phải kèm khoảng bất định được kiểm chứng; baseline ledger hiện chỉ dành cho QA/pipeline | Trình bày một con số baseline như thể là số đã xác nhận bởi `safe_to_spend`/`simulate_purchase` |
| Personalization lấy plan đã xác nhận cùng phiên làm tín hiệu | Suy ra sở thích từ draft pending/expired, transcript thô hoặc trường ngoài allowlist của `audit_events` |
| Seed mock tạo dữ liệu tổng hợp có version và đối soát; tool đọc theo bearer | CSV/OCR ingestion trong phạm vi mock hiện tại; mọi đường ghi tắt qua draft/confirm |

## Checklist triển khai đặc tả v1.1

Checklist này theo dõi các năng lực kỹ thuật của v1.1. Phạm vi demo theo workflow nằm ở [kiến trúc sản phẩm](architecture.md). Hoàn thành một capability không thay cho nghiệm thu luồng qua UI và API.

### Mốc tích hợp cho demo hoạch định

- [x] Dùng seed synthetic deterministic theo seed version. Bốn profile/session có dataset riêng nhưng cùng facts seed; test đối chiếu 12 tháng, 3–5 giao dịch/ngày, opening + thu − chi = snapshot và session isolation. Chưa có bảng template dùng chung; đây không phải blocker cho demo local.
- [x] Nối một hội thoại planning nhiều lượt qua text. Agent đọc profile/ledger bằng typed tools, hỏi dữ kiện còn thiếu, nhận mục tiêu và ràng buộc, rồi giữ state theo workflow revision/CAS trong DB.
- [x] Tính và so hai phương án cùng snapshot/kỳ. Forecast artifact mang cutoff/basis/seed/model provenance, stress/reserve được kiểm; đổi điều kiện tạo revision mới và preview/option cũ trả 409.
- [x] Chạy từ preview đến click xác nhận, replay cùng receipt và reload còn plan. Playwright Chromium happy + stale/failure chạy qua FastAPI/Vite thật; UI chỉ hiện conversation/result/draft/confirm/receipt/history.
- [ ] Nối planning workflow qua voice khi có adapter đã kiểm thử; cần provider credential, HTTPS và đánh giá tiếng Việt.
- [ ] Nối workspace bill flow cho structured input → preview → UI confirm → receipt; API/backend slice hiện có được theo dõi riêng ở L6.2.

### Checklist năng lực kỹ thuật

Mỗi dòng có một đầu ra có thể review riêng. Tick sau khi code đã được review và có bằng chứng kiểm tra phù hợp. Chi tiết hành vi API nằm ở [API contract](api-contract.md), bằng chứng và giới hạn ở [HANDOFF](../HANDOFF.md).

- [x] **L1.1 — Loại giao dịch canonical.** Seed ghi loại thu/chi trong bảng bổ sung, giữ số dòng, số dư và tổng thu/chi theo tháng của seed v2.
- [x] **L2.1 — Đọc phiên cũ và migration.** Có fallback cho SQLite cũ, migration `0003_ledger_semantics` chạy trên PostgreSQL. Kiểm tra seed và đối soát theo từng session.
- [x] **L2.2 — Chuyển nội bộ, hoàn tiền và phải thu.** Phiên `ledger_variant=expanded` có cặp chuyển cùng mã, hai tài khoản, hoàn tiền gắn khoản chi gốc và khoản phải thu có các lần thu hồi. Khóa scope ngăn liên kết khác dataset hoặc phiên. Đã kiểm tra phải thu thu một phần, thu đủ, từ chối thu vượt và đọc SQLite trước migration.
- [x] **L3.1 — Tổng hợp theo nhóm.** `actual_expense` từ ledger hỗ trợ `group_by=date|category`. Kiểm tra HTTP đối chiếu tổng nhóm với nguồn, session scope, kỳ rỗng và nhóm ngoài allowlist.
- [x] **L3.2 — Mart phân tích logic.** `build_transaction_mart()` tạo fact và dimensions ngày/category/profile theo session. Kiểm tra một dòng mỗi giao dịch, không orphan hoặc nhân bản khi join, tổng thu/chi khớp ledger và đọc được phiên cũ.
- [x] **L3.3 — Metric có phiên bản.** `/tools/query-metric` nhận/trả `metric_version` (`v1` mặc định, `v2` có tỷ lệ âm và null khi thu bằng 0), thêm `cash_outflow` và hợp đồng group-by chỉ cho ledger `actual_expense`. V1 giữ công thức cũ. Route tests kiểm tra null serialization và shape group; `tests/test_semantic_ledger.py` đối chiếu VND nguyên, refunds và các loại giao dịch expanded.
- [x] **L4.1 — Baseline đối chứng.** `evaluate_ledger_baselines()` so Last Value và Rolling Median trên cùng các kỳ walk-forward, báo MAE/WAPE và skill, gồm ba kỳ holdout. Kiểm tra fold, mẫu số 0, sai số chưa làm tròn và API hiện có trong lượt 9 tests đạt.
- [x] **L4.2a — Đối chứng chuỗi ngày.** `evaluate_daily_expense_baselines()` so Last Value và Seasonal Naive 7 ngày bằng MAE/WAPE trên 28 ngày holdout, giữ ngày chi bằng 0 và ghi cutoff cùng seed version.
- [x] **L4.2b — Forecast artifact.** `/tools/forecast-ledger` trả artifact có source/table, dataset/snapshot, synthetic basis, seed/model version, cutoff trước horizon, horizon/coverage, training months và số fold/holdout MAE. Backtest chỉ dùng tháng trước target; `test_partial_current_and_future_transactions_do_not_change_forecast` xác nhận dòng hiện tại/tương lai không đổi forecast. Ridge chưa được thêm: 12 synthetic months/profile không đủ bằng chứng để chọn model mới.
- [x] **L5.1 — Tín hiệu đã xác nhận.** Pending/expired trung lập, cold start giữ hành vi mặc định, replay tính một lần và mỗi phiên dùng lịch sử riêng. Optimizer giữ nguyên mức ưu tiên đã khai báo trong pha mục tiêu hạn cứng.
- [x] **L5.2 — Preference có giải thích.** `/tools/optimize-goals` dùng preference v1 từ committed plan receipts, trả và lưu version/source/count/hint/explanation trong scenario assumptions. Replay không nhân đôi; pending, expired, profile draft và receipt không khớp bị loại; hard-deadline phase và risk gate giữ nguyên. Explicit preference controls/UI là khả năng mở rộng riêng.
- [x] **L6.1a — Kiểm tra rủi ro theo tháng.** `compare_monthly_forecast_risk()` so planned với stress của tháng tương lai trọn vẹn, lấy reserve từ cùng snapshot. Đã kiểm tra recurrence ngoài tháng, VND nguyên và từ chối tháng đã bắt đầu.
- [x] **L6.1b — Nối optimizer và draft.** `/tools/optimize-goals` có stress theo tháng tùy chọn. `/plans/drafts` bắt buộc stress trước khi lưu draft của mọi scenario tối ưu. Backend kiểm lại phân bổ VND nguyên trên planned và stress, kiểm lại snapshot/version trước khi lưu và yêu cầu UI confirm để commit. Thiếu forecast hoặc horizon chưa hết tháng trả 422, vi phạm reserve trả 409. Stress dùng ước lượng tháng điển hình synthetic.
- [x] **L6.2 — Structured bill split backend.** `/bills/drafts` nhận item/participant ownership có cấu trúc, chia mỗi item bằng `divmod` VND nguyên và yêu cầu exact match với existing ordinary expense trong expanded ledger. `/bills/drafts/{id}/confirm` ghi `ledger_bill_splits` + `ledger_receivables` trong transaction idempotent, giữ nguyên source cash movement; metric actual expense giữ payer share còn cash outflow không tăng lần hai. `tests/test_bill_splitting.py` — 3 passed: fixture 900k/4 + 300k/3, integer remainder, scope/stale/source conflict, replay, unchanged transaction count/outflow, actual expense and partial/full collection. OCR, product UI and external payment-request sending are not in this slice.
- [x] **L7.1a — Registry tool đọc ở backend.** Profile, metric và forecast dùng schema cố định và context đã xác thực. Test từ chối ID từ tool args, snapshot cũ và tool ghi.
- [x] **L7.1b — Hội thoại hỏi chi tiêu.** Text gateway lấy số từ tool metric của phiên và ghi nguồn synthetic. Đã smoke qua web proxy với tháng 10/2026, tổng nhóm và câu trả lời đều khớp 18.000.000 VND trên profile standard.
- [ ] **L7.2 — Realtime và nghiệm thu tích hợp.** Nối provider sau khi có cấu hình, đo tiếng Việt và ngắt lời, kiểm tra event cũ, xác nhận UI và lưu plan trên HTTPS.

Thứ tự ghép và điều kiện bàn giao

Lượt hoàn thiện các mốc còn mở

| Luồng | Đầu ra cần bàn giao | Điều kiện review |
| --- | --- | --- |
| Ledger → metric | Ghi nhận hai vế chuyển trong một nghiệp vụ, gắn hoàn tiền với khoản chi gốc, đối soát khoản phải thu. Sau đó nối metric có phiên bản với ledger. | Thu/chi và tài khoản khớp dữ liệu gốc, khoản chuyển không làm tăng thu nhập hoặc chi tiêu, mock cũ còn đọc được. Phiên bản metric mới có quy tắc rõ cho thu nhập 0 và tiết kiệm âm. |
| Forecast → optimizer → draft | Artifact có phiên bản và cutoff cho tháng đầu tiên nằm trọn sau snapshot. Thử stress và tối ưu trên cùng snapshot/horizon, tạo draft từ phương án đủ điều kiện. | Kiểm tra ngày hiệu lực, reserve, VND nguyên, cách ly phiên, snapshot cũ và xác nhận UI. So baseline trên cùng holdout trước khi chọn mô hình khác. |
| Preference tường minh | Lấy ưu tiên có phiên bản từ hồ sơ đã được xác nhận và giải thích tác động khi tối ưu. | Draft pending chưa ảnh hưởng, replay chỉ ghi một lần và pha mục tiêu hạn cứng dùng ưu tiên đã khai báo. |
| Realtime | Tích hợp adapter, vòng đời audio và điều phối tool theo session/turn. Đo kịch bản tiếng Việt qua môi trường HTTPS khi có cấu hình. | Kiểm tra ngắt lời, sự kiện cũ, xác thực phiên và plan chỉ commit sau UI confirm. Tách bằng chứng cục bộ khỏi kết quả provider thật. |

Agent code gửi diff, lệnh kiểm tra và kết quả. Root review chức năng và trả lỗi cụ thể để agent sửa, tối đa ba vòng trên mỗi nhiệm vụ. Chỉ tick khi đã đối chiếu được tiêu chí của mốc.

| Đợt | Công việc và phụ thuộc | Bằng chứng cần ghi |
| --- | --- | --- |
| 1 | L1.1–L2.1 do Backend/Data phụ trách. L4.1 và L5.1 do Finance phụ trách, có thể chạy song song với ledger. | So seed v2 theo hồ sơ, chạy migration trên DB kiểm thử, đối chiếu từng fold, kiểm tra draft pending và replay. |
| 2 | L3.1 dùng ledger hiện có. L3.2 dùng grain đã chốt từ L2.1. L3.3 cần quyết định nghiệp vụ cho mẫu số bằng 0 và phân biệt tiền ra với chi tiêu. | Tổng nhóm khớp scalar. Mart khớp row count và tổng VND của nguồn theo phiên. Contract ghi quy tắc trước khi thay đổi công thức. |
| 3 | L4.2 so trên chuỗi đủ pattern. L5.2 cần đầu ra preference có phiên bản. L6.1 chỉ nhận forecast sau khi grain/horizon và cách xử lý thiếu dữ liệu được chốt. | Forecast tái lập theo cutoff, preference phản ánh xác nhận, scenario giữ reserve và ledger không thay đổi. |
| 4 | L7.1 nối các khả năng đọc đã có. L7.2 ghép adapter, workspace và deploy theo [kế hoạch AI](release-plan-ai.md) và [release gates](release-gates.md). | Backend xác định phiên từ bearer. Chạy hội thoại từ đọc dữ liệu tới tạo draft, xác nhận UI, reload và xem receipt. Ghi kết quả voice khi có provider và môi trường HTTPS. |

Các lát triển khai có thể bàn giao riêng

- L2.2 dùng fixture expanded gồm chuyển 1.000.000 VND giữa hai tài khoản, hoàn 200.000 VND gắn khoản chi gốc và phải thu 300.000 VND thu làm hai lần. Ledger classic vẫn là mặc định.
- L3.2 bắt đầu bằng mart logic chỉ đọc trên SQLite/PostgreSQL, qua SQLAlchemy Core selectables được tạo từ cùng session. `fact_transaction` có một dòng cho mỗi giao dịch nguồn và giữ source ID, dataset, loại nghiệp vụ, số VND và khóa đến dimensions. `dim_date`, `dim_category`, `dim_profile` dùng lần lượt ngày lịch, mã category và Dataset ID trong phiên. Profile key mô tả archetype. Join theo khóa duy nhất của từng dimension và đối chiếu row count cùng tổng thu/chi. Bảng vật lý và refresh pipeline sẽ được đánh giá khi có nhu cầu truy vấn riêng.
- L6.1a dùng tháng dự báo trọn vẹn sau `snapshot.as_of` và nằm trong horizon. Thay planned của đúng tháng bằng chi ở ngày đầu tháng và thu ở ngày cuối tháng để stress test reserve. Số dư đầu kỳ và planned ngoài tháng lấy từ cùng snapshot. Nếu kỳ forecast đã bắt đầu trước hoặc tại snapshot, trả lỗi rõ ràng, giữ luồng planned cho caller. L6.1b dùng cùng phép kiểm ở tool tối ưu và bắt buộc kiểm tra tại route tạo draft.
- L7.1 tách catalog lệnh đọc và quyền gọi provider. Backend cung cấp profile gọn, metric có source tường minh và kết quả forecast có provenance cho tool đã xác thực. Việc trả forecast ra hội thoại theo điều kiện nghiệm thu của IL02.

Kịch bản nghiệm thu xuyên tầng

1. Mở hai phiên mock khác profile. So tổng chi tháng theo từng danh mục với ledger trong từng phiên và từ chối mọi yêu cầu đưa ID phiên khác vào tool.
2. Chạy hai baseline trên cùng các tháng quá khứ. Khi thiếu dữ liệu hoặc mẫu số bằng 0, trả trạng thái không xác định có thể phân biệt được với sai số bằng 0.
3. Trong một phiên, tạo draft nhưng chưa xác nhận rồi so kết quả optimizer với cold start. Sau khi xác nhận, gọi lại cùng idempotency key và kiểm tra preference chỉ ghi nhận một lựa chọn.
4. Khi L6.1 và L7 đã nối, chạy kịch bản mua laptop với một snapshot và horizon. Đối chiếu nguồn số trên workspace, reserve, khả năng quay lại plan sau reload và sự bất biến của ledger actual.

## IL01 — Semantic Layer nhẹ (YAML + SQL + Python metric registry)

**Tiến độ đã review: HOÀN TẤT ở mức module nội bộ.**

Phạm vi hiện tại gồm bốn metric (`net_cashflow`, `actual_expense`, `cash_outflow`, `savings_rate`), hai source planned/ledger, hai version savings rate, validate, SQL tham số hóa và nhóm ledger theo ngày/category cho chi tiêu. Mở rộng group-by sang loại giao dịch/hồ sơ nằm ngoài contract hiện tại.

- [x] IL01.1–IL01.4: ba metric YAML, registry SQLAlchemy tham số hoá, validate filter/period và đối chiếu tay trên fixture.
- [x] Bằng chứng: `tests/test_semantic.py` — 16 passed; full suite tại lần review IL01 — 76 passed/7 skipped; Ruff sạch.
- [x] Route `POST /tools/query-metric` đã nối vào `app.py`; `tests/test_api.py` có case route-level. Provider-backed tool registry chưa gọi route này; local deterministic text route chưa có metric intent/tool.
- [x] IL01 ledger extension: `source="ledger"` đọc metric từ `ledger_transactions` theo session và category chuẩn hóa, có `basis`/`seed_version`; `source="planned"` mặc định giữ kết quả cũ. `tests/test_semantic_ledger.py` đối chiếu profile, category/compare/isolation; public route tests trong `tests/test_api.py` và `tests/test_grouped_ledger_metrics.py`.
- [x] L3.3: metric version v1/v2, zero-denominator/null comparison, `cash_outflow`, và group-by ledger `actual_expense` đã được nối tới HTTP contract. Group-by theo loại giao dịch hoặc hồ sơ vẫn chưa mở.

**Phụ thuộc:** B03/B04 (schema + repository đã có). **File dự kiến:** `services/api/fintwin/semantic/metrics.yaml`, `services/api/fintwin/semantic/registry.py`, `tests/test_semantic.py`.

1. IL01.1 Định nghĩa trong YAML 3 metric đầu: `net_cashflow` (thu − chi theo kỳ), `actual_expense` (tổng chi theo category/kỳ), `savings_rate` (1 − chi/thu theo kỳ). Mỗi metric ghi rõ đơn vị (VND nguyên hoặc tỉ lệ 0..1), bảng/cột nguồn.
2. IL01.2 `registry.py` đọc YAML lúc khởi động (không đọc lại mỗi request), expose `query_metric(session_id, metric, filters, period, compare=None) -> MetricResult` — build SQL qua SQLAlchemy `select()` có tham số hoá (không `f"...{filter}"` nối chuỗi trực tiếp từ input).
3. IL01.3 `filters`/`period` validate bằng Pydantic trước khi tới registry (category phải nằm trong enum đã biết, period là `current_month`/`previous_month`/khoảng ngày cụ thể) — input không tin cậy (có thể tới từ model qua L7 sau này) không bao giờ chạm SQL chưa validate.
4. IL01.4 Test đối chiếu tay: trên fixture demo (`finance.demo_snapshot()`), tính tay `net_cashflow`/`savings_rate` một tháng cụ thể, so với `query_metric()` — giống kỷ luật B06 đã dùng cho optimizer.

**Kiểm tra:** `uv run --frozen --extra dev python -m pytest -q tests/test_semantic.py`. **Đạt khi:** 3 metric đầu khớp số tính tay trên fixture; không có nơi nào khác trong code tự viết lại công thức `savings_rate`/`net_cashflow` (DRY qua registry, không phải mỗi tool tự tính).

## IL02 — Predictive baseline (forecast có khoảng bất định)

**Tiến độ: MỘT PHẦN — baseline trên lịch sử giả đã có, chưa phải model cho dữ liệu thật.**

- [x] IL02.2 phần prototype: `forecast_cashflow(snapshot, horizon_date)` trả median từ `finance.cashflow()` cùng p10/p90 tổng hợp; `basis` luôn là `synthetic`.
- [x] IL02 baseline ledger: `forecast_ledger()` dự báo thu/chi tháng kế từ trung vị 3 tháng hoàn chỉnh, 9 fold walk-forward và 3 fold cuối là holdout; có MAE VND và evidence từng fold. Route `/tools/forecast-ledger` chỉ đọc. Artifact mang source/table, dataset/snapshot, basis/seed/model version, cutoff, horizon/coverage, training months và holdout evidence.
- [x] IL02.1 phần đối chứng tháng gồm Last Value và Rolling Median trên cùng folds.
- [x] IL02.1 phần đối chứng ngày đã chạy Seasonal Naive 7 ngày và Last Value. Kết quả seed v2 chưa đủ để đưa seasonal model vào phục vụ.
- [ ] IL02.3–IL02.4: chưa có feature engineering/regression, precompute hoặc cache theo snapshot. `/tools/forecast-cashflow` vẫn chiếu cashflow khai báo theo ngày; baseline ledger theo tháng là output riêng.
- [x] Bằng chứng đã ghi trước lần đổi mật độ seed: `tests/test_ledger_forecast.py` — 5 passed; `tests/test_ledger_tool_routes.py` — 2 passed; full suite 170 passed/7 skipped, Ruff sạch. Seed v2 tạo thêm nhiều row nhưng vẫn chỉ có 12 target tháng/profile; các số test lịch sử này không phải kết quả kiểm tra seed mới.

**Phụ thuộc:** Mock ledger 12 tháng và contract nguồn dữ liệu IL01. Baseline đọc một dải ledger có thứ tự trong một truy vấn để tạo các fold, thay vì gọi metric đơn lẻ 24 lần; output cùng dùng category và VND nguyên của ledger. Không chờ CSV/IL03 và không báo cáo như đã đo độ chính xác ngoài đời. **File triển khai:** `services/api/fintwin/ledger_forecast.py`, `tests/test_ledger_forecast.py`.

1. IL02.1 So sánh Last Value với Rolling Median hiện có; tiếp theo thử Seasonal Naive cùng thứ trong tuần ở grain ngày nếu pattern seed đủ ý nghĩa. Dùng chung cutoff/fold/horizon và giữ 3 fold cuối làm holdout. Với 12 tháng/profile và lag 3, chỉ có tối đa 9 target tháng; không coi số giao dịch tăng thành số mẫu forecast tháng tăng.
2. IL02.2 Nếu sản phẩm cần forecast người dùng nhìn thấy, hiệu chuẩn khoảng bất định trên holdout rồi mới xuất quantile. `p10/p90` heuristic hiện có không được gọi là coverage/uncertainty đã kiểm chứng; mọi kết quả phải kèm median, horizon, cutoff, basis và model/seed version.
3. IL02.3 Feature engineering tối thiểu nếu có đủ pattern: `day_of_week`, `is_weekend`, `day_of_month`/payday khi đã biết, lag/rolling median/std, `discretionary_ratio`, `income_volatility`. Mọi feature chỉ dùng giao dịch trước cutoff; tách train/test theo thời gian, không shuffle.
4. IL02.4 Nếu workload cần precompute/cache, key phải phản ánh scope và dữ liệu dùng thật: profile/session, cutoff, ledger/seed version, model version; thêm snapshot/version nếu feature dùng planned state. Không train/tính lại feature trong một turn realtime.

**Kiểm tra:** `uv run --frozen --extra dev python -m pytest -q tests/test_forecasting.py`; so Last Value/Rolling Median/Seasonal Naive trên temporal folds, báo MAE/WAPE/skill và quy định mẫu số bằng 0. **Đạt khi:** không có temporal leakage, basis/cutoff/seed/model version rõ, holdout không dùng để tune. Không đưa forecast tháng vào hội thoại cho tới khi uncertainty được đo/calibrated; synthetic p10/p90 hiện không chứng minh coverage. Cache/precompute là yêu cầu serving nếu workload/latency chứng minh cần, không phải điều kiện để gọi baseline model đã train.

## IL03 — CSV/OCR ingestion (hoãn; ngoài phạm vi mock)

Parser CSV/validator và unit tests còn trong repo từ một prototype cũ; route, UI và DB write path chưa được nối. Theo quyết định sản phẩm, không tiếp tục IL03, không upload CSV/OCR và không đưa parser vào mock seed hoặc pipeline. Giữ code cô lập để không nhầm nó với luồng hiện hành; chỉ mở lại nếu có yêu cầu sản phẩm mới.

## IL04 — Personalization tối thiểu (behavioral scoring)

**Tiến độ: versioned preference từ plan đã xác nhận đã nối optimizer; explicit preference controls/UI chưa có.**

- [x] Helper đọc lịch sử plan đã xác nhận và tính `priority_hint` xác định. Optimizer nhận hint ở pha mục tiêu mềm.
- [x] Route wiring `fetch_draft_history()` → `compute_priority_preference()` → optimizer đã được review; route dùng `.priority_hint` để giữ cùng phép tính, trả `preference` và lưu cùng object tại `scenario.assumptions.preference`.
- [x] Kiểm tra route, neutral pending/expired, replay receipt và pha mục tiêu hạn cứng trong `tests/test_personalization.py` và `tests/test_optimizer.py`. Kết quả lượt cuối xem [HANDOFF](../HANDOFF.md).
- [x] `compute_priority_preference()` trả version/source/count, hint và giải thích tổng/theo goal từ receipt + plan đã xác nhận; `compute_priority_hint()` giữ tương thích caller cũ. API test kiểm tra cold start, receipt-backed plan, invalid receipt, replay dedupe và hard-deadline allocation.
- Explicit preference controls/UI chưa có; preference hiện hành là suy ra từ quyết định plan đã được xác nhận, không yêu cầu schema mới.

**Phụ thuộc:** B06 (optimizer nhận trọng số goal), B07 (draft/plan lifecycle). **File dự kiến:** `services/api/fintwin/personalization.py`, `tests/test_personalization.py`.

1. IL04.1 Dùng một tập sự kiện committed có định nghĩa rõ (receipt/plan hoặc confirmed profile draft); pending/expired không phải signal preference. Dedup theo ID sự kiện đã xác nhận để replay không nhân đôi trọng số.
2. IL04.2 Tạo preference nhẹ có thể giải thích (goal/category/payment/budget flexibility); giữ default khi chưa có evidence, và cho phép explicit user preference/hard constraint ghi đè learned preference.
3. IL04.3 Test isolation/cold start/dedup và hai lịch sử committed khác nhau; kiểm tra thay đổi chỉ ảnh hưởng objective/tie-break, không vi phạm reserve, deadline hay integer VND validator.
4. IL04.4 Không đọc transcript thô; không ghi field tự do vào `audit_events`. Nếu cần lưu profile preference có version, cập nhật `docs/api-contract.md` và `db_schema.py` trước khi triển khai schema.

**Kiểm tra:** `uv run --frozen --extra dev python -m pytest -q tests/test_personalization.py`. **Đạt khi:** pending/expired không làm đổi preference; committed events tái lập/dedup/isolate theo session; optimizer không có hint vẫn tương thích ngược và mọi hard constraint qua kiểm tra số nguyên sau solve.

## IL05 — Optimization sâu hơn (chỉ khi có nhu cầu MIP thật)

**Trạng thái: ĐÃ ĐÁNH GIÁ, không cần triển khai.** Một phiên Codex CLI độc lập (29/11) đọc `optimizer.py`, bộ test của nó, và tài liệu này rồi kết luận: domain hiện tại (phân bổ vốn cho từng goal) không có lựa chọn rời rạc nào (không "chọn đúng một gói", không goal loại trừ nhau) mà LP liên tục chưa biểu diễn được — không viết code, không sửa file nào. Nếu một ràng buộc nguyên/nhị phân cụ thể xuất hiện sau này (ví dụ sản phẩm thêm tính năng "chọn một gói mua cố định"), đánh giá lại từ đầu theo đúng tiêu chí ở trên, không tự động coi đánh giá này là vĩnh viễn.

**Phụ thuộc:** B06, IL04 (nếu personalization cần optimizer chọn một gói rời rạc). **Không bắt đầu bước này nếu chưa xác định được một ràng buộc cụ thể mà LP liên tục hiện tại không biểu diễn được** — xem `docs/architecture-intelligence-layers.md` §7 lý do.

1. IL05.1 Viết rõ ràng buộc nguyên/nhị phân cần thêm (vd. "chọn đúng một trong N gói mua") thành một bài toán con, **không sửa** `_solve_lp()`/`optimize_goals()` hiện có.
2. IL05.2 Nếu xác nhận cần, dùng OR-Tools CP-SAT cho đúng bài toán con đó; `uv add ortools` qua lockfile (`uv.lock` không tự sửa tay).
3. IL05.3 Áp dụng đúng kỷ luật B06.2: làm tròn VND nguyên rồi tái xác minh bằng số nguyên trước khi trả kết quả — không tin solver cho số cuối.
4. IL05.4 Test: bài toán con có nghiệm nguyên đúng, và toàn bộ test B06 cũ vẫn xanh (không có regression trên phần LP liên tục).

**Kiểm tra:** `uv run --frozen --extra dev python -m pytest -q tests/test_optimizer.py tests/test_optimizer_mip.py`. **Đạt khi:** có bằng chứng cụ thể (ràng buộc nào, vì sao LP không đủ) được ghi vào HANDOFF trước khi đổi solver, không đổi "cho chắc" hay vì bản gốc liệt kê OR-Tools.

## Mốc bàn giao

| Hoàn thành | Gửi cho | Bằng chứng tối thiểu |
| --- | --- | --- |
| IL01 | IL02/IL04, AI (A03 nếu thêm tool mới) | Metric khớp tính tay trên fixture, SQL tham số hoá (không string-format input) |
| IL02 | Finance, AI (nếu lộ ra tool giọng nói) | So baseline trên cùng temporal folds, không leakage, basis/cutoff/version rõ; chỉ xuất interval khi đã calibrated; cache nếu workload chứng minh cần |
| IL03 | Hoãn theo quyết định sản phẩm | Không thuộc luồng mock; không có route/UI/import acceptance hiện tại |
| IL04 | Finance (nối vào optimizer) | Chỉ committed events ảnh hưởng preference; dedup/session isolation/cold-start; `optimize_goals()` giữ hard constraints và tương thích ngược |
| IL05 | Finance | Ràng buộc MIP cụ thể đã ghi lý do trước khi đổi solver; test B06 cũ vẫn xanh |

Mỗi bước hoàn thành ghi vào [HANDOFF](../HANDOFF.md): ID bước, file đổi, lệnh/kết quả thật, giới hạn còn lại (đặc biệt: fixture hay dữ liệu thật, NOT RUN nếu thiếu gì). Không nâng `docs/release-gates.md` từ bước nào ở đây — các gate G0–G6 đo một phạm vi khác (MVP giọng nói/workspace); nếu muốn các tầng này có gate riêng, đề xuất thêm gate mới ở đó trước, đừng tự gắn PASS vào gate sẵn có.
