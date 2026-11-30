# Kế hoạch release — Role Backend, dữ liệu và finance

**Trạng thái ngày 30/11:** B02.3–B02.4 đã có Compose PostgreSQL/Alembic và hướng dẫn README; B03–B07 đã hoàn tất theo evidence ghi dưới đây. B01 còn bước đối chiếu OpenAPI/contract. B08 có text gateway v0.7 và planning workflow nhiều lượt chạy local; realtime/provider và router chung với voice còn mở. B09–B10 chưa bắt đầu. Stack đã chọn: Python 3.12, FastAPI, Pydantic, finance engine Python số nguyên VND, SQLAlchemy 2 Core + psycopg + Alembic, PostgreSQL cho môi trường tích hợp và public, SciPy linprog cho tối ưu mục tiêu. SQLite trong repo vẫn là harness local/test; AI adapter dự kiến chạy trong image API.

**Chốt phạm vi demo:** L1 tạo dữ liệu giả lập và L2 lưu schema/ledger theo session đã hoàn tất. B09/B10 là công việc vận hành/release public; backup/restore và đối soát warehouse trong các mục đó không phải điều kiện để coi L2 MVP demo là done.

**Phụ trách:** BE sở hữu API, DB, Dockerfile API và Compose tích hợp. B05/B06 là phần Finance trong cùng kế hoạch này: nếu nhóm có người thứ tư, giao người đó sở hữu finance.py, optimizer.py và fixture; BE review giao diện/DB. FE sở hữu image web; AI sở hữu adapter/tool policy trong cùng image API. BE nhận phần Integration/QA về migration, CI, backup, deploy và gói release. Thay tên role bằng tên người khi phân công nhóm, không đổi chủ sở hữu file âm thầm.

**Nguồn cần đọc trước khi sửa:** [README](../README.md), [kiến trúc](architecture.md), [API contract](api-contract.md), [codemap](codemap.md), [release gates](release-gates.md), [AGENTS](../AGENTS.md). Đề xuất .docx là đầu vào sản phẩm; hành vi hiện tại do code/test/contract quyết định.

## Đích dữ liệu và luồng ghi

| Dữ liệu | Hiện có | Đích trước release |
| --- | --- | --- |
| Phiên | SQLite sessions: ID, token hash, snapshot JSON, version | PostgreSQL sessions: ID, token hash, thời gian tạo/hết hạn, current snapshot ID, version. Token rõ chỉ trả một lần. |
| Hồ sơ | Balance, reserve, dated items trong snapshot JSON | financial_snapshots bất biến; cashflow_items và goals thuộc snapshot; VND nguyên, ngày Asia/Ho_Chi_Minh. |
| Kịch bản | Kết quả mô phỏng trả qua API, chưa có scenario ID bền | scenarios có owner, snapshot ID, assumptions/result đã validate, thời điểm tạo. |
| Bản nháp và kế hoạch | drafts, plans, idempotency | Draft có kind/base version/expiry; plan append-only có previous plan; idempotency lưu receipt để replay. |
| Audit | Chưa có | audit_events chỉ có loại sự kiện, request ID, object ID, thời điểm và metadata allowlist; không chứa audio, token, key hoặc đầu vào tài chính thô. |

Mọi thay đổi tài chính đi theo **draft → click xác nhận trên UI → transaction DB idempotent → receipt**. Route PATCH /profile hiện ghi trực tiếp và là lỗ hổng cần đóng ở B04. LLM không tính tiền cuối và không chọn session ID. Reserve là sàn, không phải expense.

## B01 — Khóa contract và fixture trước khi chia code

**Tiến độ đã review:**

- [x] B01.1–B01.3: wire shape v0.2, mã lỗi, owner/version và fixture được ghi trong `docs/api-contract.md`; route mới vẫn ghi rõ CHƯA triển khai.
- [x] B01.4: test bảo đảm tool tài chính dùng snapshot của session đã xác thực; host pytest 12 passed, Ruff pass.
- [ ] Đối chiếu OpenAPI v0.2 với contract sau khi các route mới được hiện thực; đây là gate của từng slice BE tiếp theo.

**Đầu vào:** code trong services/api/fintwin, tests hiện có, đề xuất v0.2 tại [API contract](api-contract.md). **Bàn giao cho:** FE F03/F05 và AI A03/A04.

1. B01.1 Liệt kê từng route hiện có và route dự kiến; chốt request/response JSON, mã 401/404/409/422/429, snapshot ID và version. Ghi rõ route nào chưa triển khai.
2. B01.2 Chốt shape cho profile draft/receipt, scenario ID, optimize result, UI event và text fallback. Mọi route nhận identity từ bearer server, không nhận user/session ID từ model.
3. B01.3 Đóng băng fixture demo 35 triệu balance, 15 triệu reserve, 8 triệu nghĩa vụ trước lương; ghi horizon và expected 12 triệu safe-to-spend. Trả góp thiếu tổng phí hoặc ngày kỳ đầu phải hỏi lại/422.
4. B01.4 Ghi fixture JSON và test case dự kiến cho lỗi/bất biến tiền; test route mới được thêm khi triển khai từng slice. Cập nhật codemap nếu code/shared state đổi.

**Kiểm tra:** chạy uv run --frozen --extra dev python -m pytest -q và uv run --frozen --extra dev ruff check .; đối chiếu route **đã có** trong OpenAPI với contract, đánh dấu route mới là chưa triển khai. **Đạt khi:** FE/AI có một bộ fixture/shape được thống nhất và biết phần nào vẫn là đề xuất.

## B02 — Dựng Docker API và môi trường tích hợp

**Tiến độ đã review:**

- [x] B02.1 Dockerfile.api có runtime không root, test stage; image build và container test 11 passed.
- [x] B02.2 .dockerignore loại DB, .env, .venv, node_modules và audio khỏi build context.
- [x] Lát cắt Compose API + web dùng SQLite volume: `docker compose up --build -d` và smoke qua `/api` thành công.
- [x] B02.3 Compose PostgreSQL + Alembic migration job; `compose.yaml` có `db`/`migrate`/`api`/`web` và `compose.pgtest.yaml` có profile test. Migration 0006–0008 cần được chạy lại trong Postgres trước release để chứng minh chain mới.
- [x] B02.4 README có lệnh start/stop, secret runtime qua biến môi trường và cách refresh DWH; không đưa provider key vào image/repo.

**File:** Dockerfile.api, .dockerignore, compose.yaml, README; `.env.example` và PostgreSQL/migration Compose đã có. FE thêm Dockerfile.web ở F08. Bằng chứng Postgres hiện vẫn là kiểm thử cô lập cũ; chưa coi đó là bằng chứng cho migration 0008 trên máy này.

1. B02.1 Tạo Dockerfile.api nhiều stage: builder cài dependency từ uv.lock bằng uv --frozen; test stage có pytest/Ruff; runtime chỉ chứa app và dependency cần chạy, dùng user không có quyền root, chạy Uvicorn trên 0.0.0.0:8000. Không copy .env, fintwin.db, .venv, khóa hoặc dữ liệu cá nhân.
2. B02.2 Tạo .dockerignore loại .git, .venv, node_modules, DB, audio, artifact, .env và cache. Không truyền secret qua ARG/ENV lúc build; provider key và DATABASE_URL chỉ cấp lúc chạy. Docker khuyến nghị [multi-stage build](https://docs.docker.com/build/building/multi-stage) và [build secrets](https://docs.docker.com/build/building/secrets/) cho trường hợp build cần quyền riêng.
3. B02.3 Tạo Compose với db (PostgreSQL + named volume + pg_isready healthcheck), migrate (job Alembic một lần), api, web và api-tests trong profile test. api chờ migrate thành công; web chờ api healthy. Dùng điều kiện service_healthy/service_completed_successfully theo [Docker Compose](https://docs.docker.com/compose/how-tos/startup-order). Compose không chứa provider key rõ hoặc DB password thật. Toàn bộ stack chỉ chạy sau B03 có migration.
4. B02.4 Ghi README lệnh build/start/stop/log, cách cấp biến môi trường từ máy/secret store, không yêu cầu sửa file .env được bảo vệ bằng shell.

**Kiểm tra hiện tại:** `docker compose config --quiet`; `docker compose up --build -d`; `docker compose --profile test run --rm --build api-tests`; GET `/` và POST `/api/tools/safe-to-spend` qua web proxy. **Đã đo:** hai image build, API healthy, web HTTP 200, fixture `available_vnd = 12000000` và snapshot khớp; Postgres stack có migration job. Còn mở ở B02 là chạy lại chain 0006–0008 trên Postgres và kiểm image/secret metadata trong CI release.

## B03 — Chuyển persistence sang PostgreSQL có migration

**Tiến độ đã review: HOÀN TẤT.**

- [x] B03.1–B03.2: SQLAlchemy Core schema và Alembic migration.
- [x] B03.3: repository/transaction layer, idempotent confirm và audit.
- [x] B03.4: synthetic seed idempotent và chính sách TTL/cleanup được ghi lại.

**Bằng chứng:** `docker compose -f compose.pgtest.yaml run --rm --build api-tests` — 19 passed trên PostgreSQL thật; migration chạy lặp lại an toàn và dữ liệu sống qua restart container (HANDOFF B03).

**Phụ thuộc:** B01/B02. **File dự kiến:** services/api/fintwin/db.py, repository modules, db/migrations, tests/test_db.py.

1. B03.1 Định nghĩa SQLAlchemy Core tables cho sessions, financial_snapshots, cashflow_items, goals, scenarios, drafts, plans, idempotency, audit_events; đặt foreign key, unique, CHECK tiền/priority, index owner/snapshot.
2. B03.2 Tạo Alembic revision đầu và migration chuyển dữ liệu demo cũ theo cách tái lập; không sửa tay fintwin.db hoặc uv.lock. Migration có đường chạy trên DB trống và DB thử đã có data; tránh drop mất plan.
3. B03.3 Tách repository/transaction khỏi app.py; dùng cùng DB transaction cho insert plan, chuyển draft status, ghi idempotency receipt và audit. Dùng PostgreSQL test container trong CI/integration, không coi SQLite là bằng chứng tương đương cho locking.
4. B03.4 Tạo seed synthetic có version, không chứa dữ liệu thật; quy định TTL/cleanup cho demo sessions và drafts.

**Kiểm tra:** docker compose run --rm migrate; docker compose --profile test run --rm api-tests; docker compose up -d; thử restart db/api và đọc lại plan. **Đạt khi:** migration chạy idempotent, hai phiên cô lập, plan sống qua restart, transaction replay cùng key chỉ ghi một row.

## B04 — Session, profile và quyền ghi

**Tiến độ đã review: HOÀN TẤT ở route-level.**

- [x] B04.1–B04.4: session TTL/auth/rate limit, profile drafts, confirm có version/idempotency và kiểm tra session/draft/input.

**Bằng chứng:** host pytest — 25 passed (HANDOFF B04). Các slice B04–B07 sau đó kiểm tra route trên SQLite; chưa chạy lại bộ PostgreSQL sau B03. Rate limiter hiện process-local, cần xử lý trước public reverse proxy.

**Phụ thuộc:** B03. **File dự kiến:** app.py, auth/profile schemas, tests/test_api.py.

1. B04.1 Giữ POST /demo/session và GET /profile; thêm TTL, 401 cho token sai/hết hạn, rate limit tạo phiên. Reset demo bằng tạo session mới; token chỉ lưu hash trong DB.
2. B04.2 Đưa sửa balance/reserve/items/goals vào POST /profile/drafts. Validate VND là integer, giới hạn giá trị/horizon, ngày theo lịch Asia/Ho_Chi_Minh, recurrence có giới hạn.
3. B04.3 POST /profile/drafts/{id}/confirm chỉ chạy sau click FE: kiểm owner, base snapshot/version, Idempotency-Key rồi tạo snapshot mới + tăng version + receipt. Vô hiệu đường PATCH /profile ghi thẳng trước public.
4. B04.4 Thêm test session A/B, draft stale, hai lần confirm, thiếu click ở FE, input transcript/CSV/OCR không tin cậy.

**Kiểm tra:** pytest cho 401/409/422 và đọc GET /profile trước/sau confirm. **Đạt khi:** trước click dữ liệu không đổi; sau click version tăng đúng một, replay trả cùng receipt; không route nào bypass confirmation.

## B05 — Cashflow, safe-to-spend và scenario

**Tiến độ đã review: HOÀN TẤT.**

- [x] B05.1–B05.4: recurrence theo tháng, financial summary, các kịch bản mua hàng và compare-options.

**Bằng chứng:** pytest — 35 passed; cashflow sáu tháng được đối chiếu tay khớp 87.000.000 VND (HANDOFF B05).

**Phụ thuộc:** B03/B04. **File dự kiến:** finance.py, scenario service, app.py, tests/test_finance.py.

1. B05.1 Sinh income/expense định kỳ theo ngày đến horizon, xử lý ngày cuối tháng, leap day và ngày nghĩa vụ trước lương. Chỉ chi và tiền chuyển vào mục tiêu làm giảm balance; reserve chỉ dùng làm ngưỡng.
2. B05.2 Thêm POST /tools/financial-summary dùng finance engine hiện có; trả balance, reserve, available, shortfall, minimum balance, series, snapshot ID.
3. B05.3 Hoàn thiện cash/installment/defer, giữ tổng phí trả góp do người dùng cung cấp; không suy đoán phí. Lưu scenario với assumptions/result/version và trả scenario ID.
4. B05.4 Thêm compare-options chỉ ghép scenario cùng session, snapshot và horizon; mô tả giả định trong response.

**Kiểm tra:** fixture 35 − 8 − 15 = 12 triệu an toàn; mua ngay 25 triệu thiếu sàn 13 triệu; phí thiếu → 422; scenario khác session → 404/403 theo contract. **Đạt khi:** số ở API khớp test fixture, không có phép tính tài chính ở model hoặc FE.

## B06 — Goal optimizer

**Tiến độ đã review: HOÀN TẤT.**

- [x] B06.1–B06.4: LP hai pha hard/soft deadline, làm tròn VND nguyên rồi kiểm lại ràng buộc, kết quả và fixture lỗi.

**Bằng chứng:** pytest — 49 passed; kết quả optimizer có đối chiếu tay để bắt lỗi scaling trước khi hoàn tất (HANDOFF B06).

**Phụ thuộc:** B05. **File dự kiến:** services/api/fintwin/optimizer.py, tests/test_optimizer.py.

1. B06.1 Đổi mục tiêu và dòng tiền theo từng kỳ thành ràng buộc LP: reserve floor, deadline, ưu tiên, không cấp vốn vượt phần thiếu.
2. B06.2 Dùng SciPy linprog/HiGHS; sau khi solver trả, làm tròn sang VND nguyên và chạy lại kiểm tra tất cả ràng buộc bằng số nguyên. Nếu không thể tạo nghiệm nguyên hợp lệ, trả infeasible/reason, không công bố số sai.
3. B06.3 Trả allocation, unmet goals, feasibility và căn cứ; so sánh với scenario mua ngay/trả góp/trì hoãn.
4. B06.4 Test nghiệm khả thi, deadline cứng không khả thi, cashflow âm ngay cả khi allocation = 0, cùng input cho cùng output.

**Kiểm tra:** uv run --frozen --extra dev python -m pytest -q tests/test_optimizer.py. **Đạt khi:** không hạ reserve âm thầm; đầu ra VND nguyên và pass kiểm tra ràng buộc hậu solver.

## B07 — Kế hoạch, khôi phục và audit

**Tiến độ đã review: HOÀN TẤT.**

- [x] B07.1–B07.4: scenario-based plan draft, confirm idempotent, restore thành plan mới và audit metadata allowlist.

**Bằng chứng:** pytest — 60 passed; route-level SQLite, bao gồm stale snapshot, replay receipt, restore và audit (HANDOFF B07). Chưa có lần chạy PostgreSQL mới sau B03.

**Phụ thuộc:** B04–B06. **File dự kiến:** plan service, app.py, tests/test_api.py.

1. B07.1 POST /plans/drafts tính lại từ snapshot/scenario hiện tại, gắn base version, lưu pending và trả preview; model chỉ được tạo draft.
2. B07.2 Confirm trong một transaction có owner/version/expiry check và idempotency unique; receipt chứa plan ID, draft ID, version, thời điểm.
3. B07.3 Restore một plan cũ bằng restore-draft rồi click confirm, tạo plan version mới; giữ bản cũ để đối chiếu.
4. B07.4 Ghi audit metadata allowlist cho draft/confirm/replay/conflict/restore, không log raw finance input.

**Kiểm tra:** double click/retry cùng key → một plan; key cho draft khác → 409; stale snapshot → 409; session khác → không thấy plan; restore tạo bản mới. **Đạt khi:** G2 có evidence đầy đủ, không có lệnh nói nào tự commit.

## B08 — Gateway cho AI và text fallback

**Trạng thái: text workflow đã có, voice/provider chưa hoàn tất.** Contract v0.7 và lát text-only deterministic cục bộ cho `POST /agent/turns` đã có; planning giữ state/revision trong DB, forecast provenance, stale workflow/option trả 409 và browser E2E tới receipt/reload. Chưa có provider, realtime session, hoặc tool router chung cho voice.

**Phụ thuộc:** B04–B07; ghép AI A03–A06. **File dự kiến:** services/api/fintwin/agent/, app.py, events.py.

1. B08.1 Chưa triển khai POST /realtime/session hoặc trao đổi SDP/provider.
2. B08.2 Một phần: text adapter nhận intent typed cho summary, simulation, draft và planning; không có model tool catalog tổng quát, session ID/URL/SQL/confirm luôn bị giữ ngoài input.
3. B08.3 Một phần: `POST /agent/turns` nhận text, dùng bearer session, server cấp turn ID và phát event v1 allowlist cho summary/simulation/draft/comparison.
4. B08.4 Đạt phạm vi text planning: workflow revision/CAS, stale snapshot/workflow/option 409 và event envelope allowlist; interruption/provider event filtering chưa có.

**Kiểm tra:** fake provider adapter gọi tool qua route thật; 401/422/429; tool name lạ bị reject; text và voice cùng kết quả tài chính. **Đạt khi:** UI chỉ nhận allowlisted structured event, không HTML/JS từ model.

## B09 — CI, bảo mật, vận hành Docker

**Trạng thái: CHƯA HOÀN TẤT.** Backend/frontend skeleton CI đã có; CI PostgreSQL, readiness/operations, backup/restore và rà image/secret theo release gate vẫn còn.

**Phụ thuộc:** B02–B08; ghép FE F08 và AI A07. **File dự kiến:** .github/workflows/ci.yml, scripts/check.ps1, Dockerfiles/Compose.

1. B09.1 CI chạy pytest, Ruff, migration trên PostgreSQL, FE typecheck/build/Playwright và docker compose build --pull api web; không chạy test giả thay Postgres cho transaction.
2. B09.2 Thêm /readyz kiểm DB và /health liveness, giới hạn request/voice cost, timeout, log request ID + latency + mã lỗi không chứa PII.
3. B09.3 Thử backup/restore Postgres trên môi trường test; kiểm thử container restart, migration fail, DB unavailable và rollback.
4. B09.4 Rà image/build context/log/source ZIP không có .env, key, token, audio hoặc dữ liệu thật; pin image/dependency theo lockfile.

**Kiểm tra:** powershell -ExecutionPolicy Bypass -File scripts/check.ps1; docker compose config --quiet; docker compose build --pull api web; docker compose up -d; docker compose ps; health/readyz và restore smoke. **Đạt khi:** build từ checkout sạch, mọi service healthy, migration chỉ chạy một lần và test CI xanh.

## B10 — Deploy và bàn giao release

**Trạng thái: CHƯA BẮT ĐẦU.**

**Phụ thuộc:** mọi gate BE/FE/AI; owner Integration/QA trong role BE.

1. B10.1 Deploy image API và image web immutable lên host hỗ trợ Docker/HTTPS luôn hoạt động, PostgreSQL managed có backup. Cấp secret runtime qua host, CORS đúng origin public. Cách đóng gói này thay phương án web static Vercel được gợi ý trước đó để đáp ứng yêu cầu build Docker cho cả hai app.
2. B10.2 Chạy hành trình trên thiết bị thứ hai: tạo session → summary → mô phỏng → optimizer → draft → click confirm → reload → plan tồn tại; thử mic bị từ chối.
3. B10.3 Ghi URL, image digest, migration version, kết quả test, quota và known limits vào HANDOFF.md; cập nhật release-gates.md **chỉ khi có evidence**.
4. B10.4 Chuẩn bị guide, source ZIP, pitch PDF và video demo thật theo đề xuất cuộc thi; rà secret/PII, kiểm URL/quota và lưu biên nhận nộp.

**Kiểm tra:** script/check.ps1, CI, Docker build, E2E và smoke trên HTTPS. **Đạt khi:** G0–G6 có bằng chứng; source ZIP tái dựng được; người ngoài đội hoàn thành hành trình trên URL public. Nếu Docker Engine vẫn tắt, ghi “chưa build”, không ghi PASS.

## Mốc ghép và cách báo hoàn thành

| Mốc | Điều kiện | Bên nhận |
| --- | --- | --- |
| S1 | B01 contract + fixture khóa | FE F03/F05, AI A03/A04 |
| S2 | B03/B04 session + DB + profile draft chạy PostgreSQL | FE F04/F06, AI A02 |
| S3 | B05/B06 scenario + optimizer trả kết quả thật | FE F05, AI A04/A05 |
| S4 | B07/B08 confirm + tool router + event chạy end-to-end | FE F06/F07, AI A06 |
| S5 | B09/B10 Docker, CI, HTTPS và E2E | Cả ba role |

Mỗi bước hoàn thành phải ghi vào [HANDOFF](../HANDOFF.md): ID bước, file đổi, lệnh chạy và kết quả thật, URL nếu có, giới hạn còn lại. Không chuyển gate sang PASS từ mock, ảnh màn hình hoặc kết quả chạy local đơn lẻ.
