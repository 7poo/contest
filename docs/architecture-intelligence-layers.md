# FinTwin Live — Realtime Personal Financial Agent

FinTwin Live hướng tới workspace tài chính đa phương thức. MVP của cuộc thi tập trung vào phân tích và hoạch định qua hội thoại trên dữ liệu giả lập. Backend sở hữu kết quả tính, kiểm tra ràng buộc và ghi dữ liệu sau xác nhận UI. [Kiến trúc đang chạy](architecture.md) · [API contract](api-contract.md)

| Tầng | Phần MVP hiện có | Phần thiết kế mở rộng bên dưới |
| --- | --- | --- |
| L1 · **Hoàn tất MVP** | Backend tạo bốn bộ dữ liệu tài chính giả lập, xác định và gắn với phiên | Vision/OCR và import là ngoài phạm vi; không cần thêm ingest để chốt L1 |
| L2 · **Hoàn tất MVP** | Schema, snapshot, ledger, lưu trạng thái demo theo phiên và migration hiện có | Backup/restore và kiểm đối soát DWH không phải điều kiện hoàn thành demo |
| L3 | Semantic graph, đếm và liệt kê giao dịch, năm chỉ số ledger, bộ lọc kỳ/loại thu chi/danh mục theo phép truy vấn | Thêm chỉ số khi có câu hỏi demo cần đến |
| L4 | Trung vị ba tháng và backtest; theo dõi chi tiêu cá nhân và dùng tổng tiền thực ra để stress | Phân loại, phát hiện bất thường và cache |
| L5 | Bốn hồ sơ người giả lập có dữ liệu riêng; chọn nhân vật khi tạo phiên; planning đọc snapshot, goal, reserve và ưu tiên/receipt | Học thói quen dài hạn và hồ sơ bền vững là ngoài phạm vi |
| L6 | Mô phỏng, goal planning và chia bill theo món cho nhóm bốn người giả lập; preview/confirm/receipt | Chuyển tiền thật, tài khoản chung và thanh toán liên người không thuộc demo |
| L7 | Workflow hội thoại, event allowlist, text fallback và WebRTC chép lời có cấu hình runtime | Hội thoại speech-to-speech tự nhiên và workspace đa phương thức |

Các schema, tên tool và sơ đồ mở rộng là thiết kế để tham khảo. Phạm vi triển khai và điều kiện nghiệm thu theo [checklist MVP](release-plan-intelligence.md).

## 1. Bài toán và tính năng chính

Người dùng thường không duy trì được thói quen ghi chép tài chính vì nhập liệu thủ công tốn thời gian. Các công cụ theo dõi chi tiêu cũng thường tách biệt với việc lập mục tiêu và đánh giá tác động của quyết định trong tương lai.

FinTwin Live hướng tới một vòng lặp thống nhất: **thu thập → hiểu tài chính → dự báo → đề xuất → xác nhận → cập nhật**.

| Tính năng | Trải nghiệm người dùng | Kết quả |
| --- | --- | --- |
| Conversational Analytics | Hỏi bằng giọng nói về chi tiêu, thu nhập, ngân sách, so sánh các kỳ | Chỉ số, bảng và biểu đồ cập nhật theo hội thoại |
| Bill Splitting | Tải ảnh hóa đơn, khai báo người tham gia và cách chia từng món | Bảng phân bổ, bill riêng và yêu cầu hoàn tiền có thể chia sẻ |
| Daily Reconciliation | Cung cấp giao dịch còn thiếu hoặc giải thích giao dịch chưa rõ | Sổ giao dịch được phân loại, đối soát và cập nhật |
| Financial Profiling | Agent tổng hợp lịch sử và hỏi thêm những thông tin quan trọng chưa có | Hồ sơ tài chính cá nhân có nguồn dữ liệu rõ ràng |
| Goal-based Planning | Đặt mục tiêu, thời hạn, ưu tiên và giới hạn qua hội thoại | Kế hoạch tích lũy và phân bổ ngân sách cá nhân hóa |
| What-if Simulation | Thử thay đổi giá mua, thu nhập, chi tiêu hoặc thời hạn mục tiêu | So sánh tác động giữa các kịch bản, không sửa dữ liệu thực tế |

Luồng demo chính là **hoạch định tài chính qua hội thoại**. Chia hóa đơn có cấu trúc và đối soát thu/chi lịch sử chạy trên workspace. Bảng trên mô tả trải nghiệm mục tiêu dài hơn của từng tính năng.

## 2. Kiến trúc tổng thể

Hệ thống sử dụng **Modular Monolith**: một backend FastAPI gồm các module nghiệp vụ độc lập về trách nhiệm, một frontend React và một database. Bảy tầng dưới đây là phân tầng logic, không phải bảy microservice, cũng không yêu cầu mọi request đi qua tất cả các tầng.

Sơ đồ mô tả đích mở rộng của workspace và đường dữ liệu. [Sơ đồ kết nối đang chạy](architecture.md#2-dữ-liệu-và-thành-phần-đang-chạy)

```mermaid
flowchart TD
    U[React Workspace: Voice, Text, Image, Charts] <-->|Audio WebRTC| P[Realtime Provider]
    U <-->|REST / UI Events| G[L7 Agent Gateway & Workflow]
    P <-->|Server-side tool calling| G
    G --> I[L1 Ingestion]
    G --> S[L3 Semantic Layer]
    G --> F[L5 Financial Profile]
    G --> B[L6 Business & Decision Services]
    I --> O[(L2 Operational DB)]
    O -->|SQL transformation| M[(L2 Analytical Star Schema)]
    M --> S
    M --> ML[L4 Forecast & ML]
    O --> F
    S --> F
    ML --> F
    ML --> B
    F --> B
    S --> B
    B <-->|Read / Confirmed commit| O
```

| Layer | Trách nhiệm | Đầu ra mục tiêu | Công nghệ tham khảo |
| --- | --- | --- | --- |
| L1 — Data Ingestion & Integration | Tiếp nhận, trích xuất, chuẩn hóa và kiểm tra dữ liệu mới | Dữ liệu staging đủ điều kiện xác minh | Python, Pydantic, Multimodal LLM |
| L2 — Financial Data Platform | Lưu trạng thái nghiệp vụ và xây mô hình phân tích | Ledger, snapshot, fact/dimension | PostgreSQL, SQLAlchemy, Alembic, SQL views |
| L3 — Financial Semantic Layer | Định nghĩa và truy vấn chỉ số nhất quán | Metric có cấu trúc, kỳ, đơn vị | YAML/Python registry, SQL tham số hóa |
| L4 — Predictive Intelligence | Ước lượng thu nhập, chi tiêu và đánh giá dự báo | Forecast có phiên bản và giả định | NumPy, Pandas hoặc SQL |
| L5 — Financial Profile & Preferences | Tổng hợp hồ sơ, hành vi, ưu tiên và dữ kiện còn thiếu | Profile có phiên bản, ràng buộc, provenance | SQL, Pydantic, JSONB, rules |
| L6 — Business & Decision Services | Thực thi nghiệp vụ, mô phỏng, tối ưu và kiểm tra rủi ro | Kết quả tính toán, phương án, draft | Python, SciPy HiGHS nếu cần, SQLAlchemy |
| L7 — Realtime Agent & Orchestration | Hội thoại, điều phối workflow, tool calling và cập nhật UI | Voice response, UI event, yêu cầu xác nhận | Realtime API, WebRTC, FastAPI, state machine |

## 3. Thiết kế chi tiết các tầng

### L1 — Data Ingestion & Integration

**MVP đã hoàn tất:** L1 chỉ chịu trách nhiệm tạo dữ liệu demo. `POST /demo/session` tạo snapshot, cashflow, goals và ledger giả lập xác định cho từng phiên; seed kiểm tra tổng thu trừ tổng chi khớp số dư snapshot. Không có bước upload hay trích xuất dữ liệu ngoài.

**Mở rộng ngoài MVP:** chuẩn hóa dữ liệu mới trước khi đưa vào sổ giao dịch hoặc workflow nghiệp vụ.

| Module | Cách triển khai |
| --- | --- |
| Receipt Extraction | Multimodal LLM trích xuất merchant, món, số lượng, thành tiền, thuế, phụ phí, giảm giá, tổng tiền |
| Transaction Import | Nhận dữ liệu có cấu trúc hoặc ảnh lịch sử giao dịch; CSV là adapter bổ sung |
| Normalizer | Chuẩn hóa ngày, VND nguyên, chiều tiền, loại giao dịch và danh mục |
| Validator | Kiểm tra schema, tổng hóa đơn, trường thiếu và lỗi trùng lặp |
| Staging | Lưu dữ liệu chưa xác minh; chuyển sang nghiệp vụ sau khi đủ thông tin |

Ví dụ output trích xuất hóa đơn:

```json
{
  "receipt_id": "receipt_001",
  "total_vnd": 1200000,
  "items": [
    {"item_id": "i1", "name": "Lẩu", "quantity": 1, "amount_vnd": 900000},
    {"item_id": "i2", "name": "Bia", "quantity": 6, "amount_vnd": 300000}
  ],
  "status": "pending_verification"
}
```

L1 không tự chia tiền hoặc ghi một khoản chi từ ảnh hóa đơn. Nếu tổng tiền không khớp, Agent yêu cầu người dùng kiểm tra. Với dữ liệu đã có trong DB, hệ thống đọc trực tiếp, không nhập lại qua L1.

**Kết luận L1:** hoàn thành theo yêu cầu demo. Không mở thêm CSV, OCR, import hay staging. `POST /demo/session` ghi snapshot và ledger riêng từ fixture xác định; manifest lưu `basis="synthetic"`, `seed_version` và kỳ lịch sử. [Dữ liệu mock](mock-data.md)

### L2 — Financial Data Platform

**MVP đã hoàn tất:** schema và repository lưu hồ sơ, ledger, draft/plan cùng dữ liệu demo theo session; SQLite dùng local, PostgreSQL/Alembic dùng integration. Phạm vi demo không yêu cầu backup/restore, đồng bộ warehouse hay đối soát giữa nhiều nguồn. Đối soát các dòng giao dịch người dùng nhập là một luồng L6 riêng.

**Mở rộng ngoài MVP:** quản lý trạng thái tài chính cho analytics/ML trên các vùng operational, staging và analytics.

```mermaid
flowchart LR
    N[New data] --> ST[Staging / Draft]
    ST -->|Confirmed business action| OLTP[(Operational Ledger)]
    OLTP -->|SQL views / ELT| OLAP[(Analytics Star Schema)]
    OLAP --> SEM[Semantic Layer]
    OLAP --> ML[Forecast / Features]
```

**Operational model** — các thực thể logic cần quản lý, tái sử dụng bảng hiện có:

| Nhóm | Entity |
| --- | --- |
| Financial state | `profiles`, `accounts`, `ledger_transactions`, `liabilities`, `receivables` |
| Bill management | `bills`, `bill_items`, `bill_participants`, `bill_allocations`, `payment_requests` |
| Financial planning | `financial_goals`, `snapshots`, `scenarios`, `drafts`, `plans` |
| Workflow & personalization | `workflow_states`, `preference_events`, `financial_profile_snapshots`, `audit_receipts` |

Phân biệt ba trạng thái: **Actual** (đã phát sinh), **Planned** (kế hoạch), **Scenario** (giả định). Xác nhận một kế hoạch không đồng nghĩa giao dịch đã phát sinh.

**Analytical model** — Star Schema tối giản:

| Fact | Grain | Nội dung |
| --- | --- | --- |
| `fact_transactions` | Một chuyển động tiền đã ghi nhận | Amount, income, expense, external cashflow |
| `fact_daily_cashflow` | Một người dùng/ngày | Thu, chi, dòng tiền ròng, số giao dịch |
| `fact_monthly_budget` | Một người dùng/danh mục/tháng | Budget, actual, variance — khi có ngân sách |
| `fact_goal_snapshot` | Một mục tiêu/thời điểm snapshot | Target, allocated amount, progress — mở rộng |

Dimension chính: `dim_date`, `dim_user`, `dim_category`, `dim_account`; thêm `dim_merchant` và loại giao dịch nếu cần. Mỗi join phải đúng grain và phạm vi owner/session. Fact snapshot không được cộng số dư xuyên thời gian.

**Đường đọc hiện hành.** API đọc bảng nghiệp vụ và mart CTE để thấy dữ liệu mới sau confirm. PostgreSQL có `dwh.fact_transaction` ở grain một dòng ledger. Đối soát theo `dim_dataset.session_id` và chạy `dwh.refresh()` thủ công. Các SQL view và fact tổng hợp trong bảng là thiết kế mở rộng.

**Quy tắc ledger:** chuyển nội bộ thay đổi số dư từng tài khoản nhưng triệt tiêu ở cấp người dùng; khoản vay nhận được không phải thu nhập; trả gốc không phải chi tiêu tiêu dùng; hoàn tiền giảm chi phí theo quy tắc kỳ ghi nhận; chi hộ tạo khoản phải thu, thu hồi không tạo thu nhập. Quỹ mục tiêu/dự phòng là phân bổ của tài sản hiện có, không cộng trùng vào tổng tài sản.

### L3 — Financial Semantic Layer

L3 trả lời câu hỏi về dữ liệu đã ghi nhận. Semantic graph v2 mô tả đơn vị của dữ liệu, các quan hệ, cách tính chỉ số và ranh giới với hoạch định. Đơn vị của ledger là một dòng dịch chuyển tiền theo phiên và dataset. Một chuyển nội bộ có hai dòng ledger. Backend giới hạn đọc theo phiên. [Hợp đồng truy vấn](api-contract.md#tra-cứu-ledger-qua-semantic-layer)

```text
Câu hỏi → DeepSeek + semantic catalog → kế hoạch truy vấn JSON
Kế hoạch → kiểm tra phép đọc, kỳ, nhóm và bộ lọc → SQL có tham số
Ledger của phiên → backend tính và trả kết quả
```

| Metric | Định nghĩa |
| --- | --- |
| `total_income` | Tổng thu nhập hợp lệ, loại dòng tiền vay và thu hồi công nợ |
| `actual_expense` | Chi phí thực tế của người dùng sau điều chỉnh hoàn tiền |
| `net_cashflow` | Tổng dòng tiền bên ngoài vào trừ ra, trong phạm vi toàn người dùng |
| `savings_rate` | (Thu nhập − chi phí) / thu nhập theo định nghĩa nghiệp vụ; không đồng nhất với net cashflow |
| `cash_outflow` | Tổng tiền ra ngoài gồm trả gốc và chi hộ, bỏ chuyển nội bộ, giữ nguyên khi có hoàn tiền |
| `count` | Số dòng giao dịch nguồn và dòng đối soát đã xác nhận trong kỳ đủ dữ liệu, có thể nhóm theo ngày, tháng hoặc danh mục |

| Chiều | Phép dùng trong MVP |
| --- | --- |
| Ngày và tháng | Lọc theo khoảng ngày, nhóm số đếm theo ngày hoặc tháng. |
| Danh mục | Lọc `count`, `list` và `actual_expense`. Nhóm `count` hoặc `actual_expense` theo danh mục. |
| Chiều tiền `direction` | Lọc dòng vào hoặc dòng ra cho `count` và `list`. |
| Loại nghiệp vụ `transaction_type` | Lọc `count` và `list` theo chi tiêu, hoàn tiền, chuyển nội bộ, chi hộ hoặc mã nghiệp vụ khác trong catalog. |

`list` trả tối đa 20 dòng. Tỷ lệ tiết kiệm trả `null` khi thu nhập bằng 0. Truy vấn ngoài kỳ có dữ liệu trả lỗi. `forecast` chuyển sang L4 và trả kỳ, cutoff cùng phiên bản phương pháp.

Ví dụ truy vấn số giao dịch ăn uống tháng 10/2026:

```json
{
  "operation": "count",
  "start_date": "2026-10-01",
  "end_date": "2026-10-31",
  "category": "food",
  "transaction_type": "expense"
}
```

Backend xác định phiên từ bearer, kiểm tra snapshot và dùng tham số SQL cho các bộ lọc. DeepSeek nhận danh mục phép đọc, ngày snapshot và câu hỏi. API có cấu trúc chạy trực tiếp với cùng phép đọc khi không bật DeepSeek.

#### Quan hệ phục vụ hoạch định và chia bill

| Quan hệ trong graph | Câu hỏi hoặc tác vụ hỗ trợ |
| --- | --- |
| Phiên → snapshot → lịch thu chi / mục tiêu | Đọc số dư, sàn dự phòng, khoản đến hạn và số tiền đã dành. Lịch thu chi có ngày đến hạn và có thể lặp theo tháng. |
| Ledger thực tế → baseline tháng | Kiểm tra rủi ro dựa trên ba tháng hoàn chỉnh. Stress dùng baseline thay lịch thu chi trong tháng thử, tránh cộng trùng các khoản đã lên lịch. |
| Snapshot → phương án → phân bổ theo mục tiêu | So tiền dự kiến đạt vào hạn, phần còn thiếu, ngày số dư thấp nhất và mức thiếu dự phòng. Workflow tính hai phương án cùng snapshot và ngày kết thúc. |
| Hóa đơn → món → phần chia → yêu cầu theo người nhận | Đề xuất cho luồng ảnh bill. Một yêu cầu gom phần chia của một người trong bill. Quan hệ với ledger gốc chỉ cần khi muốn cập nhật số liệu chi tiêu. Luồng hiện có vẫn chia từ giao dịch gốc. |

Các kết quả hoạch định thuộc workflow có cấu trúc. `minimum_balance_vnd` dùng giá trị thấp nhất trên đường số dư, `reserve_shortfall_vnd` dùng phần thiếu so với sàn, và chênh phân bổ là phương án đổi ưu tiên trừ phương án giữ ưu tiên theo từng mục tiêu. L6 dùng một khoản phân bổ tại hạn mục tiêu. Hộp thư yêu cầu thanh toán, OCR ảnh bill và trạng thái đã trả là phạm vi đề xuất. [Kiến trúc hoạch định](architecture.md#3-hoạch-định-qua-hội-thoại)

API hiện hành dùng `metric`, `source`, `period`, `filters` và `group_by` theo _date_ hoặc _category_ cho chi tiêu ledger. Ví dụ `{"metric":"actual_expense","source":"ledger","period":"2026-10-01:2026-10-31","group_by":"category"}` trả `value` và `groups[]`. Trên fixture standard, tổng các nhóm và scalar đều là 18.000.000 VND. [Hợp đồng metric](api-contract.md#v05--metric-và-baseline-từ-mock-ledger-đã-triển-khai)

### L4 — Predictive Intelligence

**Mục đích:** cung cấp giả định thu nhập/chi tiêu tương lai cho L5 và L6, không phải xây một hệ thống MLOps lớn.

| Bài toán | Phương pháp hoặc hướng mở rộng |
| --- | --- |
| Dự báo chi tiêu tháng | Trung vị ba tháng hoàn chỉnh gần nhất; đối chứng Last Value |
| Dự báo thu nhập | Lịch thu nhập định kỳ đã xác nhận; nếu chưa có thì dùng baseline lịch sử phù hợp |
| Backtesting | Walk-forward theo thời gian, MAE VND; giữ kỳ cuối làm holdout, không dùng để chọn model |
| Bất thường/phân loại | Rules, merchant mapping; MAD nếu đủ mẫu (P1) |

Baseline hiện đọc `ledger_transactions` của phiên, lấy trung vị thu và chi trên ba tháng hoàn chỉnh. Artifact giữ kỳ, cutoff và seed/model version. Planning dùng số này như một tháng điển hình cho stress **chi đầu tháng, thu cuối tháng**. Thiếu lịch sử để chạy stress thì workflow báo thiếu dữ liệu. Draft tối ưu yêu cầu qua kiểm tra planned và stress. [Hợp đồng forecast và planning](api-contract.md#v05--metric-và-baseline-từ-mock-ledger-đã-triển-khai)

Dự báo được tính khi đọc. Mỗi kết quả thuộc một kỳ dự báo và cutoff nên tách khỏi fact giao dịch có một dòng cho mỗi dịch chuyển tiền. Nếu sau demo cần lưu lịch sử các lần chạy, dùng fact dự báo riêng theo lần chạy, kỳ và chỉ số. DWH PostgreSQL hiện giữ bản sao ledger seed phục vụ QA.

Không cộng trùng thu nhập/chi phí định kỳ nếu chúng đã nằm trong forecast tổng. Dự báo dài hạn là projection theo giả định, không phải kết quả đã được kiểm chứng nhiều năm. Ridge Regression, LightGBM, Isolation Forest, MLflow và Feature Store nằm ngoài phạm vi bắt buộc. Bốn profile synthetic/365 ngày chỉ chứng minh pipeline và kiểm thử thuật toán, không chứng minh độ chính xác trên người thật. Không đưa ra xác suất thành công khi chưa hiệu chuẩn.

### L5 — Financial Profile & Preferences

**Mục đích:** xây dựng hồ sơ tài chính động và context dài hạn cho Agent; giúp L6 cá nhân hóa kế hoạch theo dữ liệu, mục tiêu và giới hạn của từng người.

| Module | Cách xây dựng |
| --- | --- |
| Profile Builder | Ghép số dư, tài sản, dư nợ, mục tiêu từ L2; metric lịch sử từ L3; forecast từ L4 |
| Behavioral Profiling | Thống kê chi tiêu theo nhóm, độ biến động, tần suất, giao dịch định kỳ; xác định pattern cần xác minh |
| Preference Engine | Lưu ưu tiên mục tiêu, mức dự phòng, danh mục được bảo vệ, giới hạn cắt giảm đã xác nhận |
| Completeness Checker | Kiểm tra trường bắt buộc theo nhiệm vụ, mâu thuẫn và độ mới; trả về thông tin cần hỏi thêm |
| Profile State | Lưu snapshot có phiên bản, nguồn và thời điểm; rebuild hoặc invalidate khi dữ liệu liên quan đổi |

Ví dụ unified profile đề xuất (giá trị minh họa):

```json
{
  "profile_version": 12,
  "actual": {
    "avg_monthly_income_vnd": 18000000,
    "avg_monthly_expense_vnd": 11000000,
    "liquid_assets_vnd": 80000000,
    "emergency_fund_vnd": 30000000,
    "external_debt_vnd": null
  },
  "forecast": {
    "monthly_income_vnd": 18000000,
    "monthly_expense_vnd": 11200000,
    "method": "rolling_median_3"
  },
  "goals": [
    {"id": "house", "target_vnd": 200000000, "allocated_vnd": 50000000,
     "deadline_months": 24, "priority": "high"}
  ],
  "preferences": {
    "minimum_emergency_fund_vnd": 30000000,
    "protected_categories": ["family"],
    "max_cut_vnd": {"shopping": 800000, "entertainment": 500000}
  },
  "missing_fields": ["external_debt_vnd"]
}
```

Profile là read model, không phải nguồn số dư thứ hai; dữ liệu tài chính gốc vẫn thuộc L2. Các trường quan trọng có provenance: `observed`, `declared_confirmed`, `inferred`, `forecast` và ngày as-of. Tách actual, planned và forecast, không ghi đè lẫn nhau.

Nếu người dùng chưa khai báo dư nợ hoặc nghĩa vụ bên ngoài, Agent cần hỏi trước khi chốt kế hoạch; `null` khác với số 0 đã xác nhận. Không bắt người dùng nhập lại thông tin đã có.

**Cá nhân hóa MVP.** Bốn nhân vật demo (An, Bình, Chi, Dũng) ánh xạ lần lượt tới bốn profile `standard`, `steady_salary`, `variable_income`, `tight_budget`. Khi tạo phiên, người demo chọn một nhân vật; L5 chỉ đọc snapshot, reserve, ngày chốt, goals, ưu tiên và receipt thuộc phiên đó. Workflow hỏi goal/horizon còn thiếu. Không gộp dữ liệu của bốn phiên. Merchant mapping, EMA và học thói quen dài hạn thuộc thiết kế mở rộng.

**Bối cảnh hồ sơ v2 (đã triển khai, 02/12/2026).** Ngoài snapshot, mỗi phiên có hộ gia đình, nợ, tài sản ngoài số dư, bảo hiểm, khoản trả theo năm và sự kiện đời sống (`profile_context` và bảy bảng liên quan), cùng bên nhận bằng bí danh trên từng dòng ledger. `GET /profile/context` trả các dữ kiện đó cùng phần đánh giá do server tính (tài sản ròng, tỷ lệ trả nợ, quỹ dự phòng so với mức tham khảo, rủi ro, chỗ dữ liệu còn thiếu) theo luật `profile_risk_v1`; model không tự đánh giá. Đặc tả ở `docs/api-contract.md` (v0.14) và dữ liệu ở `docs/mock-data.md`. `/agent/turns` đọc nó cho các câu về nợ, tài sản, bảo hiểm, quỹ dự phòng, rủi ro, hộ gia đình và khoản chi lớn sắp tới (`profile_overview`). Bên nhận là chiều `counterparty` của semantic graph, truy vấn được qua phép đọc `top_counterparties` ("chuyển nhiều nhất cho ai"); `list` có thêm `order_by`. Sửa bối cảnh đi qua `POST /profile/context/drafts` rồi xác nhận idempotent (v0.15); agent không có đường ghi. Còn thiếu: màn hình sửa trên web, bên nhận cho dòng đối soát đã xác nhận và chưa lọc/nhóm `count`/`metric` theo bên nhận. Phần đánh giá nêu rõ khi chi định kỳ khai báo lệch ledger thực tế (An, Chi), vì đó là điều agent cần nói thay vì chọn một con số.

### L6 — Financial Business & Decision Services

**Mục đích:** thực thi nghiệp vụ tài chính bằng logic có thể kiểm thử, tách khỏi khả năng suy luận và hội thoại của LLM.

```text
L6
├── Business Services
│   ├── Bill Splitting & Payment Request
│   ├── Transaction Reconciliation
│   └── Goal Management
├── Decision Services
│   ├── Financial Planning & Cashflow Projection
│   ├── What-if Simulation
│   ├── Budget / Goal Optimization
│   └── Risk & Feasibility Validation
└── Execution Control
    └── Draft → Preview → Confirm → Commit → Receipt
```

| Service | Input | Logic | Output |
| --- | --- | --- | --- |
| Bill Splitting | Hóa đơn, người tham gia, người trả, quy tắc chia | Chia đều/theo món, phân bổ phụ phí và giảm giá, xử lý phần dư VND | Số tiền từng người và khoản phải thu/phải trả |
| Reconciliation | Giao dịch chưa xác minh, mapping, khoản phải thu | Chống trùng, phân loại, ghép chuyển nội bộ và hoàn tiền | Draft giao dịch đã đối soát |
| Goal Management | Mục tiêu, số tiền, hạn, ưu tiên | Kiểm tra và quản lý vòng đời mục tiêu | Goal draft / goal reference |
| Financial Planning | Profile, forecast, mục tiêu và ràng buộc | Tổng hợp dữ liệu và xây dựng bài toán phân bổ | Kế hoạch theo kỳ, thiếu hụt, đánh đổi |
| Simulation | Snapshot và sự kiện giả định | Chiếu số dư theo thời gian, so sánh cùng horizon | Baseline và alternative |
| Optimization | Nguồn lực, giới hạn cắt giảm, trọng số | Tái sử dụng optimizer hiện có; LP nếu cần mở rộng | Phương án khả thi hoặc lý do không khả thi |
| Risk Validation | Kế hoạch và các kịch bản stress | Kiểm thanh khoản, nghĩa vụ, quỹ dự phòng và làm tròn | Kết quả validation trước khi tạo draft |

**Chia hóa đơn:** tính bằng số nguyên VND; tổng phân bổ phải bằng tổng hóa đơn. Dùng largest remainder với thứ tự tie-break ổn định khi chia tiền lẻ. Nếu người dùng đã chi hộ, chỉ phần của họ được tính là chi tiêu cá nhân; phần còn lại là khoản phải thu. Nếu chưa xác nhận đã trả tiền, không ghi giao dịch thực tế.

**Nhóm người demo:** An, Bình, Chi và Dũng là bốn nhân vật giả lập cùng thuộc `Nhóm bạn Demo`. Giao diện cho phép chọn 2–4 người, chọn người trả và gán từng món cho người dùng món đó. `participant_id` liên kết phần chia trong receipt; tên và quan hệ nhóm là fixture hiển thị, không phải tài khoản thật hay quan hệ DB giữa các session.

Backend nhận `source_transaction_id`, payer, participants, items và snapshot/version qua `POST /bills/drafts`. Tổng món phải khớp đúng khoản chi đã ghi nhận. Mỗi món chia bằng `divmod`, cấp phần dư từng VND theo thứ tự ID. Confirm lưu phân bổ và khoản phải thu một lần. Tiền ra gốc giữ nguyên. [Hợp đồng chia bill](api-contract.md#chia-hóa-đơn-có-cấu-trúc) · [Test đối soát](../tests/test_bill_splitting.py)

**Hoạch định tài chính:** L6 nhận hồ sơ L5 và dự báo L4. Tính nguồn lực theo từng kỳ sau chi phí và nghĩa vụ bắt buộc, sau đó phân bổ cho các mục tiêu. Ví dụ quỹ mua nhà 50 triệu, mục tiêu 200 triệu/24 tháng, thu 18 triệu, chi 11 triệu và du lịch thêm 1 triệu/tháng. Nguồn lực tích lũy còn 6 triệu/tháng; sau 24 tháng đạt 194 triệu, thiếu 6 triệu. Cần bổ sung 250.000đ/tháng để đạt hạn, nếu không có nghĩa vụ khác và giữ nguyên quỹ dự phòng.

Trong thiết kế mở rộng cắt chi theo danh mục, đặt `x[c]` là mức giảm chi và `w[c]` là chi phí bất tiện. Tìm phương án giảm tổng chi phí bất tiện `sum(w[c] * x[c])` với các điều kiện:

- `0 <= x[c] <= max_cut[c]`; danh mục bảo vệ có `max_cut = 0`.
- Phân bổ không vượt nguồn lực; đủ chi phí và nghĩa vụ đến hạn.
- Số dư thanh khoản và dự phòng không thấp hơn mức tối thiểu ở từng kỳ.
- Nếu mục tiêu không thể đạt, trả mức thiếu hụt hoặc phương án đổi thời hạn; không ép ra nghiệm.

MVP dùng LP hai pha hiện có để phân bổ tiền cho goal hạn cứng rồi goal mềm. Backend kiểm lại VND nguyên sau làm tròn và giữ reserve trên lịch dự kiến lẫn stress trước khi tạo draft.

**Execution Control.** Draft có owner, snapshot/version, preview và thời hạn. Người dùng xác nhận tường minh trên UI rồi server commit trong một transaction, dùng idempotency key và trả receipt. Draft cũ bị từ chối. Hội thoại và lời nói có thể yêu cầu tạo draft. Quyền xác nhận thuộc thao tác UI.

**Hiện trạng tư vấn mục tiêu (03/12/2026).** `advice.py` (`goal_advice_v1`) ghép hồ sơ (L5), ledger (L2/L3) và dự báo (L4) thành nhận định cho câu hỏi "mua X thì dòng tiền thế nào". Sau AD01/AD02: `goal_advice` nằm trong schema đóng của bộ phân loại và đi qua cùng đường hiểu với các ý định khác; luật chỉ là dự phòng và không nuốt câu xin lưu; công thức cắt chi bù phần âm trước; hạn là tùy chọn và được hỏi lại khi thiếu hoặc ngoài khoảng 1–120 tháng. Kiểm thử: số tính tay ở `tests/test_goal_advice.py`, định tuyến với mô hình giả ở `tests/test_goal_advice_routing.py`. Chưa có: bộ nhớ chủ đề tư vấn nhiều lượt (AD03), claim renderer và chuẩn hóa nghĩa vụ (AD04), vòng đọc thích nghi (AD05), eval với mô hình thật (AD06), sự kiện UI, stress theo kế hoạch trong nhánh này.

### L7 — Realtime Agent & Workflow Orchestration

**Mục đích:** cho người dùng trò chuyện tự nhiên và nhìn thấy tác vụ được thực hiện ngay trong hội thoại.

| Module | Trách nhiệm |
| --- | --- |
| Realtime Provider | Speech-to-speech qua WebRTC, VAD, turn-taking, barge-in; kiểm thử tiếng Việt |
| Context Builder | Nạp hồ sơ gọn, workflow đang hoạt động, snapshot và draft reference; lấy dữ liệu chi tiết qua tool |
| Workflow State Machine | Quản lý bước nghiệp vụ, thông tin còn thiếu, trạng thái chờ upload hoặc xác nhận |
| Tool Gateway | Kiểm schema, bearer/owner, allowlist, timeout và quyền gọi tool; thực thi backend services |
| Event Publisher | Gửi kết quả có version tới UI và model, không đợi AI nói xong |
| Dynamic Workspace | React render component từ allowlist, không thực thi code UI do LLM sinh |

**Kiến trúc truyền tải mục tiêu:** audio đi trực tiếp giữa browser và realtime provider; FastAPI cấp phiên, giữ provider key và thực thi tool phía server qua kênh provider hỗ trợ. Browser nhận UI events riêng qua WebSocket hoặc cơ chế transport phù hợp. OpenAI Realtime API là lựa chọn đề xuất; text gateway hiện có giữ vai trò fallback. Không triển khai đồng thời nhiều voice provider cho MVP.

**Tool registry đề xuất** (tên logic, cần ánh xạ vào API thực tế):

| Tool | Layer | Quyền |
| --- | --- | --- |
| `extract_receipt` | L1 | Extract / staging |
| `get_financial_state`, `query_metric` | L2/L3 | Read |
| `get_forecast` | L4 | Read / compute |
| `get_financial_profile`, `get_missing_information` | L5 | Read |
| `create_bill_workflow`, `update_bill_draft`, `calculate_bill_split` | L6/L7 | Draft / compute |
| `reconcile_transactions`, `create_goal_draft`, `update_profile_draft` | L5/L6 | Draft |
| `generate_financial_plan`, `simulate_scenario` | L6 | Compute / draft |
| `prepare_payment_requests` | L6 | Preview / draft |

Expose tool ở cấp nghiệp vụ, không để model tự điều phối từng phép tính nhỏ. Backend tự gọi các service phụ thuộc. Commit là API dành cho thao tác xác nhận UI, không thuộc allowlist tự thực thi của model.

**Hiện trạng so với thiết kế (03/12/2026):** đã có read registry, gateway typed, purchase frame và planning state; chưa có vòng đọc thích nghi hoặc context chủ đề dùng chung cho NLU. NLU có 13 giá trị intent, chưa có `goal_advice`; regex tư vấn có thể trả trước NLU. Nhánh social của saved chat thấy tối đa sáu tin nhắn, còn financial NLU chưa thấy lịch sử. Semantic planner hiện chỉ được dùng phần catalog cho phép, không tự điều phối toàn bộ miền planning.

**Thiết kế hội thoại cập nhật — chưa triển khai.** Phân trách nhiệm như sau; hợp đồng chi tiết và ngân sách chuẩn nằm ở [v0.13](api-contract.md#đề-xuất-v013--agent-đọc-dữ-liệu-qua-semantic-graph-chưa-triển-khai-02122026):

| Thành phần | LLM đề xuất | Server quyết định và kiểm chứng |
| --- | --- | --- |
| Hiểu câu | Mục đích, tối đa ba vế, chủ đề tham chiếu, slot và yêu cầu đọc | Schema đóng, nguồn số tiền/ngày, thông tin thiếu/sai; phân biệt advice/simulate/write, không route chỉ vì có từ "mua" |
| Context | Tiếp tục/đổi/quay lại chủ đề | DialogueState theo session/conversation, nguồn slot, CAS/replay; ghim snapshot và version; không lấy câu assistant cũ làm số liệu |
| Đọc và tính | Chọn tools cần thiết, đọc bổ sung từ kết quả trước | Catalog quyền đọc, tối đa hai vòng/bốn tool requests; adapter preview thuần; server tính brief và điều kiện kết luận |
| Lời đáp | Chọn claim, thứ tự bằng chứng/đánh đổi và câu hỏi cần thiết | Fact có metric/kỳ/đơn vị/basis; AllowedClaim và qualifier; render số/kết luận; loại câu đúng số nhưng sai nghĩa |
| Thao tác ghi | Nhận ra người dùng muốn lưu và yêu cầu chuyển workflow | Draft, xác nhận UI, transaction idempotent, receipt; vòng đọc không tạo scenario/draft/plan |

L7 giữ trạng thái hội thoại tách khỏi hồ sơ L5: "nếu thu nhập giảm" là giả định, không là cập nhật thu nhập. L6 cung cấp brief có baseline, phương án, thiếu hụt, kiểm sàn và dữ kiện thiếu. Hạn chưa rõ thì hỏi, không ngầm mặc định 12 tháng; tiền trên sàn hôm nay không đủ để kết luận mua an toàn theo ngày. L3/L4 cung cấp nguồn/kỳ/độ phủ để phân biệt actual, declared và forecast.

Giao trước nhánh tư vấn có context, một tool brief và renderer xác định; sau đó mở vòng đọc thích nghi cùng schema. Không cần triển khai thêm warehouse, model forecast mới hay voice provider để cải thiện câu hỏi nhiều lượt. [AD01–AD06 và ma trận nghiệm thu](release-plan-intelligence.md#kế-hoạch-nâng-chất-lượng-hội-thoại-v013) quy định cách đo cải thiện trước khi bật cờ. Mẫu ghép facts và kiểm regex số đơn thuần không đủ cho lời khuyên tài chính tự do.

Ví dụ event của thiết kế mở rộng:

```json
{
  "type": "workspace.update",
  "request_id": "req_023",
  "turn_id": "turn_006",
  "workflow_id": "wf_001",
  "state_version": 12,
  "component": "ScenarioComparison",
  "payload": {"baseline_months": 25, "optimized_months": 24}
}
```

UI component chính: `VoiceOrb`, `Transcript`, `ReceiptUpload`, `BillSplitTable`, `TransactionReview`, `FinancialProfileCard`, `MetricChart`, `GoalProgressCard`, `ScenarioComparison`, `ConfirmationCard`. Frontend reducer kiểm tra session, turn, workflow và version trước khi render. Ngắt lời có thể hủy phản hồi audio và tác vụ tính toán chưa cần thiết; kết quả cũ không được ghi đè UI mới. Không xem việc hủy audio là rollback của một commit đã hoàn tất.

Workspace hiện nhận `ui.cashflow`, `ui.comparison` và `ui.draft` theo hợp đồng đã có. Event dùng session/turn/snapshot và workflow revision khi áp dụng. [Hợp đồng planning](api-contract.md#v07--multi-turn-planning-workflow-post-agentturns)

## 4. Workflow mục tiêu

Các sơ đồ ở đây mô tả trải nghiệm mở rộng. [Luồng planning đang chạy](architecture.md#3-hoạch-định-qua-hội-thoại) · [Bill và đối soát trên workspace](architecture.md#4-chia-hóa-đơn-và-đối-soát)

### 4.1. Conversational Analytics

```mermaid
sequenceDiagram
    actor U as User
    participant A as Realtime Agent
    participant S as Semantic Layer
    participant D as Analytics Views
    participant W as Workspace
    U->>A: Tháng này tôi tiêu nhiều nhất vào khoản gì?
    A->>S: query_metric(expense, category, current_month)
    S->>D: Validated parameterized query
    D-->>S: Aggregated rows
    S-->>A: Structured result
    S-->>W: Chart data via gateway
    A-->>U: Giải thích kết quả
```

### 4.2. Chia hóa đơn bằng hội thoại

1. Người dùng yêu cầu chia hóa đơn. Agent tạo workflow và mở vùng tải ảnh.
2. L1 đọc hóa đơn, kiểm tổng và hỏi lại trường không rõ.
3. Agent hỏi có những ai tham gia, ai thanh toán, món nào dùng chung hoặc riêng. L6 tính lại mỗi khi người dùng thay đổi thông tin.
4. Workspace hiển thị bảng phân bổ, số tiền cần thu lại và nội dung bill riêng cho mỗi người.
5. Người dùng xác nhận đúng draft. Backend ghi bill và khoản phải thu nếu đã thanh toán; tạo bill chia sẻ cho người nhận.
6. Thiết kế mở rộng có thể tạo bill chia sẻ. Gửi trực tiếp cần kênh đã tích hợp, thông tin người nhận và xác nhận phạm vi gửi. Backend MVP hiện lưu phân bổ và phải thu.

Ví dụ: hóa đơn 1.200.000đ gồm đồ ăn 900.000đ chia bốn người, bia 300.000đ chia ba người. Người trả không uống bia chịu 225.000đ, ba người còn lại mỗi người 325.000đ. Nếu người trả đã thanh toán toàn bộ, tổng phải thu là 975.000đ.

### 4.3. Daily Reconciliation

Agent đọc lịch sử giao dịch đã có hoặc dữ liệu mới được người dùng cung cấp. L6 xác định khoản trùng, chuyển nội bộ, chi hộ và khoản hoàn trả; hỏi những giao dịch chưa rõ. Sau preview và xác nhận, ledger được cập nhật; L3 đọc số liệu mới ngay, L5 làm mới hồ sơ và L4 được đánh dấu cần cập nhật nếu dữ liệu ảnh hưởng forecast. Không tuyên bố đã tự đồng bộ ngân hàng khi chưa có tích hợp.

### 4.4. Hoạch định tài chính cá nhân

```mermaid
flowchart TD
    A[User đặt mục tiêu qua voice] --> B[Đọc Financial Profile L5]
    B --> C{Đủ dữ kiện cho nhiệm vụ?}
    C -->|Thiếu| D[Agent hỏi bổ sung và xác minh]
    D --> B
    C -->|Đủ| E[Đọc forecast L4 và snapshot L2]
    E --> F[Planning / Optimization L6]
    F --> G[Validate planned và stress]
    G --> H[Hiển thị phương án và đánh đổi]
    H -->|Đổi yêu cầu| F
    H -->|Xác nhận UI| I[Commit plan và receipt]
    I --> J[Cập nhật profile / confirmed preferences]
```

Người dùng đặt số tiền, deadline, ưu tiên và điều kiện bảo vệ quỹ dự phòng qua hội thoại. Agent không yêu cầu khai báo lại toàn bộ profile. Khi người dùng đổi giá mua, thu nhập hoặc thời hạn, L6 tạo scenario mới và UI cập nhật; không sửa actual ledger. Sau xác nhận, kế hoạch được lưu, không tự chuyển tiền hay thực hiện giao dịch mua hàng.

## 5. Tech Stack và phạm vi MVP

| Thành phần | Lựa chọn |
| --- | --- |
| Frontend | React, TypeScript, Vite, Recharts; Zustand nếu cần shared state |
| Backend | FastAPI, Python, Pydantic, SQLAlchemy, AsyncIO |
| Database | PostgreSQL mục tiêu; SQLite local hiện có dùng cho tương thích/test |
| Transformation | SQL views, Alembic migrations; dbt Core tùy chọn sau MVP |
| Voice & vision | OpenAI Realtime API + WebRTC; multimodal extraction provider |
| Analytics | Custom Semantic Registry, parameterized SQL |
| Forecast / profiling | NumPy, SQL, Pandas nếu cần; baseline thống kê và rules |
| Optimization | Python financial engine hiện có; SciPy HiGHS nếu cần LP |
| Workflow | Python state machine + typed tools |
| Deployment / QA | Docker Compose, HTTPS, Pytest, browser E2E, structured logs |

Không đưa Kafka, Airflow, Redis, Kubernetes, vector DB, multi-agent, deep learning hoặc MLflow vào MVP nếu chưa có yêu cầu thực tế. Không bắt buộc tất cả thư viện được liệt kê phải cài đặt.

## 6. Tổ chức source code đề xuất

```text
fintwin-live/
├── frontend/src/
│   ├── voice/             # WebRTC, microphone, interruption
│   ├── workspace/         # UI registry, event reducer
│   ├── components/        # bill, profile, plan, confirmation
│   └── stores/
├── backend/app/
│   ├── ingestion/         # L1: extraction, normalization, validation
│   ├── data_platform/     # L2: models, repositories, ledger
│   ├── semantic/          # L3: registry, query engine, metrics
│   ├── predictive/        # L4: baseline, backtest, forecast serving
│   ├── personalization/   # L5: profile builder, preferences, completeness
│   ├── financial_services/ # L6: business, decision, execution
│   ├── agent/             # L7: provider, tools, workflows, events
│   └── api/
├── migrations/
├── analytics/             # SQL views / transformation models
├── scripts/               # one-time demo seed, optional forecast refresh
├── tests/
└── docs/
```

Đây là cấu trúc logic. Ưu tiên nối các module đã có và giữ compatibility của API hiện tại, không refactor toàn bộ chỉ để khớp tên thư mục.

## 7. Bảo mật, tính đúng và hiệu năng

| Điều kiện | Tiêu chí nghiệm thu |
| --- | --- |
| Financial integrity | VND nguyên, tổng chia bill khớp tuyệt đối, không cộng trùng tài sản hoặc giao dịch |
| Data isolation | Session A không đọc/sửa dữ liệu session B; owner lấy từ bearer |
| Data freshness | Sau commit, query actual trả dữ liệu mới; profile/forecast có version và as-of |
| Semantic safety | Allowlist metric/dimension, SQL tham số hóa, không cho LLM query tự do |
| Confirmation | Không commit trước xác nhận UI; draft cũ bị từ chối; retry không ghi trùng |
| Forecast integrity | Walk-forward không leakage, phân biệt dữ liệu demo và dữ liệu thật |
| Realtime | Có thể ngắt lời; tool không khóa luồng audio; event cũ không ghi đè |
| Privacy | Provider key phía server, không log bearer/audio/hồ sơ thô, hạn chế dữ liệu gửi provider |
| Failure handling | Có timeout, lỗi có cấu trúc, text fallback; không thông báo thành công khi backend lỗi |

Mục tiêu kiểm thử (chưa benchmark): phản hồi voice thông thường p50 dưới 1 giây sau khi người dùng ngừng nói; câu hỏi có tool đơn giản p50 dưới 2 giây; ngắt lời dưới 300 ms nếu provider và mạng đáp ứng. Đo thêm p95, tool duration và UI latency trên thiết bị thứ hai qua HTTPS. OCR và tác vụ dài cần thông báo đang xử lý, không chặn toàn bộ hội thoại.

## 8. Hiện trạng và roadmap

Backend đã có ledger/snapshot, metric ledger, baseline forecast, optimizer và API chia bill. Workspace đã chạy text planning nhiều lượt từ so phương án đến receipt và reload. Điều kiện hoàn thành trên bản demo theo [checklist MVP](release-plan-intelligence.md) và [release gates](release-gates.md).

| Ưu tiên | Việc cần làm | Điều kiện hoàn thành |
| --- | --- | --- |
| MVP · nghiệm thu bản demo | Chạy planning trên build trình diễn | So phương án, đổi ưu tiên, kiểm planned/stress, draft, UI confirm, receipt và reload. |
| MVP · nghiệm thu bản demo | Chia bill và đối soát | Expense expanded → chia từng món → preview → click xác nhận → khoản phải thu. Đối soát thu/chi → commit → cập nhật metric và loại preview cũ. |
| Gate voice | Nối provider và kiểm qua HTTPS | Tiếng Việt, ngắt lời, event cũ, text fallback và xác nhận UI trên thiết bị thứ hai. |
| Mở rộng | Vision/OCR, bill chia sẻ, daily reconciliation, preference nâng cao, kết nối ngân hàng và ML | Giữ như thiết kế tham khảo đến khi có yêu cầu và dữ liệu phù hợp. |

## 9. Vận hành và thông tin bàn giao

Local dev dùng Vite cổng 5173 và FastAPI cổng 8000. Compose phục vụ web build qua Nginx cổng 8080, proxy `/api` tới FastAPI và chạy Alembic trước API. [Lệnh chạy trong README](../README.md#chạy-docker-compose-với-postgresql)

Các bước setup cần có trong repository phát hành:

1. Cấu hình database và session. Gate voice bổ sung provider key ở backend.
2. Khởi động database, chạy Alembic migration và tạo phiên demo để seed fixture.
3. Khởi động backend/frontend qua Compose, kiểm tra health endpoint và quyền microphone.
4. Chạy unit/integration tests cho ledger, semantic, forecast, optimizer, session isolation và confirmation.
5. Kiểm thử các workflow demo trên URL HTTPS, bao gồm trường hợp mất mạng hoặc provider lỗi.

Thông tin cần bổ sung trước khi nộp: URL demo, tài khoản hoặc cách mở demo, lệnh setup/test chính xác đã kiểm chứng, phiên bản dependency, danh sách tài nguyên và giấy phép, khai báo AI đã sử dụng. Không có đủ thông tin repository để điền các mục này một cách chính xác trong bản thiết kế hiện tại.

## 10. Giới hạn MVP

- Dữ liệu lịch sử là dữ liệu demo đã chuẩn bị; kết quả backtest không đại diện cho người dùng thực tế.
- Forecast là baseline hoặc projection có giả định, không phải cam kết đạt mục tiêu tài chính.
- Không thực hiện chuyển tiền thật; yêu cầu hoàn tiền được tạo để chia sẻ, trừ khi tích hợp gửi đã được xác minh.
- Agent hỗ trợ quyết định, không thay thế người dùng trong việc xác nhận hoặc tự ý thay đổi trạng thái tài chính.

**FinTwin Live không chỉ là voice chatbot:** Semantic Layer đảm bảo số liệu nhất quán; Financial Profile hiểu người dùng; Decision Engine tính toán phương án; Realtime Agent đưa toàn bộ năng lực đó vào một trải nghiệm hội thoại có thể thực hiện công việc.
