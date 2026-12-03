# FinTwin Live — Kiến trúc MVP

## 1. Luồng demo chính

Người dùng hỏi tình hình tài chính hoặc yêu cầu lập kế hoạch cho một mục tiêu có sẵn trong hồ sơ giả lập. Trợ lý hỏi mục tiêu ưu tiên và ngày muốn xem, rồi backend tính hai phương án trên cùng dữ liệu. Người dùng có thể đổi ưu tiên, so lại kết quả, chọn phương án, xem bản nháp và nhấn xác nhận. Tải lại trang vẫn thấy kế hoạch đã lưu.

Workspace React/Vite dùng lưới Bootstrap để xếp hội thoại và công cụ theo chiều rộng màn hình. Web hiển thị kết quả, bản nháp, lịch sử, hồ sơ và kế hoạch. FastAPI chạy dạng modular monolith. [Đặc tả L1–L7](architecture-intelligence-layers.md) nêu trách nhiệm từ kiểm đầu vào đến điều phối hội thoại. Mỗi yêu cầu gọi trực tiếp phần cần dùng.

## 2. Dữ liệu và thành phần đang chạy

```mermaid
flowchart LR
  U["Người dùng"] --> W["React · hội thoại và workspace"]
  W -->|"Lượt chat đã xác thực"| A["FastAPI · router và workflow"]
  W -->|"Click xác nhận"| C["FastAPI · draft và commit"]
  A --> T["Tool typed · hồ sơ, metric, baseline"]
  A --> F["Finance · mô phỏng, tối ưu, stress"]
  T --> D[("DB · snapshot, ledger, workflow, plan")]
  F --> D
  C --> D
  S["Seed giả lập khi mở phiên"] --> D
  A -->|"Kết quả và bản nháp"| W
  C -->|"Receipt"| W
```

- Khi mở phiên demo, backend tạo snapshot, lịch thu/chi, goals và ledger từ fixture có phiên bản. UI cho chọn một trong bốn nhân vật; mỗi phiên có bearer, profile và dữ liệu riêng. [Quy trình mock](mock-data.md)
- Local dùng SQLite. Docker Compose dùng PostgreSQL và Alembic. Metric và forecast đọc ledger nguồn cùng các dòng đối soát đã xác nhận theo phiên. Star schema `dwh` giữ vai trò QA; đối soát warehouse không phải điều kiện hoàn thành L2 cho demo. [Chi tiết lưu trữ](architecture-intelligence-layers.md#l2--financial-data-platform)
- Semantic graph mô tả thực thể, chiều, nguồn và cách tính. API có cấu trúc hỗ trợ đếm, liệt kê, tính chỉ số và đọc forecast. Câu hỏi có tiền tố `Tra cứu:` dùng DeepSeek để chọn kế hoạch JSON từ graph. Backend kiểm tra kế hoạch rồi dựng câu SQL có tham số và áp quyền theo phiên. Forecast do L4 tính riêng. [Hợp đồng tra cứu](api-contract.md#tra-cứu-ledger-qua-semantic-layer)
- Router hội thoại dùng mẫu xác định và tool typed. Khi bật WebRTC, trình duyệt thu âm một lượt và chờ transcript của item đã chốt từ OpenAI. Transcript đi vào cùng `/agent/turns`. UI đọc kết quả server đã chấp nhận qua giọng cục bộ nếu có. Chromium đã kiểm đường truyền mô phỏng và text fallback. Provider thật và HTTPS vẫn chờ nghiệm thu. [Kế hoạch AI và voice](release-plan-ai.md) · [Release gates](release-gates.md)
- Cuộc gọi 2 chiều theo vai chạy như service riêng `services/voice_call/`, chưa nối: STT Zipformer-vi trên CPU, DeepSeek stream, VieNeu-TTS trên GPU, một hàng phát nối tiếp. Cuộc gọi chỉ đọc facts, không ghi dữ liệu. [Voice call](voice-call.md)
- Web local có adapter Zipformer và chế độ nghe liên tục sau cờ. PCM của câu đã chốt đi qua `/voice/transcribe` đến worker nội bộ. Cùng `/agent/turns` xử lý suy luận và tài chính, rồi renderer kiểm response. `/voice/speech` phát VieNeu theo lượt server đã xác minh. Giọng ngắt khi người dùng bắt đầu lượt mới. Worker âm thanh và prototype theo vai dùng chung model adapter, với giao diện và vòng đời riêng. [Luồng voice nội bộ](api-contract.md#adapter-voice-nội-bộ-vo-235) · [Kế hoạch triển khai](voice-implementation-plan.md)

## 3. Hoạch định qua hội thoại

1. Người dùng nói hoặc gõ “Lập kế hoạch tài chính của tôi”. Backend đọc snapshot và danh sách mục tiêu theo phiên, rồi hỏi tên mục tiêu và một ngày ISO. Horizon phải bao gồm các deadline và trọn tháng dùng để stress test.
2. Backend đọc lịch dự kiến, chỉ số ledger và baseline trung vị ba tháng hoàn chỉnh. Baseline mang nhãn `synthetic`, cutoff và nguồn lịch sử. Engine dùng tháng điển hình để thử **tiền thực ra đầu tháng, thu nhập cuối tháng**. Tiền thực ra vẫn tính đủ khoản chi hộ sau khi chia bill, nên kiểm tra được sàn dự phòng.
3. Optimizer so ưu tiên hiện tại với phương án nâng ưu tiên mục tiêu mềm đã chọn. Hai phương án dùng cùng snapshot, horizon và giả định stress. Đổi mục tiêu ưu tiên làm tăng workflow revision và khiến phương án cũ hết hiệu lực.
4. Bảng so sánh hiển thị số tiền từng mục tiêu dự kiến có vào hạn, phần còn thiếu và chênh phân bổ khi đổi ưu tiên. Backend kiểm tra số dư thấp nhất sau phân bổ theo lịch dự kiến và stress riêng. Khoản dành cho mục tiêu được mô phỏng một lần vào ngày hạn.
5. Backend tạo bản nháp từ phương án hiện hành sau khi kiểm lại VND nguyên và reserve trên cả lịch dự kiến lẫn stress. Người dùng nhấn xác nhận trên UI. Server ghi kế hoạch trong một transaction idempotent và trả receipt. [Hợp đồng kết quả hoạch định](api-contract.md#kết-quả-hoạch-định-theo-từng-phương-án)

```mermaid
sequenceDiagram
  actor U as Người dùng
  participant W as Workspace
  participant A as Agent API
  participant F as Tool tài chính
  participant D as DB
  U->>W: Lập kế hoạch tài chính
  W->>A: agent/turns và snapshot hiện hành
  A->>F: profile.read
  F->>D: Đọc snapshot và mục tiêu từ phiên
  A-->>W: collecting và dữ kiện cần bổ sung
  U->>W: Chọn mục tiêu và ngày
  W->>A: agent/turns và workflow revision
  A->>F: Đọc metric, baseline, tính hai phương án
  A->>D: Lưu scenarios và revision mới
  A-->>W: ui.comparison
  U->>W: Chọn phương án để xem bản nháp
  W->>A: agent/turns và revision hiện hành
  A->>F: Kiểm lại phương án và reserve
  A->>D: Tạo draft pending
  A-->>W: ui.draft
  U->>W: Bấm xác nhận
  W->>A: Confirm draft và Idempotency-Key
  A->>D: Kiểm phiên bản và commit plan cộng receipt
  A-->>W: Receipt
  W->>A: GET /plans sau khi tải lại
  A-->>W: Kế hoạch đã lưu
```

Kịch bản QA dùng `steady_salary` vì có hai mục tiêu. Mở phiên test bằng `POST /demo/session` với `{"profile_id":"steady_salary"}`, rồi lần lượt gửi “Lập kế hoạch tài chính của tôi”, “Ưu tiên mục tiêu Emergency fund, đến ngày 2027-10-01”, “Ưu tiên mục tiêu Annual travel” và “Tạo bản nháp phương án 1”. Sau lượt đổi ưu tiên, workspace dùng kết quả mới và server từ chối draft từ phương án cũ bằng 409. Bản nháp xuất hiện trước, kế hoạch chỉ xuất hiện trong lịch sử sau cú bấm xác nhận. Mỗi bước và dữ kiện mong đợi có trong [test planning](../tests/test_agent_planning.py) và [browser E2E](../services/web/e2e/planning-workflow.spec.mjs).

## 4. Chia hóa đơn và đối soát

Workspace chia một khoản chi đã có trong ledger expanded cho nhóm bạn demo gồm An, Bình, Chi và Dũng. Có thể chọn 2–4 người, người trả và người dùng từng món; quan hệ nhóm và tên là fixture giao diện. Backend kiểm tổng, chia VND nguyên và tạo preview theo từng món/người. Click xác nhận lưu participant ID và khoản phải thu gắn với khoản chi gốc. Ví dụ hóa đơn 1.200.000 VND có phần cá nhân 225.000 VND thì tiền ra vẫn là 1.200.000 VND và phần phải thu là 975.000 VND. [Hợp đồng chia bill](api-contract.md#chia-hóa-đơn-có-cấu-trúc)

Luồng đề xuất bắt đầu từ ảnh: đọc món, kiểm tổng, tìm thành viên demo và gửi một yêu cầu cho mỗi người nhận. Bill có thể tồn tại riêng với ledger. OCR, gửi yêu cầu, hộp thư và đánh dấu đã trả là phần triển khai sau.

Đối soát nhận dòng thu/chi giả lập theo ngày lịch sử. Preview hiển thị thu nhập ghi nhận và chi tiêu cá nhân trước/sau khi thêm dòng. Planned và variance là null vì fixture lịch sử thiếu kế hoạch tại ngày đó. Sau click xác nhận, các dòng mới vào metric và baseline của đúng phiên. Cả chia bill và đối soát đều tăng phiên bản phiên để hết hiệu lực bản nháp và phương án cũ. [Hợp đồng đối soát](api-contract.md#v08--đối-soát-ngày-trên-ledger-giả-lập)

## 5. Ranh giới tin cậy

- Backend xác thực bearer, xác định phiên và kiểm quyền sở hữu, snapshot và workflow revision. Tool nhận tham số có schema cố định và dùng SQL tham số hóa. Transcript, dữ liệu nhập và output model đều cần kiểm tra tại biên API.
- Backend tính toàn bộ số tiền cuối bằng VND nguyên. Ngày nghiệp vụ là Asia/Ho_Chi_Minh. Reserve là sàn số dư.
- Thay đổi tài chính đi qua draft → xác nhận rõ ràng trên UI → transaction idempotent → receipt. Hệ thống từ chối phương án hoặc bản nháp quá hạn hay không khớp phiên bản.
- Workspace kiểm `session_id`, `turn_id`, `snapshot_id` và allowlist trước khi render. Backend giữ credential gốc của provider. Credential ngắn hạn cho browser, nếu dùng, được cấp sau khi xác thực phiên.
- Log chỉ giữ metadata cho phép. Audio thô, transcript thô, bearer, API key và dữ liệu tài chính cá nhân nằm ngoài log.

## 6. Phạm vi MVP và bàn giao

**Định hướng agent từ 03/12/2026:** luồng định tuyến theo intent được thay dần bằng agent core gọi tool. Model hiểu câu và chọn tool trên semantic layer; tool tính toán; code backend giữ quyền, xác nhận và kiểm đầu ra. Đang triển khai sau cờ `FINTWIN_AGENT_CORE`, luồng hiện tại vẫn là mặc định. [Kiến trúc agent core](architecture-agent-core.md)

**Thiết kế hội thoại v0.13 (03/12/2026, phần router đã được thay bằng agent core):** [v0.13](api-contract.md#đề-xuất-v013--agent-đọc-dữ-liệu-qua-semantic-graph-chưa-triển-khai-02122026) bổ sung bộ nhớ chủ đề, hỏi dữ kiện thiếu, brief do server tính và lời đáp ghép từ các kết luận có bằng chứng. Pha đầu sửa nhánh tư vấn mục tiêu; pha sau cho tối đa hai vòng đọc công cụ có phụ thuộc. HTTP envelope, quyền sở hữu và xác nhận UI giữ nguyên. [Lộ trình AD01–AD06](release-plan-intelligence.md#kế-hoạch-nâng-chất-lượng-hội-thoại-v013) có tiêu chí hội thoại nhiều lượt; không coi thiết kế này là tính năng đã chạy.

MVP giữ seed giả lập, SQL metric hiện có, baseline thống kê, hồ sơ đọc theo snapshot, mô phỏng/tối ưu và luồng xác nhận. Các đề xuất nhập CSV/OCR/ngân hàng, dbt/ELT mới, huấn luyện hoặc fine-tune model, học hành vi và solver mới nằm ngoài phạm vi MVP. Số liệu trên fixture dùng để kiểm tính đúng và khả năng tái lập của demo.

Thứ tự hoàn thiện và điều kiện kiểm chứng nằm ở [checklist MVP](release-plan-intelligence.md). Bằng chứng các lần chạy nằm trong [HANDOFF](../HANDOFF.md) và [release gates](release-gates.md).
