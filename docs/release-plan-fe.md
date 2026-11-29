# Kế hoạch release — Role Frontend và Live Workspace

**Trạng thái ngày 29/11:** F01–F04 và F06 đã hoàn tất theo evidence bên dưới; F05 (event reducer/ngắt lời) chưa bắt đầu; F07 voice/text chưa bắt đầu; F08 mới có Docker demo local; F09 chưa đạt E2E/release. Web đã tồn tại dưới dạng React/Vite. Phone-frame chỉ là mockup để trình diễn trên desktop, chưa phải app native. Stack đã chọn: Vite + React + TypeScript, CSS tokens, Recharts; FE không tự tính kết quả tiền.

**Phụ trách:** FE sở hữu services/web, Dockerfile.web, UI event reducer, browser E2E và kiểm tra thiết bị thật. BE sở hữu API/DB/Compose, AI sở hữu provider adapter và tool policy. Điểm giao diện giữa các role là [API contract](api-contract.md); đề xuất sửa contract trước khi hai bên code khác shape.

**Nguồn cần đọc:** [README](../README.md), [kiến trúc](architecture.md), [API contract](api-contract.md), [codemap](codemap.md), [release gates](release-gates.md), ảnh docs/design-ref và [AGENTS](../AGENTS.md).

## Nguyên tắc state và dữ liệu

| State tại browser | Nguồn và vòng đời | Cách kiểm tra |
| --- | --- | --- |
| App session bearer, session ID | POST /demo/session; giữ trong sessionStorage của tab để reload cùng tab, xóa khi 401/hết hạn. Không đưa vào URL, localStorage, log hoặc ảnh chụp. | Tab A/B độc lập; reload cùng tab còn đọc plan; token không lộ qua console. |
| Snapshot ID, version, profile, plans | GET /profile và GET /plans từ backend; refresh sau receipt. | UI trùng DB, không lấy con số từ model để ghi đè. |
| Active turn, tool call ID, transcript, audio state | Reducer của FE, event từ adapter AI. Transcript chỉ hiển thị tạm, không lưu mặc định. | Event sai session/turn/snapshot bị bỏ. |
| Draft, idempotency key | Response draft từ server; key tạo một lần cho draft và giữ qua retry/reload cùng tab. | Double click/retry không tạo plan thứ hai. |

## F01 — Khởi tạo dự án và chất lượng build

**Tiến độ đã review:**

- [x] F01.1 Vite React TypeScript, package-lock, scripts test/typecheck/build; `npm ci`, `npm test`, `npm run typecheck`, `npm run build` đều pass.
- [x] Shell demo tạo session, đọc profile và gọi safe-to-spend từ API thật qua `/api` proxy; smoke Compose trả 12.000.000 VND.
- [x] F01.2 Cấu trúc đầy đủ `src/api`, `src/components`, `src/state`, `src/voice`, `src/styles`, `e2e`.
- [x] F01.3 Typed API client cho các route v0.1/v0.2, bearer/timeout và mã lỗi 401/404/409/422/429/5xx.
- [x] F01.4 FE job skeleton trong CI: install, typecheck, unit tests, build; chưa gồm E2E/Docker.

**Phụ thuộc:** BE B01 khóa API shape. **File dự kiến:** services/web/package.json, package-lock.json, tsconfig, vite.config.ts, src/.

1. F01.1 Tạo Vite React TypeScript, lock npm dependencies, scripts dev/typecheck/build/test:e2e. Chọn một convention cho API types và lỗi.
2. F01.2 Tạo thư mục src/api, src/components, src/state, src/voice, src/styles, e2e. Cấu hình API base URL công khai theo môi trường; không có provider key trong biến VITE_*.
3. F01.3 Tạo client typed cho route trong contract; gom xử lý bearer, timeout và lỗi 401/409/422/429/5xx ở một chỗ.
4. F01.4 Kết nối FE job vào CI sau khi skeleton chạy, chưa đánh dấu live workspace hoàn thành.

**Kiểm tra dự kiến:** cd services/web; npm ci; npm run typecheck; npm run build. **Đạt khi:** checkout sạch build được, trang shell tải không lỗi console, artifact dist không chứa key.

## F02 — Design tokens và khung màn hình

**Tiến độ đã review: HOÀN TẤT phần khung web/mobile-first.**

- [x] F02.1–F02.4: tokens, component shell, demo input/mic permission state, mobile layout, keyboard/accessibility và tap targets.
- [x] F02.5 (bổ sung): phone-frame trang trí cho desktop demo; Chrome screenshot ở desktop 1280×900 và viewport điện thoại 390×844 xác nhận frame chỉ hiện trên desktop.
- [ ] Chạy lại `cd services/web && npx vitest run` sau CSS fix cuối cùng. Bằng chứng 26 passed hiện có được ghi trước thay đổi CSS chỉ sửa `display`; xem HANDOFF phone-frame.

**Phụ thuộc:** F01. **File dự kiến:** src/styles/tokens.css, App shell, components.

1. F02.1 Đo màu, bo góc, spacing từ ảnh docs/design-ref; ghi số đo vào tokens.css. Không bê tên/thương hiệu MoMo vào app như thể là sản phẩm chính thức.
2. F02.2 Tạo header, mascot, greeting, chat bubbles, transcript, workspace và action panel. Splash/loading phản ánh việc tạo session/kết nối thật, không hẹn giờ giả.
3. F02.3 Tạo thanh text/mic cố định; nút mute, trạng thái nghe/đang xử lý/đang nói và nhãn “Dữ liệu demo”.
4. F02.4 Mobile một cột; hỗ trợ focus, bàn phím, aria-label, text cảnh báo ngoài màu sắc; target mic/confirm tối thiểu 44×44 px.

**Kiểm tra:** mở 375×812 và desktop trong Playwright/DevTools; tab/Enter/Space dùng được. **Đạt khi:** không tràn ngang, không che nút confirm, trạng thái thao tác dễ hiểu trên điện thoại.

## F03 — Session và nhập/sửa hồ sơ bằng draft

**Tiến độ đã review: HOÀN TẤT.**

- [x] F03.1–F03.4: tạo/khôi phục session, profile form, preview, xác nhận tường minh, idempotency và refetch.
- [x] Đã kiểm tra hai tab độc lập bằng Playwright; chưa thay thế cho E2E toàn bộ luồng F09.

**Phụ thuộc:** BE B03/B04; F01. **File dự kiến:** src/api/session.ts, src/state/session.ts, ProfileForm/ProfilePreview.

1. F03.1 Khi mở app, đọc sessionStorage; nếu chưa có app bearer thì gọi POST /demo/session. Sau đó GET /profile và GET /plans; token hết hạn thì xóa và thông báo rõ trước khi tạo session mới.
2. F03.2 Form nhập balance, reserve, khoản thu/chi theo ngày/định kỳ và mục tiêu; tiền lưu integer VND, ngày là YYYY-MM-DD theo Asia/Ho_Chi_Minh. FE validate để hướng dẫn nhưng backend vẫn là biên tin cậy.
3. F03.3 Gửi POST /profile/drafts, hiển thị preview và thay đổi dự kiến; chỉ nút click “Xác nhận” mới gọi confirm với Idempotency-Key. Hủy thì không ghi.
4. F03.4 Khi nhận receipt, refetch profile/plans, cập nhật snapshot/version và xóa card cũ gắn snapshot cũ.

**Kiểm tra:** hai tab tạo hai session khác nhau; sửa reserve nhưng chưa click thì GET /profile không đổi; sau click tăng version một lần; reload tab thấy profile/plan đã lưu. **Đạt khi:** không tồn tại luồng FE dùng PATCH /profile ghi thẳng.

## F04 — Workspace từ kết quả server

**Tiến độ đã review: HOÀN TẤT theo phạm vi workspace UI.**

- [x] F04.1–F04.4: closed registry, summary card, cashflow chart, comparison table và optimizer wiring.
- [x] Số liệu được đối chiếu với API thật; click-through browser E2E cho scenario/optimizer vẫn thuộc F09.

**Phụ thuộc:** BE B05/B06; F03. **File dự kiến:** src/components/workspace/, registry.ts, chart/table.

1. F04.1 Registry đóng cho ui.cashflow, ui.comparison, ui.draft, plan.committed, tool.failed; không render HTML/JS từ model hoặc type lạ.
2. F04.2 Thẻ tổng quan hiển thị balance, reserve, available, shortfall từ financial-summary; dùng Intl.NumberFormat('vi-VN') và hậu tố đ.
3. F04.3 Vẽ cashflow series bằng Recharts, có trục ngày/VND, vạch reserve và bảng số liệu thay thế; biểu đồ không tự tính lại tiền.
4. F04.4 Bảng so sánh cash/installment/defer và optimizer: tổng phí, số dư thấp nhất, vi phạm reserve, mục tiêu chưa đạt, giả định/nguồn dữ liệu. Nếu input trả góp thiếu phí/ngày kỳ đầu, hiện câu hỏi bổ sung.

**Kiểm tra:** fixture demo từ API hiển thị 35.000.000 đ balance, 15.000.000 đ reserve, 12.000.000 đ available; trả ngay 25 triệu hiện thiếu sàn 13 triệu. **Đạt khi:** card, chart và bảng cùng số và cùng snapshot ID; không có số mock trong build release.

## F05 — Reducer sự kiện và ngắt lời

**Trạng thái: CHƯA BẮT ĐẦU.** Chưa có client event reducer nối với turn/voice; phụ thuộc B08 và AI A02/A05.

**Phụ thuộc:** AI A02/A05; BE B08; F04. **File dự kiến:** src/state/eventReducer.ts, src/voice/adapter.ts.

1. F05.1 Port điều kiện accept_event từ events.py: schema_version = 1, type allowlist, session ID, active turn, snapshot ID và payload object.
2. F05.2 Tăng active turn khi người dùng bắt đầu nói/gửi text mới; đánh dấu tool call cũ không còn quyền cập nhật workspace.
3. F05.3 Khi user ngắt lời, dừng audio đang phát, hủy request có thể hủy và tiếp tục hiển thị transcript turn mới. Nếu tool cũ đã commit, không giả vờ hoàn tác; refetch receipt/plan.
4. F05.4 Khi profile đổi snapshot, loại event và card cũ; khi 409 yêu cầu tạo lại draft/scenario.

**Kiểm tra:** test reducer với event sai type/session/turn/snapshot; E2E ép 40 triệu chậm, sửa thành 30 triệu nhanh. **Đạt khi:** màn cuối chỉ có kết quả 30 triệu; audio cũ dừng khi ngắt lời.

## F06 — Xác nhận plan và lịch sử

**Tiến độ đã review: HOÀN TẤT theo unit test và API smoke.**

- [x] F06.1–F06.4: plan draft card, idempotency key ổn định, confirm/history, restore qua draft và stale-snapshot handling.
- [x] Hook/unit tests và request/response shapes được đối chiếu với backend thật; browser click-through vẫn cần hoàn tất trong F09.

**Phụ thuộc:** BE B07; F04/F05. **File dự kiến:** DraftCard, ConfirmAction, PlanHistory.

1. F06.1 DraftCard hiện phương án, phí, ngày, reserve impact, mục tiêu ảnh hưởng và base version; nút hủy và nút xác nhận tách rõ.
2. F06.2 Tạo crypto.randomUUID() một lần cho từng draft, giữ trong state/sessionStorage để retry cùng key. Khóa nút khi đang gửi, nhưng vẫn xử lý response replay.
3. F06.3 Sau click/tap gọi POST /plans/{draft_id}/confirm với bearer và Idempotency-Key; nhận receipt rồi GET /plans, hiển thị plan ID/version.
4. F06.4 Restore plan cũ đi qua restore-draft, preview và click confirm; 409 stale yêu cầu người dùng tính lại.

**Kiểm tra:** double click, refresh giữa request, mất mạng rồi retry cùng key → một plan/receipt; model nói “lưu” không tạo request confirm. **Đạt khi:** mọi write có hành động UI rõ và plan history đọc từ DB.

## F07 — Giọng nói WebRTC và fallback text

**Trạng thái: CHƯA BẮT ĐẦU.**

**Phụ thuộc:** AI A02–A06, BE B08; F01/F05. **File dự kiến:** src/voice/webrtc.ts, VoiceInputBar, transcript view.

1. F07.1 Từ click mic, xin quyền; tạo SDP offer và gửi POST /realtime/session bằng app bearer. Nhận SDP answer, mở media track/data channel; browser không nhận API key gốc.
2. F07.2 Chuẩn hóa provider events qua adapter FE để hiển thị transcript partial/final và trạng thái audio. Mute thực sự dừng gửi mic; end đóng peer connection/tracks.
3. F07.3 Text input gọi POST /agent/turns cùng tool router; điều hướng và workspace dùng cùng UiEvent reducer như voice.
4. F07.4 Xử lý mic từ chối, mất kết nối, session hết hạn, quota hoặc provider lỗi bằng thông báo và nút retry/text; không tự tạo kết quả tài chính.

**Kiểm tra:** một câu tiếng Việt qua mic tạo request tool và UI thật; chặn mic rồi làm đủ summary → scenario → draft → confirm bằng text. **Đạt khi:** không có API key trong bundle/network response; text và voice cho cùng số từ backend.

## F08 — Docker image web

**Tiến độ đã review:**

- [x] F08.1 Dockerfile.web build Vite và chạy Nginx không root trên port 8080; image build thành công.
- [x] Lát cắt Compose web proxy `/api` tới `api:8000`; HTTP 200 và request backend thật đã qua smoke.
- [ ] F08.2 Rà image metadata và dist theo checklist secret đầy đủ.
- [ ] F08.3 Compose PostgreSQL/migration và healthcheck web đầy đủ.
- [ ] F08.4 Chốt image tag/digest cho staging/public.

**Phụ thuộc:** F01–F04; ghép BE B02/B09. **File dự kiến:** Dockerfile.web, web server config, .dockerignore/compose review.

1. F08.1 Dockerfile.web nhiều stage: Node builder chạy npm ci, typecheck, build; runtime chỉ chứa dist trong static server (ví dụ Nginx), phục vụ SPA fallback và health endpoint. Chạy user không root nếu image/config cho phép.
2. F08.2 Chỉ đưa API base URL công khai vào build; không đưa app bearer, provider key, DB URL hoặc secret qua Docker ARG/ENV. Kiểm tra dist và image metadata.
3. F08.3 BE thêm service web vào Compose, map port local, cấu hình CORS đúng origin. Dùng healthcheck; không cho web phụ thuộc DB trực tiếp.
4. F08.4 Chốt image tag/digest cho staging và public; kiểm tra reload/deep link khi phục vụ từ container.

**Kiểm tra hiện tại:** docker build --pull -f Dockerfile.web -t fintwin-web:local .; docker compose up --build -d; mở `http://127.0.0.1:8080/` và gọi API qua `/api`. **Đã đo:** image build, web HTTP 200, API proxy trả fixture đúng. **F08 tổng thể còn mở:** chưa rà image metadata/secret đầy đủ, chưa có PostgreSQL/migration và deploy public.

## F09 — E2E, mobile và deploy

**Trạng thái: CHƯA HOÀN TẤT.** Có layout smoke script và test hai tab cho F03; chưa có E2E đầy đủ cho scenario/plan/stale-event, kiểm thử điện thoại thứ hai qua HTTPS hay public deploy. Phone-frame không được tính là app native hoặc thiết bị thật.

**Phụ thuộc:** F01–F08; BE B09/B10; AI A07. **File dự kiến:** services/web/e2e/, CI config.

1. F09.1 Playwright E2E cho session A/B, summary fixture, scenario, 409 stale, double confirm, reload cùng tab, reject stale event và text fallback.
2. F09.2 Chạy trên Chromium + mobile emulation; thử tay trên ít nhất một điện thoại thứ hai qua HTTPS với mic thật, loa, ngắt lời và bàn phím.
3. F09.3 CI chạy npm ci, npm run typecheck, npm run build, npm run test:e2e và Docker build web; BE ghép image API/Postgres.
4. F09.4 Trên public URL kiểm CORS, HTTPS, CSP, không log token, quota UI và màn lỗi khi API/voice unavailable; ghi ảnh/video ngắn không chứa dữ liệu cá nhân.

**Kiểm tra:** lệnh CI trên checkout sạch và E2E trên staging/public. **Đạt khi:** G4/G5 và phần FE của G6 có URL, thiết bị, trình duyệt, lệnh và kết quả thật; không tính mock là hoàn thành.

## Mốc bàn giao

| FE hoàn thành | Gửi cho | Bằng chứng tối thiểu |
| --- | --- | --- |
| F01/F02 | BE/AI | URL local, npm ci/typecheck/build xanh, ảnh 375×812 |
| F03/F04 | BE | Contract response thật, fixture số tiền và snapshot đúng |
| F05 (còn mở) | AI/BE | Reducer stale event, race/interruption test |
| F06 | AI/BE | Test double confirm/retry và receipt |
| F07 | AI | Mic thật, transcript, text fallback, lỗi permission |
| F08/F09 | Integration/QA | Docker image build, E2E, URL HTTPS máy thứ hai |

Sau từng slice, ghi ID bước, file đổi, lệnh/kết quả, URL và giới hạn vào [HANDOFF](../HANDOFF.md). Nếu API/voice chưa có, FE có thể dùng fixture để dựng UI nhưng không ghi gate PASS.
