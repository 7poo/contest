# Kiến trúc bảy tầng của FinTwin Live

Đây là bản đối chiếu kỹ thuật L1–L7 với code và [API contract](api-contract.md). Kiến trúc sản phẩm, workflow mục tiêu và thứ tự ghép demo nằm ở [kiến trúc hệ thống](architecture.md).

Theo dõi mốc triển khai ở [checklist Intelligence](release-plan-intelligence.md), điều kiện phát hành ở [release gates](release-gates.md) và bằng chứng kiểm tra ở [HANDOFF](../HANDOFF.md).

## 1. Bảy tầng và trạng thái hôm nay

| # | Tầng | Vai trò | Trạng thái | Ở đâu trong repo |
| --- | --- | --- | --- | --- |
| L1 | Data Ingestion & Integration | Chuẩn hóa đầu vào và giữ provenance | **Seed tái lập theo phiên.** Bốn profile classic có 365 ngày lịch sử và 3–5 giao dịch/ngày; CSV/OCR không nằm trong demo. Chưa có bảng template dùng chung. | `seed.py`, `db_schema.py` |
| L2 | Financial Data Platform | Quản lý trạng thái nghiệp vụ và analytical model | **Mock ledger classic/expanded.** Phiên expanded có tài khoản, cặp chuyển, hoàn tiền, phải thu và bill sidecar. CTE mart vẫn là logic đọc; PostgreSQL có DWH vật lý. Workflow state và bill draft/confirm lần lượt ở 0007/0008. | `db_schema.py`, migrations `0002`–`0008`, `seed.py`, `ledger.py`, `agent/workflows.py` |
| L3 | Financial Semantic Layer | Entity, dimension, measure và metric có định nghĩa nghiệp vụ dùng chung | **Bốn metric, hai nguồn, hai version savings rate.** Chi tiêu ledger hỗ trợ tổng hợp theo ngày hoặc danh mục; bill sidecar làm giảm actual expense nhưng không giảm gross cash outflow. | `semantic/registry.py`, `semantic/metrics.yaml`, `app.py` (IL01) |
| L4 | Predictive Intelligence | Baseline forecast và kiểm định theo thời gian | Trung vị tháng với walk-forward/holdout, artifact có cutoff/basis/seed/model provenance. Feature pipeline, cache và model ML vẫn mở. | `forecasting.py`, `ledger_forecast.py`, `semantic/daily_baselines.py` |
| L5 | Financial Profile & Preferences | Hồ sơ có nguồn và ưu tiên đã xác nhận | **Preference versioned từ plan receipts.** Reader chỉ nhận committed draft+plan+receipt cùng session; explicit preference controls/UI chưa có. | `personalization.py`, `optimizer.py`, `app.py` (IL04) |
| L6 | Financial Decision Intelligence | Mô phỏng, tối ưu và kiểm tra reserve | Lõi VND nguyên, optimizer LP hai pha và kiểm stress synthetic. Tạo draft tối ưu phải kiểm lại phân bổ trên planned và stress. | `finance.py`, `optimizer.py`, `forecast_risk.py`, `app.py` |
| L7 | Agent & Workflow Orchestration | Hội thoại nhiều lượt theo nhiệm vụ | Text planning workflow đã có revision/CAS, stale guard và browser E2E tới receipt/reload. Tool read dùng bearer; mic hiện fallback text. Voice/provider/HTTPS vẫn mở. | `agent/`, `app.py`, `events.py`, `services/web/` |

Các tầng là trách nhiệm logic cùng chạy trong backend API. L3 và L4 đọc trạng thái L2. L5 đưa hint vào L6. L6 dùng planned và stress để kiểm tra quyết định. L7 gọi tool đã được xác thực và nhận kết quả để giải thích hoặc hiển thị.

## 2. Sơ đồ phụ thuộc trong code hiện tại

Xem [luồng demo hoạch định nhiều lượt](architecture.md#4-luồng-demo-chính--hoạch-định-tài-chính-nhiều-lượt) để theo dõi cách các tầng phối hợp trong kiến trúc mục tiêu.

```mermaid
flowchart TB
  L7["L7 — Realtime Agent & Experience (text-only local slice; provider chưa có)"]
  L6["L6 — Simulation & Optimization\nfinance.py + optimizer.py (ĐÃ CÓ, MVP)"]
  L5["L5 — Personalization (helper + optimizer wiring có)"]
  L4["L4 — Predictive Intelligence (synthetic monthly ledger baseline)"]
  L3["L3 — Financial Semantic Layer (module + route có)"]
  L2["L2 — Financial Ledger & Digital Twin\nsnapshot + mock ledger 12 tháng (ĐÃ CÓ)"]
  L1["L1 — Mock seed generator (DB; không dùng CSV)"]

  L1 --> L2
  L2 --> L3
  L2 --> L4
  L2 --> L6
  L2 --> L7
  L5 --> L6
  L6 --> L7

  L4 -->|"Baseline synthetic cho stress"| L6
  L3 -->|"metric chi tiêu theo tháng"| L7
```

Mũi tên thể hiện luồng dùng dữ liệu giữa các lớp. L7 gọi tool typed với session/snapshot do server xác thực. Text gateway dùng L3 cho câu hỏi chi tiêu ledger theo tháng. Forecast tháng ở registry nội bộ có provenance, còn việc sử dụng trong hội thoại theo điều kiện L4.

## 3. L1 — Mock seed và kiểm tra chất lượng dữ liệu

Quy trình hiện tại chỉ sinh bộ dữ liệu tổng hợp cố định trong `seed.py`. Không upload CSV, không OCR, không kết nối ngân hàng, không nhập giao dịch thật. Module parser CSV cũ vẫn nằm trong repo nhưng chưa được gọi bởi route/UI và không thuộc kế hoạch mock hiện tại.

- Seed tạo profile, cashflow dự kiến, goals, manifest và ledger 12 tháng trong cùng transaction.
- L2 constraints kiểm tra số tiền VND nguyên dương, direction/category, session/dataset ownership và row key ổn định.
- Đối soát số dư mở đầu + thu − chi với snapshot gốc là quality gate của mỗi fixture.
- Nếu parser CSV được yêu cầu lại sau này, phải coi đó là một phạm vi sản phẩm mới; dữ liệu đầu vào không tin cậy và mọi ghi vẫn phải qua validate cùng draft → xác nhận UI → transaction → receipt.

Seed `demo-ledger-v2` tạo 3–5 giao dịch tổng mỗi ngày (kể cả ngày nhận thu nhập): `standard` 1.440 dòng, `steady_salary` 1.467, `variable_income` 1.475, `tight_budget` 1.456. Đây là generator tổng hợp có định mức tháng, không phải log hành vi người thật: thu nhập lương được đặt theo tháng; một số hóa đơn giữ ngày cố định; food/transport/lifestyle được tách thành giao dịch ngày để đạt mật độ. Chưa mô hình hóa quy luật cuối tuần, mùa vụ, hoàn tiền hay bất thường như các ví dụ mục tiêu trong PDF.

### Grain giao dịch và hợp đồng canonical

**Grain hiện tại:** một row `ledger_transactions` là một giao dịch mock tổng hợp. Khóa lặp là `(dataset_id, row_key)`; mỗi row thuộc đúng session/dataset. Các trường hiện có: `transaction_date`, `amount_vnd` nguyên dương, `direction` chỉ gồm `income`/`expense`, `category` chuẩn hóa và `label` tổng hợp. `basis` và `seed_version` nằm ở manifest `demo_datasets`, không lặp trên từng row.

| Trường trong PDF v1.1 | Trạng thái trong repo | Ý nghĩa khi mở rộng |
| --- | --- | --- |
| `transaction_id` / `profile_id` | Có row `id`; scope hiện dùng `session_id` + `dataset_id`, không có profile ID riêng trên từng giao dịch | Giữ source key và lineage; không biến profile mock thành danh tính thật. |
| `transaction_date`, `amount_vnd`, `category` | Có; VND nguyên, category code bị giới hạn ở DB | Giữ `Asia/Ho_Chi_Minh` cho ngày nghiệp vụ và enum danh mục có version. |
| `direction` | Có, chỉ `income` hoặc `expense` | Là chiều dòng tiền; không dùng làm loại nghiệp vụ. |
| `transaction_type` | Hai bảng semantics chứa loại classic và expanded. Ledger cũ suy loại từ direction/category. `0005_ledger_links` thêm cặp chuyển, hoàn tiền và phải thu. | Mở rộng thêm nghiệp vụ tài khoản thật theo policy khi có nguồn. |
| `source`, `description` | **Chưa có**; `label` là nhãn fixture, không phải merchant hay ghi chú | Nguồn/diễn giải phải được validate và có chính sách PII; dataset hiện chỉ có `basis` ở manifest. |
| Account / from-to account | **Chưa có** | Chỉ thêm khi account scope và quy tắc transfer được chốt. |

Phiên expanded tính tiền mặt và tiêu dùng theo hai quy tắc. Cặp chuyển có tác động trái dấu trên từng tài khoản và triệt tiêu ở cấp phiên. Hoàn tiền giảm chi tiêu ở kỳ ghi nhận. Chi hộ và thu hồi làm đổi tiền mặt và số phải thu. Các bảng liên kết khóa theo dataset và row key.

Migration `0003_ledger_semantics` tạo bảng mới mà không sửa dòng ledger cũ. Giao dịch và loại nghiệp vụ được ghi trong cùng transaction khi mở phiên demo mới. Reader nội bộ dùng `canonical_transaction_type_expression()` với LEFT JOIN theo transaction ID. API lịch sử vẫn mô tả các trường của giao dịch nguồn.

### Mart giao dịch và mô hình phân tích mục tiêu

L2 giữ ba trạng thái riêng. Actual synthetic nằm trong `ledger_transactions` và được đối soát với snapshot gốc. Planned lấy các khoản định kỳ và goals từ snapshot hiện hành. Scenario gắn snapshot và horizon để so các giả định trên cùng dữ liệu. Khi người dùng xác nhận phương án, backend lưu plan và receipt. Lịch sử giao dịch mock tiếp tục phản ánh dataset đã seed.

`semantic/transaction_mart.py` tạo mart logic trong câu truy vấn bằng SQLAlchemy CTE. `fact_transaction` giữ một dòng mỗi giao dịch nguồn theo session, gồm ID, ngày, category, dataset, chiều, loại nghiệp vụ, số tiền và dòng tiền theo dấu. `dim_date`, `dim_category`, `dim_profile` nối theo ngày, category và dataset key. Profile dimension mang archetype, basis và seed version. Ledger nguồn vẫn giữ vai trò đối soát.

PostgreSQL migration `0006_dwh_star_schema` materializes the same logical grain as `dwh.fact_transaction`: **one cash-movement leg from `ledger_transactions`**. An internal transfer therefore has two fact rows (one outgoing and one incoming), and `cash_movement_vnd` is gross direction-signed cash, not personal `actual_expense`. `dwh.refresh()` rebuilds all sessions manually; it resets surrogate dataset/account keys, so every consumer must filter `dwh.dim_dataset.session_id` and must not persist those surrogate keys as business IDs. The date dimension stores calendar `year` and `iso_week` but no `iso_year`; do not group ISO weeks by calendar year at the year boundary.

Migration `0008_structured_bill_split` keeps bill allocations in a one-row-per-committed-source sidecar (`ledger_bill_splits`) with nested participant/item JSON. It must not fan out that JSON into `fact_transaction`. For semantic personal expense, join the sidecar one-to-one and subtract `receivable_vnd` from the source expense; gross `cash_outflow` remains the original source amount. The database checks the sidecar scalar reconciliation, while source-total and allocation JSON reconciliation remain service-level invariants enforced by the typed route/tests.

Để tránh trộn hạt dữ liệu, mỗi mart/fact cần có grain riêng:

| Fact mục tiêu | Grain đề xuất | Measures / quy tắc |
| --- | --- | --- |
| `fact_transaction` | Một sự kiện giao dịch canonical của một dataset/source | Mart logic giữ `amount_vnd`, direction và transaction type. Nếu cần số dư nhiều tài khoản, xác định account-leg và transfer key riêng. |
| `fact_balance_snapshot` | Một profile tại một `snapshot_id`/ngày chụp | Balance là semi-additive: có thể cộng qua profile cùng thời điểm khi đúng phạm vi, không cộng các snapshot qua thời gian. Net worth chỉ tính khi có đủ assets/liabilities, không suy ra từ cash balance hiện có. |
| `fact_planned_cashflow` | Một occurrence của một khoản dự kiến tại ngày đến hạn | Không trộn với giao dịch actual; recurrence cần được bung theo ngày hiệu lực. |
| Scenario / goal progress | Một scenario theo snapshot+horizon, hoặc một goal tại một snapshot | Giữ grain riêng; không join thẳng nhiều fact 1-nhiều nếu chưa có quy tắc chống fanout. |

Mart logic dùng khóa tự nhiên từ nguồn hiện có. Mở rộng `dim_transaction_type` và `dim_account` khi có thêm loại nghiệp vụ và tài khoản. Khi cần bảng vật lý, chốt surrogate key và lịch sử thuộc tính theo nhu cầu truy vấn.

**Load và reconciliation nếu dựng mart:** đọc ledger ở dataset/seed version xác định, giữ row key nguồn để rerun idempotent; không ghi ngược từ mart vào ledger. Reconcile exact integer VND và row counts theo profile/ngày/tháng/category; kiểm soát opening balance + inflow − outflow = closing snapshot cho scope dữ liệu đang dùng, đồng thời test duplicate/orphan/fanout. Dataset synthetic hiện bất biến nên chưa cần watermark/correction pipeline; nếu thêm source thật phải định nghĩa late/corrected transaction, backfill và retention trước. Chưa chọn dbt, Cube hay warehouse riêng; ưu tiên SQLAlchemy/SQLite/PostgreSQL hiện hữu cho đến khi workload có nhu cầu đo được.

## 4. L3 — Financial Semantic Layer (module nội bộ đã có)

`POST /tools/query-metric` dùng `semantic/registry.py` và `semantic/metrics.yaml`. Nguồn planned đọc cashflow khai báo, với category khớp nhãn. Nguồn ledger đọc giao dịch synthetic theo session, với category chuẩn hóa. Bốn metric hiện hành là `net_cashflow`, `actual_expense`, `cash_outflow` và `savings_rate`. Chi tiêu ledger hỗ trợ `group_by` theo ngày hoặc category. Khi source có bill allocation sidecar, `actual_expense` giữ payer share bằng cách trừ `receivable_vnd` một lần; `cash_outflow` vẫn giữ gross cash movement. Các nhóm và kết quả scalar dùng chung bộ lọc ngày, hướng và category.

Ý tưởng gốc: định nghĩa sẵn entity/dimension/measure/metric, cho phép "truy vấn theo ngữ nghĩa" thay vì để model tự viết SQL — tương tự cách tiếp cận của dbt MetricFlow.

Điểm cần làm rõ cho repo này, để không chồng lấn với ranh giới AI đã chốt ở `docs/release-plan-ai.md`:

- **Semantic Layer không phải SQL tool cho model.** Model chưa được kết nối trong repo; khi mở tool metric cho agent, chỉ expose metric/dimension/filter đã allowlist và typed, còn registry giữ validate + SQL bind values phía server. Không nhận tên bảng, SQL hay dimension tự do.
- Hiện trạng là YAML + Python registry trên SQLAlchemy Core. `source="planned"` là mặc định giữ tương thích; nó lọc category theo nhãn text. `source="ledger"` lọc theo category code. Công thức/period/source được validate trước truy vấn và database scope lấy từ bearer/session.
- Hiện `savings_rate` được tính là `1 - expense/income`, clamp trong `[0,1]`, và trả `0.0` nếu kỳ không có income. PDF v1.1 đề xuất mẫu số 0 là `null`/không xác định. Đây là khác biệt nghiệp vụ, cần chốt contract/version và test trước khi thay đổi; không được âm thầm coi `0` là tỷ lệ tiết kiệm thật.
- Không cần dbt/Cube hay warehouse mới để duy trì MVP. Nếu dựng star schema downstream, semantic metrics phải map một lần lên fact/dim đã reconcile thay vì lặp công thức trong từng tool.

#### Metric catalog: hiện trạng và hợp đồng mục tiêu

| Metric | Hiện trạng trong repo | Định nghĩa cần khóa trước khi mở rộng |
| --- | --- | --- |
| `net_cashflow` | Đang có; tổng thu trừ chi theo source và period | Phân biệt net cash movement với net income/expense; nêu rõ account/profile scope và transfer treatment. |
| `actual_expense` | Nguồn ledger tính chi tiêu tiêu dùng trừ hoàn tiền theo kỳ ghi nhận. Chuyển, trả gốc, chi hộ và thu hồi phải thu không tính vào chi tiêu. Với source có `ledger_bill_splits`, trừ phần `receivable_vnd` một lần để giữ payer share; không đổi `cash_outflow`. | Contract theo phiên bản metric nằm trong kế hoạch L3.3 và bill sidecar tại `docs/api-contract.md`. |
| `savings_rate` | Đang có; mẫu số 0 hiện trả 0, clamp 0..1 | PDF đề xuất `(income - expense) / income`, null khi mẫu số 0; cần chốt thêm có cho phép tỷ lệ âm trước khi đổi contract. |
| `total_income` | Chưa có metric riêng | Chốt category/type được tính là income và source planned hay actual. |
| `cash_inflow` / `cash_outflow` | Có trong tổng hợp tháng của `/ledger/history` expanded. | Catalog `query-metric` và version cho các metric mới nằm ở kế hoạch L3.3. |
| `expense_growth` | Chưa có | Chốt kỳ so sánh, mẫu số khi kỳ gốc bằng 0 và cách xử lý kỳ thiếu. |
| `emergency_runway` | Chưa có | Reserve chia cho chi phí thiết yếu tháng; cần quy tắc cho mẫu số 0 và nguồn planned/actual. |
| `goal_progress` | Chưa có metric registry | `funded / target` theo `snapshot_id`; đây là tỷ lệ theo snapshot, không cộng qua thời gian. |
| `safe_to_spend` | Có backend finance tool riêng | Dùng công cụ tài chính hiện tại làm nguồn; không viết lại phép tính độc lập trong semantic registry. |

Trong mọi tỷ lệ, tổng hợp tử và mẫu trước khi chia. Balance/progress cần grain snapshot rõ ràng. API hiện nhóm chi tiêu ledger theo một dimension mỗi lần. Shape và giới hạn nhóm nằm trong [API contract](api-contract.md).
- **Đề xuất owner:** Finance (mở rộng từ `finance.py`), vì đây là lớp tính toán/công thức, không phải routing hay auth.

## 5. L4 — Predictive Intelligence (prototype tổng hợp) — phân biệt với cái đã có

Dễ nhầm nhất: `finance.cashflow()` chiếu số dư tương lai bằng cộng dồn xác định từ `CashItem` đã khai báo. `/tools/forecast-cashflow` dùng kết quả đó làm median và thêm p10/p90 tổng hợp. `/tools/forecast-ledger` là baseline thống kê riêng: trung vị thu/chi 3 tháng lịch sử gần nhất và backtest theo thứ tự thời gian. Cả hai mang nhãn synthetic; baseline ledger chưa có khoảng bất định được hiệu chuẩn để hiển thị trực tiếp cho người dùng.

| | Đã có (`finance.cashflow`) | Đề xuất mới (L4) |
| --- | --- | --- |
| Input | Danh sách `CashItem` trong snapshot (recurrence) | Ledger giao dịch synthetic cố định từ seed ở L1/L2 |
| Phép tính | Cộng dồn số học, xác định (deterministic) | Baseline theo mùa vụ, hồi quy, hoặc LightGBM nếu đủ dữ liệu |
| Kết quả | Một con số chính xác mỗi ngày | Một khoảng (median + quantile bất định) |
| Ai được tin số cuối | Server, luôn | Vẫn server — nhưng là một **ước lượng**, phải hiển thị kèm khoảng bất định, không bao giờ trình bày như số đã xác nhận |

Demo hiện có ledger synthetic 12 tháng và baseline/backtest đọc trực tiếp ledger đó. `forecast_cashflow()` vẫn dùng `cashflow_items` vì nó là projection theo ngày. Baseline ledger dùng cho QA/pipeline; MAE trên dữ liệu giả không được báo cáo như độ chính xác trên dữ liệu thật. Luồng mock không dùng CSV hay dữ liệu người dùng thật.

`evaluate_ledger_baselines()` dùng cùng bộ fold với rolling median đang phục vụ và đối chiếu Last Value theo tháng. Hàm internal trả MAE, WAPE, skill cho toàn bộ folds và riêng holdout. WAPE và skill trả `None` khi mẫu số tương ứng bằng 0. Kết quả đánh giá synthetic được ghi ở [mock data](mock-data.md).

`evaluate_daily_expense_baselines()` dựng tổng chi từng ngày từ ledger canonical, điền 0 cho ngày không có dòng chi, và so dự báo một ngày tới bằng giá trị hôm trước hoặc cùng thứ tuần trước. Hai phương pháp dùng 28 ngày holdout giống nhau. Mọi đầu vào lag đã xảy ra trước ngày mục tiêu. Báo cáo giữ cutoff trước holdout, provenance và seed version.

**Giới hạn mẫu:** 1.440–1.475 giao dịch/profile/năm không tương đương cùng số lượng mẫu forecast. Baseline tháng có 12 điểm tháng; với cửa sổ trễ 3 tháng chỉ có tối đa 9 target tháng để walk-forward, nên không đủ dữ liệu để fit một model tháng riêng cho mỗi profile. Seed 3–5 giao dịch/ngày hiện chưa gắn pattern cuối tuần/mùa vụ, vì vậy trước khi dùng feature ngày phải đánh giá liệu pattern đó có ý nghĩa hay chỉ là chi tiết ngẫu nhiên của generator.

Theo PDF v1.1, thứ tự đánh giá tiếp theo nên là Last Value → Rolling Median hiện có → Seasonal Naive (cùng thứ trong tuần nếu dùng chuỗi ngày) trên cùng cutoff/horizon/fold. Chỉ thử Ridge khi feature có thể tính hoàn toàn từ dữ liệu trước cutoff; báo cáo MAE, WAPE và skill so với baseline, quy định trường hợp mẫu số bằng 0, và giữ ba fold cuối làm holdout không dùng để tune. Fit/evaluation offline; inference chỉ đọc artifact/cache theo profile, cutoff, model version và ledger version. Chưa có training dataset, feature builder, artifact hay cache nào trong code.

- L6 dùng baseline ledger làm đầu vào cho stress kiểm reserve. Điều kiện công bố forecast trong hội thoại vẫn gồm cutoff, xuất xứ và bất định đã kiểm định. Tính toán dự báo và huấn luyện mô hình không nằm trên đường audio.
- **Đề xuất owner:** Finance.

## 6. L5 — Personalization (helper + optimizer wiring đã có; còn gap so với PDF)

Route `POST /tools/optimize-goals` truyền `priority_hint` từ `personalization.py` vào optimizer. Tiêu chí kiểm tra gồm cold start, session scope, replay, reserve và VND nguyên. Bằng chứng theo từng lượt nằm trong [HANDOFF](../HANDOFF.md).

Reader lấy plan/restore đã commit, nối `drafts` với `plans` theo session và draft ID. Pending và expired trung lập. Bộ tính hint loại bản lặp theo draft/plan ID. Replay trả receipt cũ và chỉ có một plan. Restore được xác nhận với draft và plan mới là một lựa chọn riêng. Khi chưa có goal được quan sát trong plan tối ưu đã xác nhận, hint rỗng.

Optimizer dùng hint ở pha phân bổ cho mục tiêu mềm. Pha mục tiêu có hạn cứng giải với mức ưu tiên đã khai báo. Điều này giữ cho mục tiêu hạn cứng có trọng số dương ngay cả khi lịch sử xác nhận tạo hint âm tối đa.

Vòng lặp mục tiêu: sự kiện người dùng xác nhận → dedup/đọc theo session → preference có nguồn và version → L6 dùng như trọng số tham khảo; explicit preference và hard constraints được ưu tiên. Không suy diễn sở thích chỉ từ mức chi cao hoặc một draft chưa commit.

- PDF đề xuất weighted update/EMA cho category, goal, budget flexibility, payment và risk preference. Bước tiếp theo là chốt preference có nguồn, version và số xác nhận để giải thích.
- Chưa có category/merchant preference, flexibility score, user-confirmed risk profile hay explicit override store. Không cần Reinforcement Learning với lượng sự kiện hiện tại.
- **Ranh giới bắt buộc, không khác gì các layer khác:** điểm ưu tiên cá nhân hoá là **input cho** `optimizer.py` (vd. trọng số goal), không bao giờ là **output** quyết định tiền cuối — `optimizer.py` vẫn luôn tái xác minh bằng số nguyên sau khi solver trả (B06.2), bất kể trọng số đến từ đâu.
- Không ghi bất cứ gì vào `audit_events` ngoài allowlist đã có (`draft_id`, `scenario_id`, `scenario_kind`, `plan_id`, `previous_plan_id`, `reason`) — một "hồ sơ hành vi" chi tiết hơn phải sống ở bảng riêng, không lách qua audit log.
- **Đề xuất owner:** Finance.

## 7. L6 — Simulation & Optimization (đã có, MVP) — không viết lại, chỉ làm sâu hơn

`finance.simulate_purchase` và `compare_options` mô phỏng theo snapshot. `optimizer.py` giải LP hai pha bằng SciPy/HiGHS, làm tròn VND nguyên rồi kiểm lại các ràng buộc. Kết quả so sánh cần cùng snapshot và horizon.

`forecast_risk.compare_monthly_forecast_risk()` chạy nội bộ để đo mức dư hoặc thiếu so với reserve. Công cụ giữ các khoản planned ngoài tháng, thay các khoản trong đúng tháng bằng tổng chi vào ngày đầu tháng và tổng thu vào ngày cuối tháng, rồi gọi `safe_to_spend()` cho cả hai trường hợp. Kết quả có snapshot, kỳ, nguồn và giả định ngày. Nếu tháng dự báo không nằm trọn sau ngày snapshot và trong horizon, công cụ trả lỗi. Route chọn tháng trọn vẹn đầu tiên sau snapshot, mang baseline synthetic của tháng điển hình sang kỳ đó. Draft tối ưu kiểm lại phân bổ trên planned và stress trước khi ghi.

Tool mua hàng và tool tối ưu dùng cùng snapshot khi so sánh. Optimizer phân bổ theo planned, dùng hint ở pha mục tiêu mềm và có thể trả thêm kiểm tra stress. Route tạo draft kiểm tra phân bổ cuối cùng trên cả hai dòng tiền. Scenario chỉ ghi giả định và kết quả tính toán.

- Bản gốc đề xuất Google OR-Tools (LP/MIP). `optimizer.py` hiện dùng SciPy `linprog` cho bài toán **liên tục** (tỉ lệ cấp vốn `y_g ∈ [0,1]`) và đã được kiểm tay bắt một lỗi scaling thật (xem `codemap.md`, B06). Chỉ chuyển sang OR-Tools/MIP **nếu** có một ràng buộc thật sự cần biến **nguyên/nhị phân** (vd. "chọn đúng một trong N phương án", "có mua hay không — có/không") mà LP liên tục không biểu diễn được — không đổi solver chỉ vì bản gốc liệt kê OR-Tools; đây đúng tinh thần "không thiết kế cho giả thuyết tương lai" khi solver hiện tại đã có test + một lỗi thật đã bắt được.
- Nếu một nhu cầu MIP thật xuất hiện (vd. L5 Personalization muốn optimizer chọn *một* gói phương án rời rạc), thêm nó như một **bài toán con riêng**, gọi OR-Tools CP-SAT, không thay thế `_solve_lp()` đang chạy đúng cho phần liên tục.
- **Đề xuất owner:** Finance (đã là owner `optimizer.py`/`finance.py` theo `AGENTS.md`).

## 8. L7 — Agent & Interaction (text-only, realtime còn là mục tiêu)

Text gateway hiện hỗ trợ summary, purchase, plan draft, hỏi tổng chi tiêu lịch sử và planning nhiều lượt. Planning state giữ goal/date/forecast/scenario/draft theo session trong `agent_workflows`; revision/CAS và snapshot guard làm preview cũ trả 409. Backend xác thực bearer và kiểm tra snapshot trước khi gọi tool. Registry đọc nội bộ có hồ sơ tóm tắt, metric và forecast synthetic có provenance. Context cho provider sau này lấy kết quả gọn từ các tool này và giữ ledger đầy đủ ở backend.

Capability registry trong PDF là **đề xuất**, không phải danh sách đã nối: đọc profile/state, query metric, forecast, preferences, simulation/optimization/risk và create draft. Phân quyền mục tiêu là read/compute/draft; commit chỉ qua xác nhận UI và transaction server. Không tạo `confirm` tool cho model. Mọi event workspace phải gắn session/turn/snapshot/request version và chỉ render component allowlist; voice interruption không tự hủy một tool đã chạy.

Khi triển khai A03/A04, thêm tool mới theo schema cố định vào `docs/api-contract.md` trước khi chia việc; đảm bảo tool read/forecast lấy session từ bearer, trả basis/cutoff/version, có timeout/error có cấu trúc, và không nhận SQL, URL, session ID hoặc lệnh commit từ model. Xem `docs/release-plan-ai.md` và contract v0.6; không đánh dấu toàn bộ L7 đã xong.

## 9. Việc gì KHÔNG đổi

Toàn bộ bất biến ở `AGENTS.md` ("Non-negotiable invariants") áp dụng y nguyên cho bảy tầng này, không có ngoại lệ cho "đây là ML/forecast nên khác":

| Yêu cầu xuyên tầng theo PDF v1.1 | Cơ chế đã có / trạng thái |
| --- | --- |
| Data quality và lineage | Pydantic/SQL checks, row key và `seed_version`/`basis` trên manifest; chưa có DQ report/freshness service hoặc source adapters. |
| Financial integrity và reproducibility | VND nguyên, seed xác định, snapshot và opening + income − expense reconcile; forecast gắn `basis`/seed version; model artifact/version chưa có vì chưa fit model. |
| Security và isolation | Bearer → session scope, typed allowlist, provider key không vào browser/repo; không đưa toàn ledger vào prompt. |
| Observability và performance | Chưa có SLO/latency benchmark, freshness/row rejection dashboard hay cache forecast; không tuyên bố các mục tiêu này đạt. |
| Explainability và human control | Metric/forecast có nguồn; optimizer có ràng buộc; mọi ghi plan/profile vẫn draft → xác nhận UI → idempotent commit → receipt. |

- Một con số dự báo (L4), một điểm ưu tiên cá nhân hoá (L5), hay một gợi ý tối ưu (L6) đều chỉ là **input cho một draft** — không bao giờ tự commit, không bao giờ bỏ qua bước xác nhận UI rõ ràng.
- LLM (L7) không bao giờ tự tính tiền cuối hay tự chọn session ID, kể cả khi có Semantic Layer/Predictive Engine đứng sau hỗ trợ nó.
- Mock seed từ L1 được validate tại backend; CSV/OCR/giọng nói chưa thuộc luồng hiện tại. Nếu mở lại ingestion về sau, đầu vào vẫn phải được coi là không tin cậy và validate ở biên server.
- `docs/codemap.md` chỉ được cập nhật khi **code thật tồn tại** — tài liệu này (roadmap) không phải lý do để thêm mục vào `codemap.md` trước khi có code.

## 10. Việc tiếp theo

PDF v1.1 định vị sản phẩm theo: descriptive (L2/L3), diagnostic (L3/L7), predictive (L4), prescriptive (L5/L6), agentic execution (L7/L2). Đây là cách nhóm use case, không phải trạng thái đạt. Luồng ví dụ laptop 30 triệu/6 tháng trong PDF chỉ là scenario minh họa; trước khi gọi là tích hợp end-to-end, cần chứng minh cùng session/snapshot rằng metric → forecast → preference → optimize → validation → draft đi xuyên các capability và số trong UI lấy đúng tool result. Chia hóa đơn/đọc ảnh cũng là use case mục tiêu, được minh họa bằng tài khoản và khoản phải thu mock. UI chia hóa đơn, OCR và kết nối thanh toán thuộc phạm vi tính năng tiếp theo.

Các bước triển khai cụ thể (file dự kiến, thứ tự phụ thuộc, tiêu chí đạt) nằm ở `docs/release-plan-intelligence.md` — tài liệu này chỉ trả lời "tầng nào, ở đâu, ai sở hữu, cái gì không được đổi"; không lặp lại kế hoạch từng bước ở đây để tránh hai nguồn có thể lệch nhau.
