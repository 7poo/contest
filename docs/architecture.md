# FinTwin Live — Kiến trúc sản phẩm và luồng demo

## 1. Trải nghiệm cần chứng minh

**Luồng demo chính: người dùng nói một mục tiêu tài chính, cùng trợ lý làm rõ điều kiện, so phương án và lưu kế hoạch đã chọn.** Ví dụ: “Tôi muốn mua nhà trong hai năm, vẫn đi du lịch mỗi năm và giữ nguyên quỹ dự phòng.” Agent đọc hồ sơ trong DB, hỏi những dữ kiện còn thiếu và gọi tool để tính. Workspace hiển thị phương án và tác động lên mục tiêu. Người dùng đổi một điều kiện, xem kết quả mới và nhấn xác nhận. Sau khi tải lại trang, kế hoạch vẫn còn.

Hồ sơ tài chính được xây dựng dần từ lịch sử giao dịch và thông tin người dùng xác nhận trong hội thoại. Chia hóa đơn là luồng demo thứ hai để chứng minh khả năng đi từ dữ liệu nhập vào đến ghi nhận phải thu. Trên màn hình chính, người dùng thấy câu hỏi, kết quả liên quan và bản nháp cần duyệt. Hồ sơ và ledger chi tiết ở backend. Workspace hiển thị **Hồ sơ mẫu** xuyên suốt phiên demo. Metadata vẫn giữ nguồn synthetic và giới hạn của dự báo.

Các sơ đồ và workflow dưới đây mô tả kiến trúc mục tiêu. Phần 7 đối chiếu các khả năng với repo hiện tại.

## 2. Cấu trúc hệ thống mục tiêu

Dùng React/Vite cho workspace và FastAPI dạng modular monolith cho backend. Bảy tầng là nhóm trách nhiệm. Workflow gọi trực tiếp các capability cần thiết theo từng bước. PostgreSQL lưu nghiệp vụ và cung cấp mô hình phân tích bằng SQL views. Chọn SQLAlchemy và SQL để bắt đầu, sau đó đánh giá nhu cầu dbt khi khối lượng transformation tăng.

```mermaid
flowchart LR
  U["Người dùng · text, mic, ảnh"] --> W["Workspace · hội thoại, kết quả, preview"]
  W -->|"Yêu cầu theo phiên"| L7["L7 · Điều phối workflow"]
  W -->|"Xác nhận bản nháp"| L6["L6 · Dịch vụ nghiệp vụ và quyết định"]
  L7 -->|"Nhập ảnh hóa đơn"| L1["L1 · Tiếp nhận và chuẩn hóa"]
  L7 -->|"Câu hỏi tài chính"| L3["L3 · Truy vấn metric"]
  L7 -->|"Hỏi bổ sung thông tin"| L5["L5 · Hồ sơ và ưu tiên"]
  L7 -->|"Mô phỏng, tối ưu, tạo draft"| L6
  Seed["Job chuẩn bị dữ liệu demo"] --> Ops[("L2 · PostgreSQL operational")]
  L1 -->|"Dữ liệu staging"| Ops
  L6 -->|"Snapshot, draft, commit sau xác nhận"| Ops
  Ops -->|"Giao dịch đã ghi nhận"| Mart[("L2 · PostgreSQL analytics")]
  Mart --> L3
  Mart --> L4["L4 · Baseline và forecast có phiên bản"]
  L3 --> L5
  L5 -->|"Hồ sơ và ưu tiên đã xác nhận"| L6
  L4 -->|"Dòng tiền dự kiến và giả định"| L6
  L6 -->|"Phương án, trade-off, receipt"| W
```

### L1–L7 và đầu ra cần dùng

| Tầng | Trách nhiệm | Đầu ra |
| --- | --- | --- |
| **L1 · Data Ingestion & Integration** | Chuẩn hóa dữ liệu có cấu trúc, ý khai báo hoặc kết quả đọc hóa đơn. Kiểm tra trường, ngày, số tiền, nguồn và trùng lặp. | Bản staging có lineage cho nghiệp vụ xác thực và đưa vào draft. |
| **L2 · Financial Data Platform** | Quản lý ledger, số dư, tài khoản, phải thu, goals, snapshot, workflows, drafts và plans. Cung cấp star schema phục vụ truy vấn. | Trạng thái nghiệp vụ theo phiên, facts/dimensions có grain và đối soát rõ ràng. |
| **L3 · Financial Semantic Layer** | Định nghĩa metric, bộ lọc, nhóm, kỳ và phạm vi truy cập. | Số tổng hợp, nhóm chi tiêu, so sánh và dữ liệu có schema cho workspace. |
| **L4 · Forecast & Evaluation** | Đọc lịch sử theo cutoff, đánh giá baseline và tạo dữ liệu dòng tiền cho kế hoạch. | Forecast theo kỳ, nguồn, phiên bản, giả định và bằng chứng kiểm định. |
| **L5 · Financial Profile & Preferences** | Kết hợp dữ liệu quan sát, thông tin khai báo đã xác nhận và lịch sử lựa chọn. Xác định dữ kiện còn thiếu. | Hồ sơ có phiên bản, provenance theo trường, mục tiêu và giới hạn người dùng đặt. |
| **L6 · Business & Decision Services** | Chia và đối soát hóa đơn, lập mục tiêu, mô phỏng, tối ưu và kiểm tra rủi ro. | Phương án, lý do khả thi hoặc thiếu hụt, preview đã đối soát để xác nhận. |
| **L7 · Agent & Workflow Orchestration** | Giữ trạng thái từng nhiệm vụ, hỏi phần còn thiếu, chọn tool typed và hiển thị kết quả. | Hội thoại nhiều lượt, bản nháp, event workspace và thông báo kết quả ghi. |

## 3. Dữ liệu demo, mô hình phân tích và hồ sơ

### Dữ liệu chuẩn bị trước, trạng thái riêng theo phiên

Tạo bộ dữ liệu demo **một lần cho mỗi seed version** khi chuẩn bị môi trường. Tái sử dụng bốn hồ sơ và lịch sử giao dịch đã có trong repo. Khi mở phiên, backend gắn phiên với template lịch sử bất biến. Backend tạo snapshot, mục tiêu, workflow và không gian ghi nghiệp vụ riêng cho phiên. Giao dịch mới của phiên nằm trong phần dữ liệu riêng. Truy vấn hiệu lực chỉ kết hợp template đã gắn với dữ liệu riêng của phiên đã xác thực. Hai phiên có thể dùng chung template và có kết quả khác nhau sau khi xác nhận các thay đổi riêng.

L1 xử lý dữ liệu giao dịch có cấu trúc và dữ kiện thu từ text. Mở adapter ảnh hóa đơn khi làm luồng bill. Hỗ trợ dữ liệu nguồn mới theo hợp đồng ingestion riêng. CSV/Excel, ảnh lịch sử ngân hàng và đồng bộ ngân hàng là các khả năng mở rộng. Bản demo giữ quyết định dùng dữ liệu mẫu, với provenance rõ cho cả dữ liệu ban đầu và dữ liệu người dùng sửa trong phiên.

### PostgreSQL operational và analytics

Operational giữ dữ liệu chuẩn để ghi và đối soát. Analytics là mô hình đọc phát sinh từ giao dịch đã xác nhận. Chọn SQL views cho lát đầu để câu hỏi ngay sau commit thấy số mới. Bảng tổng hợp hoặc artifact chạy nền phải mang phiên bản đầu vào. Nếu chưa theo kịp phiên bản vừa ghi, backend trả trạng thái cần cập nhật hoặc đọc nguồn nhất quán trước khi báo số.

| Fact mục tiêu | Grain | Vai trò |
| --- | --- | --- |
| `fact_transactions` | Một chuyển động tiền mặt đã ghi nhận trong tài khoản | Dùng ngày, tài khoản, chủ sở hữu, danh mục, loại nghiệp vụ và mã nguồn để truy vết. |
| `fact_daily_cashflow` | Một phiên/chủ sở hữu mỗi ngày trong phạm vi hợp nhất | Thu nhập thực, chi tiêu ròng và dòng tiền ròng được đo riêng. Chuyển nội bộ triệt tiêu ở cấp hợp nhất. |
| `fact_goal_snapshot` | Một mục tiêu tại một phiên bản snapshot | Tiến độ và số tiền cần đạt. Lấy snapshot hiệu lực để truy vấn số dư tại một thời điểm. |
| `fact_budget_actual` | Một phiên/chủ sở hữu, danh mục và tháng ngân sách | So budget và actual theo kỳ. Triển khai khi có workflow lưu budget. |

Dùng `dim_date`, `dim_category`, `dim_account` và dimension chủ sở hữu. `dim_merchant` chỉ cần khi nguồn có thông tin merchant tin cậy. Giữ khóa giao dịch nguồn và snapshot để đối soát. Mọi phép join phải giữ grain, tránh nhân bản và đối soát tổng VND với ledger. Backend xác định owner từ phiên và bind điều kiện scope lên cả dữ liệu operational và analytics. Chi tiết mapping và kiểm chứng nằm trong [kiến trúc bảy tầng](architecture-intelligence-layers.md).

### Hồ sơ xây dựng trong hội thoại

Hồ sơ gồm thu nhập, chi tiêu, tài sản, nghĩa vụ, quỹ dự phòng, ưu tiên và mục tiêu. L5 giữ nguồn và độ phủ theo trường. Một khoản chuyển đều 3 triệu có thể là thuê nhà, trả nợ hoặc chuyển nội bộ. Hệ thống ghi đây là dữ kiện quan sát và hỏi người dùng xác nhận ý nghĩa. Nghĩa vụ ở nơi khác vẫn là **chưa biết** nếu chưa có dữ liệu. Một lựa chọn chưa xác nhận chỉ thuộc workflow hiện tại.

Thông tin khai báo chỉ trở thành hồ sơ hiệu lực sau preview và xác nhận. Hồ sơ đã xác nhận tạo snapshot mới. Plan hoặc kết quả dự báo bám theo snapshot và phiên bản dữ liệu của nó. Workflow đang mở trên phiên bản cũ phải tính lại trước khi đưa preview mới.

## 4. Luồng demo chính — Hoạch định tài chính nhiều lượt

```mermaid
sequenceDiagram
  actor U as Người dùng
  participant A as L7 Workflow
  participant P as L5 Hồ sơ
  participant M as L3 Metrics
  participant F as L4 Forecast
  participant O as L6 Planning
  participant D as L2 Database
  U->>A: Muốn mua nhà trong 24 tháng, vẫn đi du lịch
  A->>P: Lấy hồ sơ và mục cần hỏi
  P->>D: Đọc snapshot và ưu tiên đã xác nhận
  A->>M: Đọc thu, chi và độ phủ lịch sử
  M->>D: Truy vấn analytical model theo scope
  A-->>U: Hỏi số tiền mục tiêu, quỹ hiện có, ngân sách và reserve
  U->>A: Bổ sung hoặc sửa điều kiện
  A->>F: Lấy forecast theo kỳ và phiên bản dữ liệu
  A->>O: Gửi snapshot, forecast, mục tiêu và ràng buộc
  O-->>A: Hai phương án, tiến độ, thiếu hụt và giả định
  A-->>U: Hiển thị so sánh trong workspace
  U->>A: Thử đổi ngân sách chi linh hoạt
  A->>O: Tính lại với ràng buộc mới
  O->>D: Lưu scenario và draft của phương án được chọn
  A-->>U: Hiển thị preview
  U->>O: Nhấn xác nhận trên UI
  O->>D: Kiểm phiên bản và commit idempotent
  O-->>U: Receipt và kế hoạch đã lưu
```

**Ví dụ đối soát demo.** Giả sử mục tiêu nhà là 200 triệu, đã có 50 triệu, thặng dư trước du lịch là 7 triệu/tháng và cần giữ 1 triệu/tháng cho du lịch. Theo mô hình số học đơn giản, phương án đang để dành 6 triệu/tháng và cần 25 tháng. Để đạt trong 24 tháng cần 6,25 triệu/tháng, tức thêm 250.000 VND/tháng. Đây là fixture minh họa để đối chiếu kết quả, với dòng tiền cố định và các ràng buộc nêu trên. Demo thực tế phải lấy số từ backend và hiển thị các giả định đã dùng.

Forecast trong kiến trúc mục tiêu đi vào quyết định **trước khi** tính phương án. L6 dùng số dư ban đầu, dự báo theo kỳ, chi phí dự kiến đã biết và các giới hạn cứng để lập khả năng phân bổ. Nghĩa vụ khai báo thay thế thành phần forecast tương ứng để tránh tính hai lần. Hai phương án phải cùng tham chiếu snapshot, nguồn và kỳ. Sau khi chọn phương án, backend kiểm tra lại từng kỳ sau làm tròn VND và kiểm tra stress trước draft. Khi forecast thiếu độ phủ, workspace có thể cho xem phương án planned với giả định đã nêu. Draft tối ưu vẫn phải qua điều kiện kiểm tra được quy định trong API contract.

Workflow lưu session, loại nhiệm vụ, trạng thái, dữ kiện, phần còn thiếu, snapshot và revision. Một lượt đổi điều kiện tăng revision, đánh dấu kết quả và draft của đầu vào cũ không còn hiệu lực. Backend chỉ cho phép chuyển trạng thái theo nghiệp vụ. Agent chọn câu hỏi và cách diễn giải dựa vào trạng thái đó. Nghiệm thu qua chuỗi **hỏi bổ sung → tính → sửa điều kiện → tính lại → UI confirm → reload còn plan**.

## 5. Luồng demo thứ hai — Chia hóa đơn và theo dõi phải thu

1. Người dùng mở nhiệm vụ chia hóa đơn. L1 đưa ảnh qua adapter trích xuất hoặc nhận hóa đơn mẫu có cấu trúc. Các món, số lượng, thuế/phí và tổng tiền ở trạng thái staging để người dùng kiểm tra.
2. Agent hỏi người đã trả tiền, người tham gia và quy tắc theo món. Ví dụ phần đồ ăn 900.000 VND chia bốn người, đồ uống 300.000 VND chia ba người.
3. L6 đối soát tổng và chia theo VND nguyên. Phần của người trả là **225.000 VND**, mỗi người còn lại **325.000 VND**, cộng đủ **1.200.000 VND**. Preview hiển thị **975.000 VND** cần thu lại.
4. Người dùng nhấn xác nhận. Nếu người dùng đã trả cả hóa đơn và muốn ghi vào sổ, nghiệp vụ ghi nhận tiền ra 1.200.000 VND, chi tiêu cá nhân 225.000 VND và phải thu 975.000 VND trong cùng transaction. Nếu khoản chi tiền đã tồn tại, liên kết và phân bổ trên giao dịch gốc để tránh ghi tiền ra lần hai.
5. Khi thu tiền, nghiệp vụ liên kết mỗi lần thu với khoản phải thu. Tiền vào có trên ledger và số phải thu giảm. Workspace có thể đề xuất chia sẻ nội dung yêu cầu hoàn trả. Gửi qua kênh ngoài cần tích hợp kênh, xác thực người nhận và hành động gửi được cho phép.

Gate demo xác minh tổng bill, sửa người tham gia, replay confirm và cập nhật ngay câu hỏi chi tiêu sau commit. Workflow đi qua các trạng thái thu thập hóa đơn → thu thập người tham gia → phân bổ → preview → xác nhận. Khi ảnh chưa hỗ trợ hoặc tổng trích xuất chưa khớp, người dùng có thể kiểm tra dữ liệu mẫu/nhập có cấu trúc rồi tiếp tục.

## 6. Ranh giới tin cậy và quyền ghi

- Backend xác định session từ bearer, scope từng tool và kiểm snapshot/revision. Tool args dùng schema cố định. Chỉ compiler nội bộ tạo truy vấn SQL có tham số.
- L6 tính tiền bằng VND nguyên và ngày nghiệp vụ Asia/Ho_Chi_Minh. Sàn dự phòng là ràng buộc về số dư. LLM không tính hay sửa số tiền cuối.
- Bất kỳ thay đổi hồ sơ, ledger hoặc plan nào đều đi qua preview/draft, xác nhận UI và transaction có idempotency key. Thay đổi session, snapshot hoặc revision làm preview cũ hết hiệu lực.
- Workspace chỉ render event có session/turn/snapshot hiện hành và payload được allowlist. Provider key nằm ở backend. Voice realtime dùng media qua browser và tool do backend thực thi. Test voice/provider và HTTPS là gate riêng.
- Lịch sử giao dịch synthetic chỉ là nguồn demo và đánh giá pipeline. Provenance giữ profile, seed version, cutoff và phiên bản kết quả. Hệ thống không log token, dữ liệu tài chính chi tiết, ảnh hóa đơn hay transcript thô.

## 7. Nền đang chạy và cách ghép demo

| Năng lực | Bằng chứng repo hiện tại | Bước cần ghép cho bản demo mới |
| --- | --- | --- |
| **Seed và lưu trữ** | FastAPI seed classic/expanded theo phiên, deterministic theo `profile_id`/`seed_version`. SQLite chạy local; Compose có PostgreSQL + Alembic. Migrations tới `0008_structured_bill_split` đã có. | Demo hiện dùng dataset riêng theo session (cùng facts seed), chưa có bảng template dùng chung; nếu cần tối ưu chi phí seed sau này mới tách template read-only. |
| **Analytics và hồ sơ** | Mart CTE fact/date/category/profile, metric typed và nhóm chi tiêu; PostgreSQL có star schema vật lý `dwh` (0006). Snapshot/profile draft-confirm và workflow state (0007) đều scope theo session. | Consumer DWH phải lọc `dim_dataset.session_id`; refresh toàn bộ là thao tác thủ công và surrogate key không bền. Hồ sơ chi tiết vẫn ở backend, không render trên workspace. |
| **Forecast và quyết định** | Rolling median ledger có walk-forward/holdout và artifact provenance (cutoff, basis, seed/model version). Planning dùng artifact này trước optimizer; stress tháng được kiểm lại tại draft. | Chưa có feature pipeline, cache hay model ML; chỉ mở rộng khi có dữ liệu/evidence ngoài synthetic. |
| **Agent và UX** | Text gateway có workflow planning nhiều lượt, revision/CAS, stale workflow/option 409 và Playwright happy/failure tới receipt/reload. UI chỉ render conversation/result/draft/confirm/history; mic hiện fallback text. | Voice/WebRTC, provider credential, HTTPS public và interruption thật vẫn là gate sau cùng. |
| **Bill** | Backend có `/bills/drafts` và `/bills/drafts/{id}/confirm`: tính bill có cấu trúc từ expense đã tồn tại trong ledger expanded, lưu phân bổ `ledger_bill_splits`, tạo `ledger_receivables`, không thêm/sửa cash movement. `actual_expense` giữ payer share; thu tiền dùng link collection hiện có. `tests/test_bill_splitting.py` kiểm đối soát, replay, không trùng cash outflow và thu một phần/đủ. | Nối workspace UI cho nhập cấu trúc → preview → click confirm → receipt; OCR, gửi yêu cầu hoàn tiền ra kênh ngoài và live ledger chưa làm. |

**Thứ tự triển khai.** Luồng planning qua text đã có browser E2E từ hồ sơ → hỏi mục tiêu → so phương án → sửa điều kiện → draft → click xác nhận → receipt/reload. Bill có cấu trúc hiện ở backend: chỉ split một expense row đã tồn tại, không chèn cash movement lần hai. Nối workspace UI cho bill là bước tiếp; voice/provider, OCR và mô hình dự báo nâng cao được nghiệm thu bằng kịch bản riêng.

Các test và số liệu đã đo xem [HANDOFF](../HANDOFF.md). Hợp đồng route hiện tại xem [API contract](api-contract.md). Mốc code hiện tại xem [checklist Intelligence](release-plan-intelligence.md) và [release gates](release-gates.md).
