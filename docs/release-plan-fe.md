# Kế hoạch release — Role Frontend và Live Workspace

**Trạng thái ngày 30/11:** F01–F04 và F06 có code theo evidence bên dưới. F05 reducer, lọc event stale và thay thế request text cũ đã có code/test; ngắt audio chưa có. F07 có đường text-only qua gateway deterministic local, chưa có provider voice. F08 mới có Docker demo local. Browser E2E gateway + planning nhiều lượt + mic fallback trên Docker/Vite local đã pass; F09 tổng thể vẫn mở vì chưa có HTTPS, thiết bị thật thứ hai hoặc public deploy. G4 vẫn PARTIAL, G5 đạt fallback local trên Chromium; các kết quả FE này không chứng minh voice/provider hoặc release. Theo quyết định sản phẩm mới, profile editor, bộ chọn profile, bảng ledger và các nút F04 gọi API thủ công đã được gỡ khỏi màn người dùng; mock dataset vẫn được seed và giữ trong DB. Chat là bề mặt chính; kết quả, draft, xác nhận, receipt và lịch sử dùng ngôn ngữ sản phẩm thay cho snapshot/plan IDs. Web đã tồn tại dạng React/Vite. Phone-frame chỉ là mockup để trình diễn trên desktop, chưa phải app native. Stack đã chọn: Vite + React + TypeScript, CSS tokens, Recharts; FE không tự tính kết quả tiền.

**Phụ trách:** FE sở hữu services/web, Dockerfile.web, UI event reducer, browser E2E và kiểm tra thiết bị thật. BE sở hữu API/DB/Compose, AI sở hữu provider adapter và tool policy. Điểm giao diện giữa các role là [API contract](api-contract.md); đề xuất sửa contract trước khi hai bên code khác shape.

**Nguồn cần đọc:** [README](../README.md), [kiến trúc](architecture.md), [API contract](api-contract.md), [codemap](codemap.md), [release gates](release-gates.md), ảnh docs/design-ref và [AGENTS](../AGENTS.md).

## Nguyên tắc state và dữ liệu

| State tại browser | Nguồn và vòng đời | Cách kiểm tra |
| --- | --- | --- |
| App session bearer, session ID | POST /demo/session; giữ trong sessionStorage của tab để reload cùng tab, xóa khi 401/hết hạn. Không đưa vào URL, localStorage, log hoặc ảnh chụp. | Tab A/B độc lập; reload cùng tab còn đọc plan; token không lộ qua console. |
| Snapshot ID, version, profile, plans | GET /profile và GET /plans từ backend; profile là state nội bộ, không có profile panel. Text gateway nhận `snapshot_id` hiện tại; các số tài chính chỉ đến từ tool server. | UI không render profile thô; reducer loại response/event gắn session hoặc snapshot cũ. |
| Danh mục profile mock, lịch sử giả lập | Backend seed/API harness: POST /demo/session mặc định `standard`, GET /demo/profiles và GET /ledger/history. Màn sản phẩm không gọi catalog hoặc ledger history. | QA kiểm tra bốn fixture, 12 tháng và đối soát manifest/snapshot qua API; không chọn/xem dữ liệu này trong UI. |
| Active turn, tool call ID, transcript, audio state | FE reducer nhận response `/agent/turns`; transcript chỉ hiển thị tạm, không lưu mặc định. Audio state vẫn là mic permission demo, chưa nối provider event. | Event sai schema/session/turn/snapshot/type/payload bị bỏ; request text mới loại kết quả đến muộn. |
| Draft, idempotency key | `ui.draft` đã validate; key tạo một lần và giữ qua retry/reload cùng tab. Draft gắn với session, snapshot và version. | Draft cũ bị ẩn/xóa sau khi context tải; confirm chỉ qua click UI và dùng lại cùng key. |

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

- [x] F02.1–F02.4: tokens, component shell, demo mic permission state, mobile layout, growing keyboard-friendly composer, insert prompts, voice activity ring around the notch, accessibility và tap targets.
- [x] F02.5 (bổ sung): phone-frame trang trí cho desktop demo; Chrome screenshot ở desktop 1280×900 và viewport điện thoại 390×844 xác nhận frame chỉ hiện trên desktop.
- [x] Chạy lại `cd services/web && npm test -- --run` sau composer CSS/behavior update: 11 files, 60 tests passed; `npm run typecheck`, `npm run build` và mobile/desktop layout E2E cũng xanh (chi tiết ở HANDOFF).

**Phụ thuộc:** F01. **File dự kiến:** src/styles/tokens.css, App shell, components.

1. F02.1 Đo màu, bo góc, spacing từ ảnh docs/design-ref; ghi số đo vào tokens.css. Không bê tên/thương hiệu MoMo vào app như thể là sản phẩm chính thức.
2. F02.2 Tạo header, mascot, greeting, chat bubbles, transcript và workspace. Splash/loading phản ánh việc tạo session/kết nối thật, không hẹn giờ giả.
3. F02.3 Tạo thanh composer cố định: nút chèn prompt demo, textarea tự mở rộng khi focus/gõ, nút gửi, và nút `Nói` chỉ rõ đây là ghi âm câu hỏi. Khi voice state thật chuyển khỏi idle, vòng sáng quanh tai thỏ hiển thị trạng thái; độ cao các vạch phản ứng theo mức âm thanh microphone. Không hiển thị loa như nút mute; đọc câu trả lời chỉ xuất hiện khi voice provider được nối.
4. F02.4 Mobile một cột; hỗ trợ focus, bàn phím, aria-label, text cảnh báo ngoài màu sắc; target mic/confirm tối thiểu 44×44 px.

**Kiểm tra:** mở 375×812 và desktop trong Playwright/DevTools; tab/Enter/Space dùng được. **Đạt khi:** không tràn ngang, không che nút confirm, trạng thái thao tác dễ hiểu trên điện thoại.

## F03 — Session và profile context

**Tiến độ:** session và việc đọc profile/plans vẫn chạy nội bộ. Theo quyết định sản phẩm, profile form/draft UI không còn được mount; profile tiếp tục được lưu trong DB. Tool agent đọc profile được lên kế hoạch ở A03 nhưng agent chưa được nối.

- [x] F03.1: tạo/khôi phục session, GET /profile + GET /plans, bearer giữ trong sessionStorage.
- [x] Code profile form/draft/confirm và idempotency vẫn còn trong repo; hiện không nằm trong luồng sản phẩm.
- [x] Bằng chứng cũ cho hai tab độc lập áp dụng cho session/state trước khi gỡ profile UI; chưa thay thế E2E toàn bộ luồng F09.

**Phụ thuộc:** BE B03/B04; F01. **File dự kiến:** src/api/session.ts, src/state/session.ts; profile editing không nằm trong UI hiện tại.

1. Session hiện tại tạo từ `POST /demo/session` và lưu bearer trong `sessionStorage`; khi có session, frontend đọc `/profile` nội bộ và `/plans`, không render hồ sơ.
2. `ProfileEditor`/preview và `POST /profile/drafts` confirm UI là implementation cũ còn trong repo nhưng đã tháo khỏi app entrypoint. Không đưa form hoặc bảng hồ sơ trở lại màn chat.
3. Sửa hồ sơ qua hội thoại chưa thuộc phạm vi hiện tại. Nếu mở lại, agent chỉ được tạo profile draft typed; FE phải hiển thị preview và yêu cầu chạm xác nhận trước transaction idempotent/receipt.

**Bằng chứng lịch sử:** luồng cũ đã có test hai tab và draft/confirm; bằng chứng đó không có nghĩa editor còn được cung cấp trong UI sản phẩm. Không tồn tại route `PATCH /profile` để ghi thẳng.

## F04 — Workspace từ kết quả server

**Tiến độ:** component registry/card/chart/comparison đã có code; text gateway nối financial-summary, purchase-simulation và draft vào hội thoại. Compare/optimizer chưa có hội thoại; các nút tạm gọi API trực tiếp đã được gỡ khỏi UI theo quyết định sản phẩm.

- [x] F04.1–F04.4: closed registry, summary card, cashflow chart, comparison table và optimizer wiring.
- [x] Nút manual test không còn được mount trong màn sản phẩm; giữ API/tool để agent và QA dùng.
- [x] Text gateway nối summary/purchase/draft và planning comparison/optimizer qua hội thoại; click-through browser cho planning tới draft/confirm/receipt/reload đã có ở F09. Voice provider còn mở.

**Phụ thuộc:** BE B05/B06; F03. **File dự kiến:** src/components/workspace/, registry.ts, chart/table.

1. F04.1 Registry đóng cho ui.cashflow, ui.comparison, ui.draft, plan.committed, tool.failed; không render HTML/JS từ model hoặc type lạ.
2. F04.2 Thẻ tổng quan hiển thị balance, reserve, available, shortfall từ financial-summary; dùng Intl.NumberFormat('vi-VN') và hậu tố đ.
3. F04.3 Vẽ cashflow series bằng Recharts, có trục ngày/VND, vạch reserve và bảng số liệu thay thế; biểu đồ không tự tính lại tiền.
4. F04.4 Bảng so sánh cash/installment/defer và optimizer: tổng phí, số dư thấp nhất, vi phạm reserve, mục tiêu chưa đạt, giả định/nguồn dữ liệu. Nếu input trả góp thiếu phí/ngày kỳ đầu, hiện câu hỏi bổ sung.

**Kiểm tra:** fixture demo từ API hiển thị 35.000.000 đ balance, 15.000.000 đ reserve, 12.000.000 đ available; trả ngay 25 triệu hiện thiếu sàn 13 triệu. **Đạt khi:** card, chart và bảng cùng số và cùng snapshot ID; không có số mock trong build release.

## F05 — Reducer sự kiện và ngắt lời

**Tiến độ: reducer và text-turn stale filtering đã có code/test; ngắt audio qua provider còn mở.** F05 không có nghĩa là voice adapter đã triển khai.

- [x] F05.1 Chặn response/event sai `schema_version`, type ngoài allowlist, session, turn, snapshot hoặc payload sai shape; không render HTML tùy ý.
- [x] F05.2 Mỗi text submit bắt đầu một request generation mới; abort request trước đó và bỏ response cũ kể cả khi nó trả về muộn.
- [x] F05.4 Khi session/snapshot đổi, xóa workspace event cũ; 409 được hiện thành lỗi có thể thử lại. Agent draft được kiểm session/snapshot/version trước khi hiển thị hoặc xác nhận.
- [ ] F05.3 Voice barge-in còn mở: chưa có provider audio để dừng, VAD hoặc event adapter; text input mới chỉ hủy/supersede request text.

**Kiểm tra FE:** `cd services/web && npm test` (8 files, 38 passed), bao gồm stale turn/session/snapshot/type/payload, response race, snapshot horizon, draft confirm và reload/idempotency. Browser flow local bổ sung stale/unsupported-event và draft checks; evidence chính xác ở F09. **Giới hạn:** chưa có bằng chứng audio cũ dừng khi người dùng ngắt lời.

## F06 — Xác nhận plan và lịch sử

**Tiến độ đã review: HOÀN TẤT theo unit test và API smoke.**

- [x] F06.1–F06.4: plan draft card, idempotency key ổn định, confirm/history, restore qua draft và stale-snapshot handling.
- [x] Hook/unit tests, request/response shapes được đối chiếu với backend thật và browser click-through local draft → confirm → receipt đã pass (evidence ở F09). Double-click, refresh giữa request và network retry cùng key chưa được chứng minh.

**Phụ thuộc:** BE B07; F04/F05. **File dự kiến:** DraftCard, ConfirmAction, PlanHistory.

1. F06.1 DraftCard hiện phương án, phí, ngày, ảnh hưởng đến reserve và mục tiêu; trạng thái dùng hồ sơ hiện tại thay cho snapshot ID/version nội bộ. Nút hủy và nút xác nhận tách rõ.
2. F06.2 Tạo crypto.randomUUID() một lần cho từng draft, giữ trong state/sessionStorage để retry cùng key. Khóa nút khi đang gửi, nhưng vẫn xử lý response replay.
3. F06.3 Sau click/tap gọi POST /plans/{draft_id}/confirm với bearer và Idempotency-Key; nhận receipt, báo xác nhận thành công và GET /plans để cập nhật lịch sử. Không hiển thị ID nội bộ.
4. F06.4 Restore plan cũ đi qua restore-draft, preview và click confirm; 409 stale yêu cầu người dùng tính lại.

**Kiểm tra:** double click, refresh giữa request, mất mạng rồi retry cùng key → một plan/receipt; model nói “lưu” không tạo request confirm. **Đạt khi:** mọi write có hành động UI rõ và plan history đọc từ DB.

## F07 — Giọng nói WebRTC và fallback text

**Tiến độ: text-only partial; provider voice chưa bắt đầu.** `POST /agent/turns` v0.6 dùng bearer + snapshot và gateway deterministic local. Assistant text và event đã qua reducer; financial summary, purchase simulation và draft đi theo response server. Đây chưa phải provider-backed agent hoặc voice path.

- [ ] F07.1 WebRTC chưa tích hợp: browser không gọi `/realtime/session`, không mở provider data channel và không nhận audio.
- [ ] F07.2 Provider adapter/transcript partial-final/audio state/mute/end còn mở. Mic hiện chỉ xin quyền rồi đóng media track; không nhận lời nói.
- [x] F07.3 Text input và gợi ý gọi `POST /agent/turns`; horizon gợi ý được gửi thành ngày ISO tường minh, assistant text/event chỉ render sau validation reducer. `ui.draft` mở preview, confirm cần click và dùng idempotency key.
- [x] F07.4 HTTP 401/409/422/429/5xx và network/timeout được chuyển thành thông báo text; provider/mic disconnect flow chưa có.
- [x] G5 browser fallback. `npm run test:e2e:mic` chạy Chromium với quyền mic bị từ chối thật, offline rồi reconnect, và đối chiếu UI với kết quả API thật. `npm run test:e2e` chạy cùng bộ hiện có trong CI.

**Kiểm tra text-only:** `cd services/web && npm test`, `npm run typecheck`, `npm run build`; local browser E2E được ghi ở F09. **Giới hạn:** chưa thử mic với speech/provider; không tuyên bố text và voice parity hoặc chất lượng voice.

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

**Trạng thái: local browser E2E đã pass; F09 tổng thể CHƯA HOÀN TẤT.** Gateway, planning nhiều lượt và mic fallback đã chạy trên API/Vite local qua HTTP/SQLite; đây không phải bằng chứng staging/public, HTTPS, thiết bị thứ hai hoặc voice provider. Phone-frame và viewport nhỏ không được tính là app native/điện thoại thật.

**Phụ thuộc:** F01–F08; BE B09/B10; AI A07. **File dự kiến:** services/web/e2e/, CI config.

1. [x] F09.1 Local browser E2E cho summary/horizon, stale và unsupported events, unsupported intent không gọi tool, snapshot conflict, session isolation, draft preview, không auto-commit, reload giữ draft/key và explicit confirm/receipt.
2. [x] Planning multi-turn E2E: start workflow → hỏi mục tiêu/điều kiện → nhận so sánh có provenance → đổi điều kiện → stale workflow và option cũ đều trả 409, preview cũ không render → draft → click confirm → receipt → reload vẫn thấy kế hoạch. Script `services/web/e2e/planning-workflow.spec.mjs` dùng API/Vite proxy thật; chọn fixture synthetic `steady_salary` để có hai mục tiêu đổi qua lại, không stub phản hồi tài chính.
3. [ ] F09.2 Chưa thử tay trên thiết bị thứ hai qua HTTPS với mic/loa/ngắt lời; viewport 375×812 trong Chromium không thay thế bước này.
4. [ ] F09.3 Chưa có evidence cho CI chạy test:e2e cùng Docker/PostgreSQL integration trên checkout sạch.
5. [ ] F09.4 Chưa kiểm CORS/HTTPS/CSP/quota/log trên public URL.

**Evidence local đo ngày 29/11:** PowerShell tại `services/web`: `$env:WEB_URL='http://127.0.0.1:8080/'; npm run test:e2e` → exit 0; output `text gateway browser flow: summary/horizon, stale and unsupported events, session isolation, draft/confirm passed`. Playwright Core 1.65.1, headless Chromium dùng Chrome cài tại `C:/Program Files/Google/Chrome/Application/chrome.exe`, viewport 375×812, Docker web/API local qua HTTP/SQLite. E2E không kiểm voice, HTTPS, thiết bị thứ hai hoặc public deploy.

**Evidence planning local đo ngày 30/11:** SQLite DB tạm qua `$env:FINTWIN_DB_PATH = Join-Path $env:TEMP 'fintwin-planning-e2e.sqlite'; uv run --frozen --extra dev uvicorn fintwin.app:app --app-dir services/api --host 127.0.0.1 --port 8000`; Vite dev server qua `npm run dev -- --host 127.0.0.1 --port 5173` (proxy `/api` → `127.0.0.1:8000`). Từ `services/web`, `$env:WEB_URL='http://127.0.0.1:5173/'; npm run test:e2e:planning` → pass **hai lần**; output `planning browser flow: clarification, forecast provenance, constraint revision, stale workflow/option 409, draft/confirm/receipt/reload passed`. Cùng URL, `npm run test:e2e` → exit 0 với ba output: text gateway pass, planning flow pass, mic fallback/offline/recovery pass. Confirmation test giữ receipt hiển thị trong lúc `GET /profile` và `GET /plans` sau commit còn đang chạy. Build vẫn có cảnh báo bundle JS 701.75 kB. Test này dùng local HTTP/SQLite, không kiểm public deploy, HTTPS, thiết bị thứ hai hoặc voice provider.

**Đạt khi:** G4/G5 và phần FE của G6 có URL, thiết bị, trình duyệt, lệnh và kết quả thật; hiện E2E local chỉ là một phần bằng chứng, không đóng gate và không tính mock là release.

## Mốc bàn giao

| FE hoàn thành | Gửi cho | Bằng chứng tối thiểu |
| --- | --- | --- |
| F01/F02 | BE/AI | URL local, npm ci/typecheck/build xanh, ảnh 375×812 |
| F03/F04 | BE | Contract response thật, fixture số tiền và snapshot đúng |
| F05 (text path có code; voice interrupt còn mở) | AI/BE | Reducer stale-event/race tests; provider audio interrupt chưa có |
| F06 | AI/BE | Test double confirm/retry và receipt |
| F07 (text partial; voice mở) | AI | Text gateway E2E; mic/provider transcript/audio chưa có |
| F08/F09 (local Docker/E2E có evidence; release mở) | Integration/QA | Local HTTP E2E pass; HTTPS, thiết bị thứ hai và public URL còn mở |

Sau từng slice, ghi ID bước, file đổi, lệnh/kết quả, URL và giới hạn vào [HANDOFF](../HANDOFF.md). Nếu API/voice chưa có, FE có thể dùng fixture để dựng UI nhưng không ghi gate PASS.

## F10 — Mock profile/ledger backend (không hiển thị trong sản phẩm)

**Tiến độ:** backend seed, schema và API đã có; UI profile/history đã bị gỡ theo quyết định sản phẩm. `docker compose up --build -d web` sau thay đổi dựng web thành công (`npm run build` chạy trong Dockerfile); GET `/` trả HTTP 200. Backend pytest cho lát cắt mock-ledger chưa chạy.

- [x] Backend giữ bốn fixture (`standard`, `steady_salary`, `variable_income`, `tight_budget`) và seed ledger 12 tháng trong transaction tạo session.
- [x] API harness có thể chọn profile và đọc history theo bearer để QA/pipeline; frontend sản phẩm không gọi hai API này.
- [x] Tạo session từ UI luôn dùng profile mặc định `standard`; thay đổi profile không phải thao tác người dùng trong màn chat.

**Giới hạn:** agent chưa có tool router; `/tools/forecast-cashflow` hiện vẫn dùng cashflow khai báo và chưa đọc ledger. Backtest theo thời gian là việc kế tiếp trong IL02; không được xem số synthetic là độ chính xác thực tế.
