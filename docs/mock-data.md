# Quy trình mock data và DB cho FinTwin Live

## Quyết định sản phẩm

Chỉ dùng dữ liệu tổng hợp do backend tạo cố định; không cần CSV, kết nối ngân hàng, OCR hay dữ liệu cá nhân. Profile và lịch sử giao dịch là dữ liệu nền trong DB để backend đọc. Màn bắt đầu có bộ chọn một trong bốn nhân vật giả lập; không có profile editor, bảng giao dịch hay nút gọi API kiểm thử.

Các số trong màn hội thoại chỉ xuất hiện như kết quả của một câu hỏi/tool cụ thể. Không coi mock là dữ liệu tài khoản thật hoặc bằng chứng model dự báo chính xác ngoài đời.

## Data source và DB hiện có

Catalog seed trong `services/api/fintwin/seed.py` có bốn bộ cố định:

| `profile_id` | Mẫu tổng hợp | Số dư snapshot | Sàn dự phòng | Giao dịch / 365 ngày |
| --- | --- | ---: | ---: | ---: |
| `standard` | Giữ nguyên fixture cho các tool tài chính hiện tại | 35.000.000 đ | 15.000.000 đ | 1.440 |
| `steady_salary` | Lương ổn định, khoản chi theo lịch | 80.000.000 đ | 30.000.000 đ | 1.467 |
| `variable_income` | Thu nhập biến động, có chi phát sinh | 32.000.000 đ | 15.000.000 đ | 1.475 |
| `tight_budget` | Thu nhập sát chi, quỹ dự phòng thấp | 18.000.000 đ | 5.000.000 đ | 1.456 |

## Nhân vật demo và quan hệ

Giao diện ánh xạ bốn profile trên thành bốn nhân vật chỉ dùng cho demo:

| Nhân vật | `profile_id` | Quan hệ demo |
| --- | --- | --- |
| An | `standard` | Bạn trong `Nhóm bạn Demo` |
| Bình | `steady_salary` | Bạn trong `Nhóm bạn Demo` |
| Chi | `variable_income` | Bạn trong `Nhóm bạn Demo` |
| Dũng | `tight_budget` | Bạn trong `Nhóm bạn Demo` |

Chọn nhân vật sẽ tạo session với đúng `profile_id`; snapshot và ledger của từng người không gộp với nhau. Khi mở demo chia hóa đơn, nhóm có thể chọn 2–4 người, người trả và chủ món. Bill lưu ID giả lập `person_an`, `person_binh`, `person_chi`, `person_dung`; tên và quan hệ chỉ là fixture giao diện, không tạo user/account thật. Phân bổ và khoản phải thu vẫn được tính, xác nhận và lưu theo session của người trả.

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

Mart phân tích logic trong `semantic/transaction_mart.py` lấy ledger nguồn và tạo `fact_transaction`, `dim_date`, `dim_category`, `dim_profile` dưới dạng CTE theo session. Fact giữ ID nguồn để đối soát. Các lần join không nhân bản giao dịch. PostgreSQL đã có star schema vật lý và refresh thủ công. Xem [đặc tả L2–L7](architecture-intelligence-layers.md).

### Phiên ledger mở rộng

Workspace có mục **Bắt đầu demo chia hóa đơn** để tạo phiên expanded. Bill lấy khoản chi đủ điều kiện từ dữ liệu seed của đúng phiên. Đối soát nhận các dòng thu/chi giả lập qua form có cấu trúc. Các dòng đã xác nhận tham gia metric và baseline, còn manifest và `/ledger/history` giữ ledger seed để đối chiếu fixture. [Luồng bill và đối soát](architecture.md#4-chia-hóa-đơn-và-đối-soát)

Tạo phiên QA bằng `POST /demo/session` với `ledger_variant: "expanded"`. Standard expanded có 1.447 dòng. Trong số đó có hai vế chuyển 1.000.000 VND cùng ngày, khoản chi và hoàn 200.000 VND, chi hộ 300.000 VND và hai lần thu hồi 100.000 và 200.000 VND. Tổng số dư cuối kỳ khớp snapshot cả theo toàn phiên và theo tổng tài khoản. Classic là mặc định và giữ số dòng trong bảng trên.

## Bối cảnh hồ sơ v2 (đã triển khai, 02/12/2026)

Snapshot chỉ có số dư, quỹ dự phòng, khoản thu chi định kỳ và mục tiêu. Để đánh giá rủi ro và hoạch định, mỗi phiên demo còn có **bối cảnh hồ sơ** gắn theo phiên (không gắn theo snapshot, nên sửa số dư qua bản nháp không làm mất nó). Tất cả là dữ liệu hư cấu trong `services/api/fintwin/seed_context.py`, khai báo (`declared`), không phải dữ liệu thật. Migration `0011_profile_context` và `db_schema.py` tạo các bảng sau.

| Bảng | Nội dung |
| --- | --- |
| `profile_context` | Một dòng mỗi phiên: số người có thu nhập, số con và cha mẹ phụ thuộc, cách sống (`alone`/`with_partner`/`with_family`), loại thu nhập, độ ổn định (`stable`/`variable`/`irregular`), số nguồn thu, khẩu vị rủi ro. |
| `profile_debts` | Khoản vay, thẻ tín dụng, trả góp: dư nợ, tiền trả mỗi tháng, lãi suất năm theo điểm cơ bản (950 = 9,5%), số tháng còn lại, ngày đến hạn, và `ledger_category` nếu ledger đã ghi khoản trả đó. |
| `profile_assets` | Tài sản ngoài số dư tài khoản thanh toán của snapshot: tiết kiệm kỳ hạn, vàng, chứng khoán, bất động sản, khác; kèm tính thanh khoản (`immediate`/`days`/`locked`) và ngày đáo hạn. |
| `profile_insurance` | Bảo hiểm đang có (y tế, nhân thọ, tai nạn, xe, nhà) và phí năm. Không có dòng nghĩa là chưa có. |
| `profile_annual_obligations` | Khoản trả theo năm (học phí, Tết, thuế tạm nộp, bảo dưỡng): số tiền, tháng đến hạn, thiết yếu hay không. |
| `profile_life_events` | Sự kiện dự kiến (mua nhà, kết hôn, sinh con, học, đổi việc, khác): ngày dự kiến và chi phí ước tính nếu có. |
| `ledger_counterparties`, `ledger_transaction_counterparties` | Bên nhận bằng **bí danh hư cấu** ("Chủ nhà", "Quán cơm Bà Tư", "Công ty"), loại `person`/`merchant`/`utility`/`bank`/`employer`/`client`/`institution`. Gắn vào dòng ledger qua bảng phụ, nên `ledger_transactions` giữ nguyên grain. Chuyển nội bộ và hoàn tiền không gắn bên nhận. Không lưu tên thật, số tài khoản hay số điện thoại. |

Câu chuyện từng nhân vật, được chọn để khớp ledger của chính nhân vật đó:

| Nhân vật | Hộ gia đình | Nợ | Tài sản ngoài số dư | Bảo hiểm | Ghi chú |
| --- | --- | --- | --- | --- | --- |
| An (`standard`) | Một mình, lương ổn định, không phụ thuộc | Không | Tiết kiệm kỳ hạn 30 triệu (khóa đến 01/03/2027), quỹ mở 10 triệu | BHYT | Hồ sơ khai chi thiết yếu 12 triệu/tháng nhưng ledger chi 18 triệu/tháng; giữ nguyên vì `standard` là fixture của các tool tài chính. Phần đánh giá nêu chỗ lệch này ở `data_gaps`. |
| Bình (`steady_salary`) | Có vợ/chồng cùng thu nhập, 1 con | Vay nhà 760 triệu, trả 8 triệu/tháng, 9,5%, còn 180 tháng | Tiết kiệm 120 triệu (khóa), vàng 40 triệu, căn nhà 1,3 tỷ | BHYT gia đình, nhân thọ, bảo hiểm nhà vay | Tiền trả vay nằm trong dòng "nhà ở" 8 triệu của ledger (`ledger_category = housing`). |
| Chi (`variable_income`) | Làm tự do, thu nhập không đều từ 3 khách, nuôi cha mẹ | Không | Tiết kiệm linh hoạt 15 triệu, vàng 10 triệu | Chỉ BHYT | Thuế tạm nộp 3 triệu mỗi quý. |
| Dũng (`tight_budget`) | Một mình, nhận trợ cấp gia đình | Thẻ tín dụng 5 triệu (28%/năm), vay học phí 24 triệu | Tiết kiệm 3 triệu | BHYT sinh viên | Khoản trả thẻ nằm trong danh mục `lifestyle`, khoản trả vay học phí nằm trong `education`. |

Một khoản nợ có `ledger_category` nghĩa là ledger đã ghi tiền trả đó trong danh mục ấy, nên tính dòng tiền thực tế từ ledger không cộng thêm lần hai. Test kiểm tra tiền trả mỗi tháng không vượt tổng danh mục đó trong tháng cuối của lịch sử. Mục `goals.funded_vnd` của snapshot là phần đã dành cho mục tiêu từ tiền đang có, không phải tài sản cộng thêm.

Còn mở: ledger classic chưa có dòng `debt_principal_repayment` riêng cho các khoản nợ trên (tiền trả đang nằm lẫn trong danh mục chi); sửa mock để tách riêng cần đổi tổng ledger và số dư mở đầu của cả bốn hồ sơ, nên chưa làm.

## Quy trình sử dụng mock

1. Người dùng chọn nhân vật demo trên màn bắt đầu. Lựa chọn ánh xạ tới một trong bốn `profile_id`; mặc định là An/`standard`.
2. `seed.seed_demo_session()` ghi dataset và profile vào DB. Local dùng SQLite. Compose dùng PostgreSQL và Alembic.
3. Backend tools xác định session từ bearer rồi tự đọc snapshot/profile hiện hành. Không nhận `session_id` hay `profile_id` từ nội dung model để chọn dữ liệu của người khác.
4. API đọc ledger `/ledger/history` chỉ phục vụ kiểm tra dữ liệu và pipeline nội bộ; frontend sản phẩm không gọi route này.
5. Các tool tiền tải snapshot từ DB và tính ở backend. Lượt text hỏi tổng chi tiêu theo tháng gọi tool metric của phiên, trả số tổng hợp có nhãn synthetic. Profile và forecast được chuẩn bị trong registry đọc nội bộ.

`GET /demo/profiles`, `POST /demo/session` với `profile_id`, và `GET /ledger/history` phục vụ QA/pipeline. `GET /profile` yêu cầu bearer. UI hội thoại nhận câu trả lời tổng hợp. Backend giữ đầy đủ hồ sơ và lịch sử giao dịch.

## Quy trình dữ liệu theo các tầng L2–L7

Seed thuộc bước chuẩn bị. Mở rộng kịch bản bằng hồ sơ gốc, giả định và kết quả kỳ vọng trong lúc sử dụng workflow.

| Layer | Dùng mock thế nào | Hiện trạng và việc kế tiếp |
| --- | --- | --- |
| L1 — Data generation | Tạo fixture tổng hợp cố định và gắn vào phiên. | ✅ Bốn profile, 365 ngày, seed tái lập; L1 hoàn tất trong phạm vi demo. Không cần import/OCR. |
| L2 — Ledger/Digital Twin | Lưu snapshot, cashflow dự kiến, goals, manifest và giao dịch theo phiên. | ✅ Schema, ledger và migration hiện hành đến `0009`; SQLite local và PostgreSQL test. Backup/restore và đối soát DWH không phải yêu cầu demo. |
| L3 — Semantic metrics | Đọc metric theo session qua schema cố định. | ✅ Năm metric typed, nhóm thu/chi theo tháng; chỉ đọc seed và dòng đối soát đã xác nhận cùng session. Category planned/ledger vẫn dùng hai bộ mã tương ứng. |
| L4 — Forecast/backtest | Dùng các tháng cũ để dự báo tháng sau; chia train/test theo thời gian, giữ các tháng cuối làm holdout. | ✅ Median thu/chi 3 tháng, 9 fold walk-forward và 3 fold cuối holdout, MAE VND; output gắn `basis="synthetic"`/`seed_version`. 1.4k giao dịch không tạo 1.4k nhãn forecast tháng: mỗi profile vẫn chỉ có 12 điểm tháng và tối đa 9 target sau lag 3. Chưa có feature pipeline, seasonal model, cache hay đánh giá thật; `/tools/forecast-cashflow` vẫn là projection ngày riêng. |
| L5 — Hồ sơ | Mỗi phiên chọn một nhân vật/profile giả lập. | ✅ An/standard, Bình/steady_salary, Chi/variable_income, Dũng/tight_budget. Planning đọc snapshot, goal, reserve và ưu tiên/receipt đúng phiên; không học thói quen dài hạn. |
| L6 — Simulation/optimization | Các tool tài chính deterministic dùng VND nguyên; optimizer kiểm lại ràng buộc sau khi làm tròn. | ✅ Planning và bill split 2–4 người trong `Nhóm bạn Demo`; tên/quan hệ chỉ là fixture UI, phân bổ lưu participant ID theo session. Không thanh toán/chuyển tiền thật. |
| L7 — Agent/tool routing | Agent gọi tool typed. Backend lấy profile và ledger theo bearer. | Text gateway đã nối intent chi tiêu và planning nhiều lượt. Forecast ledger đi vào planning stress. Voice provider còn mở. Ghi tài chính cần UI confirm riêng. |

Ledger là nguồn của aggregate và baseline tái lập. Kết quả đọc ledger mang `basis="synthetic"` và `seed_version`. Phạm vi MVP giữ baseline thống kê hiện có. [Checklist MVP](release-plan-intelligence.md)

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

Các kịch bản dưới đây dùng để kiểm tra API và luồng hội thoại.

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

Browser E2E local đã kiểm luồng planning qua text đến receipt và reload. Đối chiếu từng nhánh demo với bằng chứng ở [HANDOFF](../HANDOFF.md) và [release gates](release-gates.md).

## Không dùng CSV trong luồng này

Không cần upload/import CSV để làm dataset demo. Module parser CSV cũ chưa có route/UI và không tham gia seed, train hay backtest. Không thêm bước upload dữ liệu vào UI. Nếu sau này chủ dự án đổi yêu cầu sang dữ liệu thật, đó là dự án riêng cần consent, validate, retention và luồng draft/confirm; không tự suy ra từ nhu cầu mock hiện tại.
