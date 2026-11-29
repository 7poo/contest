# Kiến trúc bảy tầng (mở rộng) — trạng thái so với code thật

Tài liệu này ghi lại một đề xuất kiến trúc bảy tầng ("Realtime Financial Intelligence System") mà chủ dự án đưa ra ngoài repo, rồi đối chiếu từng tầng với **code/test đang chạy thật hôm nay**, theo đúng nguyên tắc ở `AGENTS.md`: tài liệu sản phẩm là đầu vào, không phải nguồn sự thật — nguồn sự thật là code, test và `docs/api-contract.md`. Coi tài liệu này như một bản đồ roadmap, không phải một báo cáo "đã xong".

Nó mở rộng (không thay thế) `docs/architecture.md`, `docs/codemap.md` và `docs/release-gates.md`. Nếu một mục dưới đây mâu thuẫn với code, code thắng — sửa lại mục này trong cùng lần đổi code, đừng để sau (cùng kỷ luật `codemap.md` đã nêu).

## 1. Bảy tầng và trạng thái hôm nay

| # | Tầng | Vai trò | Trạng thái | Ở đâu trong repo |
| --- | --- | --- | --- | --- |
| L1 | Data Ingestion & Processing | Biến hoá đơn/ảnh giao dịch/giọng nói/CSV thành dữ liệu có cấu trúc, đủ tin cậy | **Một phần** — có parser CSV thuần, chưa có route/UI/OCR | `services/api/fintwin/ingestion/csv_parser.py` (IL03) |
| L2 | Financial Ledger & Digital Twin | Sổ cái: giao dịch, tài khoản, nợ, mục tiêu, ngân sách; snapshot bất biến | **Đã có, ở mức MVP** | `db_schema.py`, `repository.py`, `seed.py` (B03/B04) |
| L3 | Financial Semantic Layer | Định nghĩa sẵn metric (dòng tiền ròng, tỉ lệ tiết kiệm…), query theo ngữ nghĩa thay vì SQL tay | **Module đã có; route code ở working tree, chưa kiểm chứng** | `semantic/registry.py`, `semantic/metrics.yaml`, `app.py` (IL01) |
| L4 | Predictive Intelligence | Dự báo chi tiêu/dòng tiền tương lai từ lịch sử giao dịch thật, có độ bất định | **Prototype tổng hợp** — route code ở working tree chưa kiểm chứng; chưa có lịch sử thật, seasonal model hay cache (xem §5) | `forecasting.py`, `app.py` (IL02) |
| L5 | Personalization | Học mức ưu tiên từ những lần người dùng sửa/chọn phương án | **Helper đã có; route wiring ở working tree, chưa kiểm chứng** | `personalization.py`, `optimizer.py`, `app.py` (IL04) |
| L6 | Simulation & Optimization | "Điều gì xảy ra nếu" + tìm phương án phân bổ tối ưu theo ràng buộc | **Đã có, ở mức MVP** | `finance.py` (`simulate_purchase`, `compare_options`), `optimizer.py` (LP) |
| L7 | Realtime Agent & Experience | Giọng nói, function calling, dựng UI động, điều phối các tầng dưới | **Chưa xây dựng** (kế hoạch ở `docs/release-plan-ai.md`, A01–A07) | `services/api/fintwin/agent/` (chưa tạo) |

Bảy tầng này **là tầng logic**, không bắt buộc bảy service riêng — đúng như bản gốc chủ dự án ghi. Trong repo này chúng sống chung một image API (`Dockerfile.api`), đúng quyết định đã chốt ở `docs/release-plan-ai.md` ("AI adapter... không có service AI độc lập").

## 2. Sơ đồ (đối chiếu với sơ đồ ranh giới tin cậy ở `architecture.md`)

```mermaid
flowchart TB
  L7["L7 — Realtime Agent & Experience (chưa xây dựng)"]
  L6["L6 — Simulation & Optimization\nfinance.py + optimizer.py (ĐÃ CÓ, MVP)"]
  L5["L5 — Personalization (helper có; route wiring chưa kiểm chứng)"]
  L4["L4 — Predictive Intelligence (prototype synthetic; route chưa kiểm chứng)"]
  L3["L3 — Financial Semantic Layer (module có; route chưa kiểm chứng)"]
  L2["L2 — Financial Ledger & Digital Twin\ndb_schema.py + repository.py (ĐÃ CÓ, MVP)"]
  L1["L1 — Data Ingestion (CSV parser có; chưa nối route/UI)"]

  L1 --> L2
  L2 --> L3
  L3 --> L4
  L3 --> L6
  L4 --> L5
  L4 --> L6
  L5 --> L6
  L6 --> L7
  L3 --> L7
```

Mũi tên `L3 → L7` và `L4 → L5 → L6 → L7` không có nghĩa L7 (agent) được phép tự đọc DB hay tự tính tiền — bất biến ở `AGENTS.md` vẫn áp dụng nguyên vẹn: **L7 chỉ gọi tool typed đã được server validate**, không bao giờ tự viết SQL, không tự gọi thẳng vào L2/L3. Semantic Layer (L3) là registry **nội bộ backend**, được các tool ở L6/L4 gọi, **không phải** một cổng truy vấn mới cho LLM — xem §4.

## 3. L1 — Data Ingestion (CSV parser prototype)

Mục tiêu: biến ảnh hoá đơn, sao kê CSV, transcript giọng nói thành giao dịch có cấu trúc trước khi chạm vào Ledger (L2).

- Đã có `ingestion/csv_parser.py` và test parser: CSV được parse thành candidate rows cùng danh sách dòng bị loại có lý do. Parser là pure module, chưa được gọi từ HTTP route hoặc UI; chưa đưa dữ liệu vào profile draft flow.
- CSV vẫn là **input không tin cậy** theo bất biến ở `AGENTS.md`: mọi dữ liệu phải qua validate ở server boundary. OCR/ảnh và transcript voice chưa được nối vào L1.
- **Đề xuất owner:** Backend/data (không phải Finance) — vì đây là một con đường ghi *vào* Ledger giống `POST /profile/drafts`, không phải phép toán tài chính thuần. Agent (L7) chỉ được hỏi lại khi dữ liệu trích xuất chưa đủ tin cậy, không bao giờ tự quyết định số tiền cuối.
- **Vẫn đi qua draft → xác nhận UI → commit** như mọi ghi dữ liệu khác — OCR/CSV parse ra một *đề xuất* giao dịch, không tự commit thẳng vào `financial_snapshots`.
- Việc này KHÔNG có trong `docs/release-gates.md` hiện tại (G0–G6) — nếu triển khai, cần thêm một gate mới hoặc ghi rõ vào G2 "Dữ liệu và ghi", không được tự nhận là đã PASS một gate đang đo thứ khác.

## 4. L3 — Financial Semantic Layer (module nội bộ đã có)

Đã có `semantic/metrics.yaml`, `semantic/registry.py` và 16 test: registry định nghĩa `net_cashflow`, `actual_expense`, `savings_rate`; validate metric/filter/period trước khi dùng SQLAlchemy Core có bind parameters. Working tree hiện có code cho route `POST /tools/query-metric`, nhưng test route chưa được chạy/ghi nhận nên chưa tính là hoàn tất. Chưa có AI tool integration. Category hiện match theo label vì schema chưa có cột category chuẩn hoá.

Ý tưởng gốc: định nghĩa sẵn entity/dimension/measure/metric, cho phép "truy vấn theo ngữ nghĩa" thay vì để model tự viết SQL — tương tự cách tiếp cận của dbt MetricFlow.

Điểm cần làm rõ cho repo này, để không chồng lấn với ranh giới AI đã chốt ở `docs/release-plan-ai.md`:

- **Semantic Layer không phải là một tool mới gọi được từ model với SQL/filter tự do.** Model vẫn chỉ được gọi 5 tool đã allowlist (`get_financial_summary`, `simulate_purchase`, `compare_options`, `optimize_goals`, `create_plan_draft`) hoặc tool mới cùng kiểu — mỗi tool có schema cố định. Semantic Layer là **lớp nội bộ** mà các tool đó gọi xuống để lấy một con số đã định nghĩa (vd. `actual_expense`, `savings_rate`) từ Ledger, thay vì mỗi tool tự viết lại công thức.
- MVP đề xuất (đúng như quy mô "ba ngày" trong bản gốc): một file YAML định nghĩa measures/metrics (tên, công thức, đơn vị VND/tỉ lệ) + một Python metric registry đọc YAML đó + hàm `query_metric(metric, filters, period)` sinh SQL **đã tham số hoá** (không string-format trực tiếp từ input — tránh SQL injection từ filter do input không tin cậy tạo ra) chạy qua cùng Engine SQLAlchemy mà `repository.py` đang dùng.
- Không cần dbt/Cube thật cho MVP; chỉ cần đủ để hai-ba metric đầu (dòng tiền ròng, chi tiêu thực tế theo category, tỉ lệ tiết kiệm) trả đúng số so với tính tay trên fixture demo — cùng kỷ luật "tính tay đối chiếu trước khi tin solver/registry" mà `optimizer.py` (B06) đã áp dụng.
- **Đề xuất owner:** Finance (mở rộng từ `finance.py`), vì đây là lớp tính toán/công thức, không phải routing hay auth.

## 5. L4 — Predictive Intelligence (prototype tổng hợp) — phân biệt với cái đã có

Dễ nhầm nhất: `finance.cashflow()` **đã** "chiếu" (project) số dư tương lai — nhưng đó là phép **cộng dồn xác định** từ các `CashItem` đã biết (lương, chi tiêu định kỳ đã khai báo), không phải dự báo thống kê/ML từ lịch sử giao dịch thật. IL02 hiện có `forecast_cashflow(snapshot, horizon_date)`: tái sử dụng cashflow làm median và thêm p10/p90 tổng hợp; `basis` luôn là `synthetic`. Working tree có code route `POST /tools/forecast-cashflow`, chưa có test evidence cho route; cũng chưa có seasonal model, cache hay lịch sử giao dịch thật. Hai thứ khác nhau:

| | Đã có (`finance.cashflow`) | Đề xuất mới (L4) |
| --- | --- | --- |
| Input | Danh sách `CashItem` người dùng tự khai (recurrence) | Lịch sử giao dịch thật từ L1/L2 |
| Phép tính | Cộng dồn số học, xác định (deterministic) | Baseline theo mùa vụ, hồi quy, hoặc LightGBM nếu đủ dữ liệu |
| Kết quả | Một con số chính xác mỗi ngày | Một khoảng (median + quantile bất định) |
| Ai được tin số cuối | Server, luôn | Vẫn server — nhưng là một **ước lượng**, phải hiển thị kèm khoảng bất định, không bao giờ trình bày như số đã xác nhận |

Vì MVP demo dùng dữ liệu giả lập (fixture 35 triệu/15 triệu, không phải lịch sử giao dịch thật dài hạn), L4 **phụ thuộc L1 đã có dữ liệu thật** để có ý nghĩa — làm L4 trước khi có L1 sẽ chỉ là forecast trên dữ liệu tổng hợp, phải ghi rõ "NOT RUN trên dữ liệu thật" giống cách `release-plan-ai.md`'s A01.3 xử lý khi thiếu credential, không được báo cáo như đã đo thật.

- Chạy trước và cache theo snapshot_id (đúng ý "chạy trước, lưu kết quả để hội thoại không chậm" trong bản gốc) — không train/tính lại feature trong lúc đang hội thoại giọng nói thật.
- **Đề xuất owner:** Finance.

## 6. L5 — Personalization (helper module đã có, chưa nối API)

IL04 có `personalization.py` đọc draft history và tính `priority_hint` xác định; `optimizer.optimize_goals()` nhận hint tuỳ chọn và giữ tương thích ngược khi không truyền. Working tree có code gọi history reader rồi truyền hint từ route optimize-goals; test mới đang nằm trong diff nhưng chưa có kết quả chạy được ghi nhận, nên chưa tính là personalization live đã xác minh.

Vòng lặp: quan sát hành vi (người dùng sửa category, chọn phương án trả góp thay vì trả thẳng, điều chỉnh priority của goal) → cập nhật trọng số ưu tiên → lần đề xuất sau phản ánh đúng mức ưu tiên đó.

- MVP: behavioral scoring đơn giản (đếm/trọng số các lựa chọn đã xác nhận — tức **chỉ đọc từ `plans`/`drafts` đã commit, không đọc transcript thô**), chưa cần Reinforcement Learning (dữ liệu tương tác ban đầu quá ít, đúng như bản gốc tự nhận định).
- **Ranh giới bắt buộc, không khác gì các layer khác:** điểm ưu tiên cá nhân hoá là **input cho** `optimizer.py` (vd. trọng số goal), không bao giờ là **output** quyết định tiền cuối — `optimizer.py` vẫn luôn tái xác minh bằng số nguyên sau khi solver trả (B06.2), bất kể trọng số đến từ đâu.
- Không ghi bất cứ gì vào `audit_events` ngoài allowlist đã có (`draft_id`, `scenario_id`, `scenario_kind`, `plan_id`, `previous_plan_id`, `reason`) — một "hồ sơ hành vi" chi tiết hơn phải sống ở bảng riêng, không lách qua audit log.
- **Đề xuất owner:** Finance.

## 7. L6 — Simulation & Optimization (đã có, MVP) — không viết lại, chỉ làm sâu hơn

`finance.simulate_purchase`/`compare_options` (B05) đã là Simulation. `optimizer.py` (B06) đã là Optimization — LP hai pha (SciPy `linprog`/HiGHS), làm tròn VND nguyên rồi tái xác minh bằng số nguyên (xem `docs/codemap.md`). Đây **không phải chỗ trống cần lấp**, mà là chỗ cân nhắc kỹ trước khi đổi:

- Bản gốc đề xuất Google OR-Tools (LP/MIP). `optimizer.py` hiện dùng SciPy `linprog` cho bài toán **liên tục** (tỉ lệ cấp vốn `y_g ∈ [0,1]`) và đã được kiểm tay bắt một lỗi scaling thật (xem `codemap.md`, B06). Chỉ chuyển sang OR-Tools/MIP **nếu** có một ràng buộc thật sự cần biến **nguyên/nhị phân** (vd. "chọn đúng một trong N phương án", "có mua hay không — có/không") mà LP liên tục không biểu diễn được — không đổi solver chỉ vì bản gốc liệt kê OR-Tools; đây đúng tinh thần "không thiết kế cho giả thuyết tương lai" khi solver hiện tại đã có test + một lỗi thật đã bắt được.
- Nếu một nhu cầu MIP thật xuất hiện (vd. L5 Personalization muốn optimizer chọn *một* gói phương án rời rạc), thêm nó như một **bài toán con riêng**, gọi OR-Tools CP-SAT, không thay thế `_solve_lp()` đang chạy đúng cho phần liên tục.
- **Đề xuất owner:** Finance (đã là owner `optimizer.py`/`finance.py` theo `AGENTS.md`).

## 8. L7 — Realtime Agent (chưa xây dựng, đã có kế hoạch riêng)

Không lặp lại nội dung — xem `docs/release-plan-ai.md` (A01–A07). Bổ sung duy nhất liên quan tới các tầng mới: khi A03 (tool router) được xây, danh sách tool allowlist có thể cần thêm (vd. `get_forecast`, `query_metric` phiên bản an toàn cho model) — bất kỳ tool mới nào theo layer này phải tuân đúng "Ranh giới bắt buộc" đã có trong `release-plan-ai.md` (không tự tính tiền cuối, không chọn session ID, không có tool confirm) trước khi được thêm vào đó.

## 9. Việc gì KHÔNG đổi

Toàn bộ bất biến ở `AGENTS.md` ("Non-negotiable invariants") áp dụng y nguyên cho bảy tầng này, không có ngoại lệ cho "đây là ML/forecast nên khác":

- Một con số dự báo (L4), một điểm ưu tiên cá nhân hoá (L5), hay một gợi ý tối ưu (L6) đều chỉ là **input cho một draft** — không bao giờ tự commit, không bao giờ bỏ qua bước xác nhận UI rõ ràng.
- LLM (L7) không bao giờ tự tính tiền cuối hay tự chọn session ID, kể cả khi có Semantic Layer/Predictive Engine đứng sau hỗ trợ nó.
- Dữ liệu từ L1 (ảnh, CSV, giọng nói) vẫn luôn là input không tin cậy, validate ở biên server.
- `docs/codemap.md` chỉ được cập nhật khi **code thật tồn tại** — tài liệu này (roadmap) không phải lý do để thêm mục vào `codemap.md` trước khi có code.

## 10. Việc tiếp theo

Các bước triển khai cụ thể (file dự kiến, thứ tự phụ thuộc, tiêu chí đạt) nằm ở `docs/release-plan-intelligence.md` — tài liệu này chỉ trả lời "tầng nào, ở đâu, ai sở hữu, cái gì không được đổi"; không lặp lại kế hoạch từng bước ở đây để tránh hai nguồn có thể lệch nhau.
