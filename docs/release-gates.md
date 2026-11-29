# Các cổng release và phân quyền sở hữu

Trạng thái ngày 30 tháng 11 năm 2026: backend finance/data, web workspace, text gateway deterministic và workflow planning nhiều lượt chạy local đã có luồng tích hợp; provider voice và public deployment chưa hoàn thành. Các lớp Intelligence mới có một phần triển khai module-level; xem `docs/release-plan-intelligence.md`. Track voice/provider (G3 và phần voice của G4–G5) vẫn chưa bắt đầu — hoãn theo quyết định ưu tiên BE/FE. `PASS` yêu cầu bằng chứng đã nêu, không phải một slide demo.

Lượt review hiện tại ghi **262 test backend đạt, 9 skip**, Ruff sạch. Trong đó bill/ledger/semantic focused đạt 30 test; browser Chromium đạt gateway, planning nhiều lượt và mic/offline/reconnect. Bằng chứng PostgreSQL 30 test/DWH là lượt trước (migration 0006); migration 0007/0008 chưa được chạy lại trên PostgreSQL trong lượt này, nên không nâng G2 thành PASS. Chi tiết lệnh và phạm vi ở [HANDOFF](../HANDOFF.md).

| Gate | Owner | Bằng chứng yêu cầu | Trạng thái hiện tại |
| --- | --- | --- | --- |
| G0 Backend cục bộ | Backend/QA | Tool tài chính xác định, cài đặt sạch, test, lint | PASS cục bộ trên working tree 30/11: `uv run --frozen --extra dev python -m pytest -q` → **262 passed, 9 skipped**, 1 Starlette/httpx deprecation warning; `uv run --frozen --extra dev ruff check .` → sạch. FE: `npm test` → 10 files/58 passed; typecheck/build pass, build warning bundle JS 701.75 kB. |
| G1 Lõi tài chính | Finance | Cashflow hàng ngày, safe spend, fixture trả thẳng/trả góp/trì hoãn, các ngày biên | PASS cục bộ: recurrence hàng tháng đã expand đúng (B05, số liệu 6 tháng tính tay khớp 87.000.000 VND), fixture cash/installment/defer khớp hợp đồng (shortfall 13.000.000 VND), goal optimizer có kiểm tra lại bằng số nguyên sau khi solver trả về (B06) |
| G2 Dữ liệu và ghi | Backend | Cách ly session, draft plan, một lần commit, version cũ (stale), rate limit, restore và audit | PARTIAL: SQLite route suite **262 passed/9 skipped** gồm planning revision/stale guards và structured bill idempotency/no-duplicate-cash; lượt `compose.pgtest` trước đạt 177 test trên PostgreSQL thật. Migration 0006 DWH có evidence Postgres riêng; chain 0007 workflow + 0008 bill chưa re-run trên PostgreSQL. Limiter vẫn process-local/in-memory (không distributed) và cờ trust-proxy chưa có kiểm tự động trong deploy G6. |
| G3 Spike giọng nói | Voice | Provider adapter triển khai `AgentModel`; chạy cùng 10 case tiếng Việt trên GPT-Live và Gemini, có bảng latency/lỗi/chi phí | NOT STARTED; cần credential provider — hoãn có chủ đích, chưa tới lượt track AI |
| G4 Workspace live | Frontend | Audio trình duyệt, phụ đề, ngắt lời, event reducer, mobile | PARTIAL: Playwright trên Chromium với API/Vite local đã xác nhận summary + horizon, event stale/không allowlist bị bỏ, session cô lập, planning nhiều lượt có provenance, stale workflow/option trả 409, và draft/confirm/receipt/reload. Event reducer dùng schema/session/turn/snapshot, so khớp workflow revision cho planning event, và registry đóng. Provider audio, phụ đề, ngắt lời, HTTPS trên thiết bị thứ hai và app native chưa có. |
| G5 Fallback văn bản | Frontend/backend | Cùng luồng tool khi micro bị từ chối/offline cần kết nối lại | PASS cục bộ trên Chromium. CDP từ chối quyền mic, getUserMedia thật trả NotAllowedError. Nhấn mic rỗng không gửi request. Gửi text qua mic khi offline báo lỗi mạng. Sau khi nối lại, POST /agent/turns xác thực theo phiên và dựng summary đúng snapshot. Provider voice và ngắt kết nối audio thật nằm ở G3/G4. |
| G6 Release công khai | Integration/QA | HTTPS, E2E trên thiết bị thứ hai, quota, rà soát secrets, `/health`, video | NOT STARTED — cần quyết định hosting/domain và provider credential từ chủ dự án; CORS đã được thêm (gate-ready) nhưng chưa test qua deploy thật |

Các module/route IL01–IL04, planning workflow và structured bill backend được ghi nhận trong [kế hoạch Intelligence](release-plan-intelligence.md) và [kế hoạch FE](release-plan-fe.md). Working tree hiện đã có backend tests/Ruff, migration PostgreSQL và browser E2E cho text gateway lẫn planning. G2 và G4 vẫn PARTIAL; workspace bill UI chưa nối. G5 đạt phạm vi fallback local; G3 chưa bắt đầu, G6 chưa triển khai. CSV parser cũ không tham gia luồng mock; baseline trên dữ liệu giả không phải độ chính xác model ngoài đời. Voice và deploy công khai vẫn chưa chạy.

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

## Bằng chứng đo ngày 29/11/2026 — Text gateway và browser integration

Lượt kiến trúc v1.1 tiếp theo ghi **222 pass, 8 skip** cục bộ, Ruff pass và browser E2E text pass sau rebuild API. Lượt PostgreSQL có migration `0003_ledger_semantics` và đối soát mart đạt **225 pass** trước khi ghép intent hỏi chi tiêu. Smoke qua web proxy sau khi ghép intent đối chiếu tổng nhóm với câu trả lời. Xem [HANDOFF](../HANDOFF.md) và [checklist kiến trúc](release-plan-intelligence.md) để biết phạm vi bằng chứng.

- Backend: `uv run --frozen --extra dev python -m pytest -q` → 170 passed, 7 skipped, 1 Starlette/httpx deprecation warning; `uv run --frozen --extra dev ruff check .` → all checks passed.
- PostgreSQL thật, project và volume cô lập: `docker compose -p fintwin-qa-integrated-20261129 -f compose.pgtest.yaml run --rm --build api-tests` → 177 passed, 1 deprecation warning; project/volume QA đã được dọn sau khi chạy.
- Frontend: `npm ci` → 164 packages, 0 vulnerabilities; `npm test` → 8 files/38 passed; `npm run typecheck` pass; `npm run build` pass với cảnh báo bundle JS 694.90 kB.
- Docker: `docker compose up --build -d api web` → exit 0, API healthy và web container khởi động. Browser test chạy bằng `WEB_URL=http://127.0.0.1:8080/ npm run test:e2e` trên Docker web/API, pass.
- E2E xác nhận chip 30 ngày gửi horizon bằng ISO date từ `as_of`; server `ui.cashflow.payload.horizon_date` và tiêu đề card khớp đúng ngày dù chuỗi cashflow chỉ có các mốc sự kiện. Cùng lượt kiểm tra: assistant text và structured event thật, loại stale-turn/unknown event, unsupported intent không gọi tool, stale snapshot trả 409, cách ly hai session, draft không commit trước click, draft/key sống qua reload, click confirm tạo receipt và plan còn sau reload.
- Giới hạn: đây là Docker cục bộ qua HTTP/SQLite, không phải public release. Chưa thử voice/mic, second device HTTPS, quota provider, hosting/domain hoặc deployment; G4–G6 không được nâng thành PASS từ bằng chứng này.
