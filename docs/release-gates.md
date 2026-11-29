# Các cổng release và phân quyền sở hữu

Trạng thái ngày 29 tháng 11 năm 2026: backend finance/data và web workspace đã có các luồng chính; voice/agent và public deployment chưa hoàn thành. Các lớp Intelligence mới có một phần triển khai module-level; xem `docs/release-plan-intelligence.md`. Track voice/AI (G3–G5 phần voice) vẫn chưa bắt đầu — hoãn theo quyết định ưu tiên BE/FE. `PASS` yêu cầu bằng chứng đã nêu, không phải một slide demo.

| Gate | Owner | Bằng chứng yêu cầu | Trạng thái hiện tại |
| --- | --- | --- | --- |
| G0 Backend cục bộ | Backend/QA | Tool tài chính xác định, cài đặt sạch, test, lint | PASS trên commit `fcb5e11`: `pytest` 126 passed/7 skipped và `ruff check .` sạch (29/11). Các thay đổi route đang có trong working tree hiện chưa nằm trong evidence này; Docker demo slice 28/11 đã build API/web và smoke qua proxy |
| G1 Lõi tài chính | Finance | Cashflow hàng ngày, safe spend, fixture trả thẳng/trả góp/trì hoãn, các ngày biên | PASS cục bộ: recurrence hàng tháng đã expand đúng (B05, số liệu 6 tháng tính tay khớp 87.000.000 VND), fixture cash/installment/defer khớp hợp đồng (shortfall 13.000.000 VND), goal optimizer có kiểm tra lại bằng số nguyên sau khi solver trả về (B06) |
| G2 Dữ liệu và ghi | Backend | Cách ly session, draft plan, một lần commit, version cũ (stale), rate limit, restore và audit | PASS cục bộ (route-level, SQLite): cách ly session/draft/stale-version/idempotent-commit/restore/audit đều có test riêng và pass (B04, B07); rate limit có nhưng mới là process-local theo IP — sẽ sai nếu chạy sau reverse proxy không forward IP thật, cần sửa trước public. Bằng chứng khóa/transaction thật trên container PostgreSQL chỉ có từ slice B03 (19 passed); B04–B07 không re-run được trên Postgres vì Docker Desktop Linux Engine liên tục không khởi động được trên máy này suốt các phiên sau đó — không phải lỗi code, nhưng vẫn là bằng chứng cũ hơn các thay đổi mới nhất, cần re-run khi có Docker. |
| G3 Spike giọng nói | Voice | Provider adapter triển khai `AgentModel`; chạy cùng 10 case tiếng Việt trên GPT-Live và Gemini, có bảng latency/lỗi/chi phí | NOT STARTED; cần credential provider — hoãn có chủ đích, chưa tới lượt track AI |
| G4 Workspace live | Frontend | Audio trình duyệt, phụ đề, ngắt lời, event reducer, mobile | PARTIAL: workspace (tổng quan tài chính, biểu đồ cashflow, bảng so sánh, lưu/khôi phục kế hoạch) dùng dữ liệu backend; layout mobile 375px không tràn ngang, target ≥44px. Có phone-frame trang trí khi xem demo trên desktop; đây chưa phải app native hay kiểm thử thiết bị thật. Audio/phụ đề/ngắt lời/event reducer gắn với turn giọng nói chưa bắt đầu |
| G5 Fallback văn bản | Frontend/backend | Cùng luồng tool khi micro bị từ chối/offline cần kết nối lại | NOT STARTED — hoãn cùng track AI (F07) |
| G6 Release công khai | Integration/QA | HTTPS, E2E trên thiết bị thứ hai, quota, rà soát secrets, `/health`, video | NOT STARTED — cần quyết định hosting/domain và provider credential từ chủ dự án; CORS đã được thêm (gate-ready) nhưng chưa test qua deploy thật |

Các module IL01–IL04 và phone-frame demo được ghi nhận trong [kế hoạch Intelligence](release-plan-intelligence.md) và [kế hoạch FE](release-plan-fe.md). Những route code mới cho metric/forecast/personalization trong working tree chưa có test evidence, nên chưa làm thay đổi G0–G6. CSV chưa được nối vào profile draft UI; voice và deploy công khai vẫn chưa chạy.

## Lộ trình trọng yếu 6 ngày đề xuất

| Ngày (GMT+7) | Công việc và điều kiện hoàn thành |
| --- | --- |
| 28/11 | Phân owner; spike 10 case trên provider; deploy một API HTTPS khung sườn và một page; một kết quả từ giọng nói đến tool. |
| 29/11 | Nối provider adapter, các lời gọi tool đã xác thực, event reducer của workspace; bộ test cashflow hàng ngày và scenario chạy xanh. |
| 30/11 | Goal optimizer và các ràng buộc; draft/confirm/restore; hành trình đầy đủ từ mua hàng đến lập kế hoạch trên staging. |
| 01/12 | Đánh giá ngắt lời giọng nói và ngữ cảnh, fallback văn bản, test mobile và an ninh; chốt (freeze) phạm vi P0. |
| 02/12 | Sửa các lỗi đã đo được, chạy E2E trên thiết bị thứ hai, tạo guide, nén source, pitch PDF và video demo thật. |
| 03/12 | Kiểm tra lại URL đã deploy và quota, đóng gói không có secrets, nộp sớm và lưu biên nhận. |

Không trình bày goal optimizer, giọng nói trực tiếp (live voice), fallback văn bản, hay bản deploy công khai như đã hoàn thành cho đến khi gate tương ứng pass. Nếu lịch bị dồn ép, bỏ CSV/OCR và các tính năng P1 khác trước.

## Bằng chứng đo ngày 28/11/2026 — Docker demo slice

- `docker compose config --quiet` và `docker compose up --build -d`: exit 0; API container healthy, web container running trên localhost:8080.
- `docker compose --profile test run --rm --build api-tests`: 11 passed, 1 Starlette/httpx deprecation warning.
- Qua web proxy: `GET /` → HTTP 200; tạo demo session rồi `POST /api/tools/safe-to-spend` với horizon 2026-11-30 → `available_vnd=12000000`, `snapshot_id` khớp phiên.
- FE local: `npm test` 1 passed; `npm run typecheck` và `npm run build` exit 0. Backend local: pytest 11 passed, Ruff pass.
- Giới hạn: Compose hiện dùng SQLite volume; PostgreSQL/migration, voice, confirm UI và HTTPS public chưa được triển khai, nên G1–G6 chưa được nâng trạng thái từ bằng chứng này.

## Bằng chứng đo ngày 28/11/2026 — Loạt slice B03–B07 (BE) và F01–F06 (FE)

Chín slice kế tiếp, mỗi slice được một agent build rồi một phiên khác (coordinator) đọc lại code và tự chạy lại lệnh trước khi commit (không chỉ tin báo cáo). Chi tiết đầy đủ từng slice nằm trong `HANDOFF.md`; tóm tắt bằng chứng đo được:

- **B03** (`9b82eae`) — PostgreSQL schema + Alembic migration + repository layer: 19 passed trên container Postgres thật, snapshot sống sót qua restart container.
- **B04** (`1819f27`) — `app.py` nối thật vào schema trên (Postgres hoặc SQLite tuỳ env), bỏ `PATCH /profile`, vá lỗ hổng xác nhận nhầm draft khác loại qua sai route: 25 passed.
- **B05** (`ef38fe9`) — expand recurrence hàng tháng (fix lỗ hổng B04 cố ý để lại), thêm `/tools/financial-summary` và `/tools/compare-options`: 35 passed, số liệu 6 tháng tính tay khớp 87.000.000 VND.
- **B06** (`97f6994`) — goal optimizer (SciPy LP, 2 pha hard/soft deadline, re-verify bằng số nguyên sau rounding): 49 passed; bắt được 1 lỗi scaling LP thật khi tự tính tay kiểm chứng kết quả solver.
- **CORS fix** (`6fc9423`) — vá lỗ hổng thiếu CORS middleware phát hiện lúc build FE.
- **B07** (`e551fff`) — `/plans/drafts` chuyển sang dùng `scenario_id`, thêm restore-drafts và audit có allowlist: 60 passed; vá 2 lỗi thật (timestamp đổi khi replay idempotency, audit log bị rollback theo transaction bị từ chối).
- **F01–F02** (`44f747f`) — khung project, API client có kiểu, token màu đo bằng pixel từ ảnh MoMo thật, các màn hình chính.
- **F03** (`d9abca0`) — UI sửa hồ sơ qua draft/confirm, test thật 2 tab độc lập qua Playwright.
- **F04** (`7cd2f7f`, `4ec0c2d`) — workspace hiển thị số liệu thật (registry đóng, không render HTML thô), bảng so sánh phương án/optimizer, số khớp byte-for-byte với curl trực tiếp.
- **F06** (`6dab888`) — UI xác nhận/lịch sử kế hoạch, khôi phục phương án cũ, test thật double-confirm và stale-snapshot 409.

Giới hạn còn lại, trung thực: Docker Desktop Linux Engine liên tục không khởi động được trên máy dev trong suốt các slice B04–B07, nên không có bằng chứng Postgres mới cho các bảng/route thêm sau B03 (schema không đổi, nhưng chưa re-run). Rate limit tạo session hiện chỉ theo IP ở tầng process, sẽ cần sửa (đọc `X-Forwarded-For`) trước khi chạy sau reverse proxy công khai. Chưa có E2E bằng trình duyệt thật cho F04.4/F06 (chỉ xác minh qua curl + unit test) — nên làm trước khi tính G4 là PASS. G3/G5 và phần voice của G4 chưa bắt đầu, cần track AI (provider credential) mà chủ dự án chưa cấp. G6 cần quyết định hosting/domain.
