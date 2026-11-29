# Quy trình mock data và DB cho FinTwin Live

## Quyết định sản phẩm

Chỉ dùng dữ liệu tổng hợp do backend tạo cố định; không cần CSV, kết nối ngân hàng, OCR hay dữ liệu cá nhân. Profile và lịch sử giao dịch là dữ liệu nền trong DB để backend và pipeline đọc. Màn người dùng không có profile editor, bộ chọn profile, bảng giao dịch hay nút gọi API kiểm thử.

Các số trong màn hội thoại chỉ xuất hiện như kết quả của một câu hỏi/tool cụ thể. Không coi mock là dữ liệu tài khoản thật hoặc bằng chứng model dự báo chính xác ngoài đời.

## Data source và DB hiện có

Catalog seed trong `services/api/fintwin/seed.py` có bốn bộ cố định:

| `profile_id` | Mẫu tổng hợp | Số dư snapshot | Sàn dự phòng | Giao dịch / 365 ngày |
| --- | --- | ---: | ---: | ---: |
| `standard` | Giữ nguyên fixture cho các tool tài chính hiện tại | 35.000.000 đ | 15.000.000 đ | 1.440 |
| `steady_salary` | Lương ổn định, khoản chi theo lịch | 80.000.000 đ | 30.000.000 đ | 1.467 |
| `variable_income` | Thu nhập biến động, có chi phát sinh | 32.000.000 đ | 15.000.000 đ | 1.475 |
| `tight_budget` | Thu nhập sát chi, quỹ dự phòng thấp | 18.000.000 đ | 5.000.000 đ | 1.456 |

Mỗi profile có 12 tháng hoàn chỉnh từ `2025-11-01` đến `2026-10-31` (365 ngày), trước ngày snapshot `2026-11-28`. Seed version `demo-ledger-v2` tạo **3–5 giao dịch mỗi ngày cho mỗi profile**, tính cả ngày có thu nhập. Bốn bộ lần lượt có 1.440, 1.467, 1.475 và 1.456 dòng; tổng cộng 5.838 dòng nếu tạo đủ cả bốn profile. Số dòng của từng phiên được ghi trong `demo_datasets.transaction_count`. Cách phân bổ theo ngày, category và số tiền dùng seed SHA-256 cố định nên cùng profile/version luôn cho cùng dữ liệu, không dựa vào random của runtime. Tổng thu/chi mỗi tháng theo từng category vẫn giữ nguyên so với fixture trước để metric và forecast không đổi. Mỗi phiên có session ID và bearer token riêng.

| Bảng | Vai trò |
| --- | --- |
| `sessions` | Chủ sở hữu phiên và snapshot/version hiện hành. Danh tính chỉ lấy từ bearer ở server. |
| `financial_snapshots`, `cashflow_items`, `goals` | Profile hiện tại, các dòng tiền dự kiến và mục tiêu; snapshot bất biến. |
| `demo_datasets` | Manifest dataset tổng hợp: profile key, seed version, thời gian, snapshot gốc, số dư mở đầu và số dòng. |
| `ledger_transactions` | Ledger lịch sử tổng hợp ở grain một dòng/giao dịch, với category chuẩn hóa, số VND nguyên dương và chiều thu/chi. |
| `ledger_transaction_semantics` | Một dòng loại nghiệp vụ cho mỗi giao dịch seed mới. Bản ghi cũ có thể suy ra loại từ direction/category. |
| `scenarios`, `drafts`, `plans`, `audit_events` | Kết quả mô phỏng, đề xuất chờ xác nhận, kế hoạch đã lưu và audit. IL04 dùng draft plan/restore đã commit và có plan cùng session. |

Seed tạo session, snapshot, cashflow, goals, manifest và ledger trong cùng transaction. `opening_balance_vnd + tổng thu - tổng chi` phải bằng số dư của snapshot khởi tạo. Seed lặp lại cùng session không được tạo dòng trùng. Hồ sơ classic gồm ledger thu/chi. Phiên expanded có tài khoản mock. Seed dùng nhãn cố định và giữ transcript ngoài ledger.

`ledger_transactions` có grain một dòng cho mỗi giao dịch synthetic, unique theo `(dataset_id, row_key)`. Bảng lưu ngày, `direction` (`income`/`expense`), VND nguyên dương, category và label. Manifest lưu `basis` và `seed_version`. Bảng `ledger_transaction_semantics` bổ sung loại thu hoặc chi hỗ trợ với migration `0003_ledger_semantics`. SQLite có thể tạo bảng bổ sung trên volume cũ. Loại nghiệp vụ không có sẵn ở dòng cũ được suy từ direction/category. Migration `0005_ledger_links` thêm bảng loại mở rộng, tài khoản, cặp chuyển, liên kết hoàn tiền, phải thu và lần thu hồi. Các liên kết dùng dataset và khóa dòng nguồn.

Mart phân tích logic trong `semantic/transaction_mart.py` lấy ledger nguồn và tạo `fact_transaction`, `dim_date`, `dim_category`, `dim_profile` dưới dạng CTE theo session. Fact giữ ID nguồn để đối soát. Các lần join không nhân bản giao dịch. Bảng vật lý, dimension tài khoản và loại giao dịch mở rộng nằm trong phần mục tiêu của [kiến trúc bảy tầng](architecture-intelligence-layers.md).

### Phiên ledger mở rộng

Tạo phiên QA bằng `POST /demo/session` với `ledger_variant: "expanded"`. Standard expanded có 1.447 dòng. Trong số đó có hai vế chuyển 1.000.000 VND cùng ngày, khoản chi và hoàn 200.000 VND, chi hộ 300.000 VND và hai lần thu hồi 100.000 và 200.000 VND. Tổng số dư cuối kỳ khớp snapshot cả theo toàn phiên và theo tổng tài khoản. Classic là mặc định và giữ số dòng trong bảng trên.

## Quy trình sử dụng mock

1. Khi tạo phiên, backend chọn profile `standard` mặc định cho sản phẩm. `profile_id` khác chỉ dùng từ API harness/QA để chạy fixture theo kịch bản; không có bộ chọn profile trong UI.
2. `seed.seed_demo_session()` ghi dataset và profile vào DB. SQLite dùng local demo; PostgreSQL nhận schema qua Alembic đến `0005_ledger_links`.
3. Backend tools xác định session từ bearer rồi tự đọc snapshot/profile hiện hành. Không nhận `session_id` hay `profile_id` từ nội dung model để chọn dữ liệu của người khác.
4. API đọc ledger `/ledger/history` chỉ phục vụ kiểm tra dữ liệu và pipeline nội bộ; frontend sản phẩm không gọi route này.
5. Các tool tiền tải snapshot từ DB và tính ở backend. Lượt text hỏi tổng chi tiêu theo tháng gọi tool metric của phiên, trả số tổng hợp có nhãn synthetic. Profile và forecast được chuẩn bị trong registry đọc nội bộ.

`GET /demo/profiles`, `POST /demo/session` với `profile_id`, và `GET /ledger/history` phục vụ QA/pipeline. `GET /profile` yêu cầu bearer. UI hội thoại nhận câu trả lời tổng hợp. Backend giữ đầy đủ hồ sơ và lịch sử giao dịch.

## Quy trình dữ liệu theo các layer

| Layer | Dùng mock thế nào | Hiện trạng và việc kế tiếp |
| --- | --- | --- |
| L1 — tạo/chuẩn hóa dữ liệu | Seed sinh profile, giao dịch và loại nghiệp vụ nội bộ. | ✅ Mỗi profile có 3–5 dòng/ngày qua 365 ngày. Seed tái lập được, có loại thu nhập theo category và loại chi. Pattern cuối tuần/mùa vụ và DQ report đang mở. |
| L2 — Ledger/Digital Twin | Lưu snapshot, cashflow dự kiến, goals, manifest và giao dịch theo phiên. | ✅ Ledger v2 có 1.440–1.475 dòng theo profile, seed idempotent và đối soát được. Migration đến `0003_ledger_semantics` chạy trên PostgreSQL test. |
| L3 — Semantic metrics | Đọc metric theo session qua schema cố định. | ✅ `query_metric(source="ledger")` có `net_cashflow`, `actual_expense`, `savings_rate`. Chi tiêu hỗ trợ tách nhóm theo ngày hoặc category. `savings_rate` hiện trả 0 khi thu nhập bằng 0. |
| L4 — Forecast/backtest | Dùng các tháng cũ để dự báo tháng sau; chia train/test theo thời gian, giữ các tháng cuối làm holdout. | ✅ Median thu/chi 3 tháng, 9 fold walk-forward và 3 fold cuối holdout, MAE VND; output gắn `basis="synthetic"`/`seed_version`. 1.4k giao dịch không tạo 1.4k nhãn forecast tháng: mỗi profile vẫn chỉ có 12 điểm tháng và tối đa 9 target sau lag 3. Chưa có feature pipeline, seasonal model, cache hay đánh giá thật; `/tools/forecast-cashflow` vẫn là projection ngày riêng. |
| L5 — Personalization | Học sở thích có thể giải thích từ lựa chọn đã xác nhận. | Optimizer dùng hint từ plan đã xác nhận. Draft pending/expired trung lập và replay được tính một lần. Preference có phiên bản và lựa chọn tường minh đang mở. |
| L6 — Simulation/optimization | Các tool tài chính deterministic dùng VND nguyên; optimizer kiểm lại ràng buộc sau khi làm tròn. | MVP đã có. Không để LLM tự tính hoặc quyết định tiền cuối. |
| L7 — Agent/tool routing | Agent gọi tool typed; backend lấy profile/ledger theo bearer và trả kết quả có kiểm chứng. | Local deterministic text route đã nối một số tool; chưa có realtime provider/shared tool catalog và chưa expose profile/metric/forecast. Khi mở rộng, thêm tool typed trong allowlist; lưu vẫn phải qua UI confirm riêng. |

Không tạo bảng feature/cache chỉ để lấp đủ layer. Raw mock ledger là nguồn chuẩn cho aggregate và baseline tái lập được trong code; chỉ persist feature snapshots khi có nhu cầu đo được về hiệu năng hoặc reproducibility. Mỗi kết quả pipeline dựa trên ledger mang `basis="synthetic"` và `seed_version` để truy ra nguồn. Đây là baseline thống kê, chưa phải model ML được train.

### Đối chứng forecast trên mock

`evaluate_ledger_baselines(engine_or_connection, session_id)` chạy phân tích nội bộ, dùng cùng lịch sử tháng hoàn chỉnh và cùng fold như forecast đang phục vụ. Last Value lấy tháng liền trước, Rolling Median lấy ba tháng trước. WAPE chia tổng sai số tuyệt đối cho tổng giá trị thực tuyệt đối. Skill dùng tổng sai số gốc trên cùng folds. Mẫu số bằng 0 trả `None`.

Trên holdout ba tháng của `variable_income`, MAE chi tiêu là 4.333.333 VND với Last Value và 2.000.000 VND với Rolling Median. WAPE tương ứng là 25,49% và 11,76%. Đây là kết quả đối chứng của một hồ sơ synthetic.

Đối chứng chi tiêu ngày trên 28 ngày cuối từ 04/10 đến 31/10/2026. Last Value dùng hôm trước. Seasonal Naive dùng ngày cách 7 ngày. Hai cột là WAPE, càng thấp càng tốt.

| Profile | Last Value | Seasonal Naive 7 ngày |
| --- | ---: | ---: |
| `standard` | 82,28% | 76,55% |
| `steady_salary` | 94,57% | 103,64% |
| `variable_income` | 116,10% | 138,44% |
| `tight_budget` | 79,03% | 138,77% |

Seasonal Naive chỉ có WAPE thấp hơn ở một trong bốn hồ sơ synthetic. Lát này giữ đối chứng ở công cụ đánh giá nội bộ. Các ngày không chi vẫn có trong chuỗi, và WAPE là `None` khi tổng chi holdout bằng 0.

## Kịch bản demo và kiểm thử

Đây là kịch bản QA/API và acceptance cho agent tương lai, không phải nút trên sản phẩm.

`evals/voice-cases.csv` có 30 case hội thoại về tính mức chi, cash/installment/defer, làm rõ input, tự sửa, tham chiếu scenario, xác nhận lưu, ngắt lời, privacy và prompt injection. Bộ eval chưa được chạy với provider thật; các dòng dưới đây là các case liên quan trực tiếp tới demo/API hiện tại.

| Nhóm | Kịch bản | Kết quả mong đợi |
| --- | --- | --- |
| Hội thoại chính | Hỏi tình hình tài chính | Agent gọi tool summary; số tiền đến từ backend snapshot. |
| Backend smoke | Gọi summary, mô phỏng mua 25 triệu trả thẳng, so sánh cash/trả góp/trì hoãn/tối ưu | Endpoint thật trả component allowlist và các scenario dùng chung session/snapshot/horizon. Đây là QA harness, không phải nút sản phẩm. |
| Hội thoại chính | Mô phỏng mua xe trả thẳng 40 triệu, sau đó đổi còn 30 triệu | Gọi lại tool với giá mới; chỉ kết quả của turn mới được hiển thị. |
| Hội thoại chính | Hỏi trả góp 12 tháng với phí 1,5 triệu, kỳ đầu 2026-12-01 | Backend mô phỏng theo đúng tham số; nếu thiếu phí/kỳ đầu thì hỏi lại, không tự đoán. |
| Hội thoại chính | Yêu cầu lưu phương án | Tạo draft → hiện preview → người dùng chạm xác nhận → một DB commit idempotent → receipt/lịch sử có đúng một plan. Lời nói của agent không tự commit. |
| So sánh | Trả thẳng / trả góp / trì hoãn / tối ưu mục tiêu trên cùng horizon | Các scenario cùng session, snapshot và horizon; số liệu đến từ backend. |
| Lỗi input | Trả góp thiếu kỳ hạn/phí/ngày đến hạn đầu | HTTP 422; không tạo scenario hợp lệ và không tự bịa tham số. |
| Cách ly | Scenario không tồn tại hoặc thuộc session khác | HTTP 404, không tiết lộ scenario có thuộc phiên khác hay không. |
| Đồng nhất dữ liệu | So sánh scenario khác horizon hoặc snapshot cũ | HTTP 409; yêu cầu tính lại trên cùng dữ liệu hiện hành. |
| Giao diện | Event sai session/turn/snapshot hoặc type ngoài allowlist | Không render kết quả cũ/không được phép. |

Các API/tool và unit tests hiện có kiểm tra một phần các nhánh này. Chưa có agent thật hoặc browser E2E hoàn chỉnh cho toàn bộ hội thoại; không đánh dấu các kịch bản đó là đã pass nếu chưa chạy đúng lệnh/evidence.

## Không dùng CSV trong luồng này

Không cần upload/import CSV để làm dataset demo. Module parser CSV cũ chưa có route/UI và không tham gia seed, train hay backtest. Không thêm bước upload dữ liệu vào UI. Nếu sau này chủ dự án đổi yêu cầu sang dữ liệu thật, đó là dự án riêng cần consent, validate, retention và luồng draft/confirm; không tự suy ra từ nhu cầu mock hiện tại.
