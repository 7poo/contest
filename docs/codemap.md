# Sơ đồ mã nguồn: hành vi → nguồn code, và trạng thái chia sẻ

Lý do file này tồn tại: nghiên cứu về harness cho coding agent (`docs/research-coding-harness-2026-11-27.md`, bài Harness Handbook) cho thấy khi harness/codebase lớn lên, việc tìm ra file nào triển khai một hành vi nào đó — và ai khác đang đọc/ghi cùng trạng thái đó — trở thành điểm nghẽn, và việc va chạm (collision) giữa các agent là rẻ để tránh nếu bản đồ này được ghi lại thành văn bản thay vì mỗi phiên lại tự suy luận lại từ đầu.

Bản đồ này được **duy trì bằng tay**, không sinh ra từ static analysis (codebase hiện tại chỉ có bốn file; việc tự sinh bản đồ sẽ là dư thừa). Giữ cho file này trung thực: nếu số dòng trong một mục không còn khớp với code, hãy sửa mục đó ngay trong cùng lần thay đổi, không để lại sau. Nếu không có thời gian sửa một mục đã cũ, hãy đánh dấu `[STALE]` thay vì xoá âm thầm.

## L1 — Tổng quan hệ thống

Một backend FastAPI (`services/api/fintwin/`) nắm giữ snapshot tài chính của người dùng (số dư, hạn mức dự trữ, các khoản thu/chi theo lịch) trong SQLite, cung cấp các tool tính toán tài chính chỉ-đọc, và chỉ commit thay đổi plan qua đúng một luồng draft → confirm → transaction có idempotency. Hiện **chưa có** lớp LLM/giọng nói nào được nối vào (xem `docs/release-gates.md`).

## L2 — Các module

| Module | Trách nhiệm |
| --- | --- |
| `finance.py` | Toán cashflow thuần, số nguyên VND. Không I/O, không có khái niệm session. |
| `app.py` | App FastAPI: schema SQLite, xác thực session, các endpoint, transaction draft/confirm. |
| `events.py` | Kiểm tra một UI event envelope so với turn/snapshot hiện tại trước khi một UI adapter được phép render nó. |
| `db_schema.py`, `db/migrations/` | Schema PostgreSQL release và migration Alembic đầu tiên; **chưa được app.py sử dụng**. SQLite hiện tại vẫn là nguồn dữ liệu runtime. |

## L3 — Các mục hành vi

### `finance.py`
- `CashItem`, `Snapshot`, `CashPoint` — [finance.py:8-28](../services/api/fintwin/finance.py#L8-L28) — ba kiểu giá trị (value type) mà mọi thứ khác được xây dựng từ đó. `Snapshot` là immutable; một snapshot mới được tạo mỗi khi có thay đổi (xem bảng trạng thái chia sẻ bên dưới).
- `cashflow()` — [finance.py:31-47](../services/api/fintwin/finance.py#L31-L47) — chiếu (project) số dư hàng ngày từ một snapshot cộng thêm các khoản mục mới. Mọi hàm khác (`safe_to_spend`, `simulate_purchase`) đều gọi hàm này; đây là nơi một lỗi cashflow thực sự sẽ xuất hiện.
- `safe_to_spend()` — [finance.py:50-61](../services/api/fintwin/finance.py#L50-L61) — số tiền tối thiểu phía trên hạn mức dự trữ, tính từ hiện tại đến một ngày horizon.
- `simulate_purchase()` — [finance.py:72-122](../services/api/fintwin/finance.py#L72-L122) — so sánh trả thẳng/trả góp/trì hoãn. Phần phân bổ (amortization) trả góp: [finance.py:100-105](../services/api/fintwin/finance.py#L100-L105).
- `demo_snapshot()` — [finance.py:125-141](../services/api/fintwin/finance.py#L125-L141) — fixture dùng cho cuộc thi (số dư 35 triệu, dự trữ 15 triệu). Cả test và `/demo/session` đều phụ thuộc vào đúng các số này; đổi số sẽ làm hỏng các assertion hard-code trong `tests/test_finance.py`.

### `app.py`
- Schema SQLite (`sessions`, `drafts`, `plans`, `idempotency`) — [app.py:92-113](../services/api/fintwin/app.py#L92-L113) — xem bảng trạng thái chia sẻ bên dưới để biết ai đọc/ghi từng bảng.
- `current_session()` — [app.py:115-126](../services/api/fintwin/app.py#L115-L126) — nơi duy nhất một bearer token được chuyển thành một row session. Danh tính không bao giờ lấy từ body request hay từ một LLM.
- `POST /demo/session` — [app.py:132-146](../services/api/fintwin/app.py#L132-L146) — tạo một row session với `version=1` và một snapshot demo mới.
- `PATCH /profile` — [app.py:152-172](../services/api/fintwin/app.py#L152-L172) — nơi duy nhất `sessions.version` được tăng lên.
- `POST /plans/drafts` — [app.py:191-207](../services/api/fintwin/app.py#L191-L207) — ghi một row `drafts` với `status='pending'` và `base_version` được gắn (pin) theo version của session tại thời điểm tạo draft.
- `POST /plans/{draft_id}/confirm` — [app.py:209-259](../services/api/fintwin/app.py#L209-L259) — đường commit duy nhất trong toàn bộ app. Thực hiện theo thứ tự: kiểm tra replay idempotency, draft tồn tại và vẫn `pending`, `sessions.version == drafts.base_version` (từ chối draft đã cũ), sau đó insert vào `plans` + chuyển `drafts.status` + ghi lại idempotency key, tất cả trong một transaction `BEGIN IMMEDIATE` duy nhất.

### `events.py`
- `accept_event()` — [events.py:20-29](../services/api/fintwin/events.py#L20-L29) — cổng kiểm tra duy nhất mà một UI adapter phải gọi trước khi render một event tool/plan. **Chưa được gọi trong `app.py`** — hiện repo chưa có cơ chế theo dõi turn/active-turn trong API, nên hàm này hiện chưa có nơi nào gọi tới. Khớp với `docs/release-gates.md` gate G2 (PARTIAL) và G4 (NOT STARTED). Đừng giả định cơ chế này đã được enforce end-to-end cho đến khi có nơi thực sự gọi nó.

### PostgreSQL release schema (chưa nối vào app)
- [db_schema.py](../services/api/fintwin/db_schema.py) định nghĩa 9 bảng mục tiêu, ràng buộc VND và khóa ngoại ghép để scenario/draft/plan không trỏ sang object của session khác. B03.1 đã bỏ các `ForeignKey(...)` đơn thừa trên cột đã được một `ForeignKeyConstraint` ghép bao phủ (không bớt an toàn, chỉ bớt một constraint-check trùng): `scenarios.snapshot_id` ([db_schema.py:105](../services/api/fintwin/db_schema.py#L105), composite `fk_scenarios_snapshot_owner` ở [L110-114](../services/api/fintwin/db_schema.py#L110-L114)), `drafts.base_snapshot_id` ([L126](../services/api/fintwin/db_schema.py#L126), composite `fk_drafts_snapshot_owner` ở [L134-138](../services/api/fintwin/db_schema.py#L134-L138)), `plans.draft_id` (vẫn giữ `unique=True`, [L152](../services/api/fintwin/db_schema.py#L152), composite `fk_plans_draft_owner` ở [L161-165](../services/api/fintwin/db_schema.py#L161-L165)), `plans.previous_plan_id` ([L156](../services/api/fintwin/db_schema.py#L156), composite `fk_plans_previous_owner` ở [L166-170](../services/api/fintwin/db_schema.py#L166-L170)), và `idempotency.draft_id` ([L182](../services/api/fintwin/db_schema.py#L182), composite `fk_idempotency_draft_owner` ở [L186-190](../services/api/fintwin/db_schema.py#L186-L190)). Không có `UniqueConstraint`/`CheckConstraint`/`ForeignKeyConstraint` ghép nào bị xóa. [Migration 0001](../db/migrations/versions/0001_initial.py) được sửa khớp cùng lần (cùng revision, chưa từng apply vào DB thật nào) và tạo schema này trong PostgreSQL riêng bằng Alembic; không đọc/ghi `fintwin.db`.
- [repository.py](../services/api/fintwin/repository.py) (B03.3) — lớp transaction cho PostgreSQL: `confirm_plan()` làm đúng bất biến atomicity mà `confirm_plan` SQLite trong `app.py` đã theo (insert `plans` + chuyển `drafts.status` + ghi `idempotency` + ghi `audit_events` trong một transaction do caller mở bằng `engine.begin()`); raise exception thay vì âm thầm thành công khi draft không tồn tại/đã commit/snapshot cũ/idempotency key trùng draft khác. **Chưa được `app.py` gọi** — `app.py` vẫn dùng SQLite; B04 mới nối route sống sang module này.
- [seed.py](../services/api/fintwin/seed.py) (B03.4) — `seed_demo_session()` tạo một session/snapshot demo tổng hợp (không phải dữ liệu thật) khớp fixture 35 triệu/15 triệu đã đóng băng ở B01.3; gọi lại với cùng `session_id` là no-op (không insert trùng). Docstring của module ghi chính sách TTL/cleanup dự kiến cho demo sessions/drafts (chưa có code sweeper nào thực thi).
- [test_postgres_schema.py](../tests/test_postgres_schema.py) và [test_db.py](../tests/test_db.py) (mới, B03.3) chạy khi có `FINTWIN_POSTGRES_URL`, dùng container Postgres thật qua `compose.pgtest.yaml` (không phải SQLite) để kiểm khóa ngoại ghép, current snapshot owner, idempotency key, và — trong `test_db.py` — tính atomicity của `repository.confirm_plan()` (replay cùng key chỉ một row plan, key trùng cho draft khác bị từ chối và không ghi gì, snapshot cũ bị từ chối và không ghi gì, draft của session khác bị từ chối). Việc test này pass **không** chứng minh API đã dùng PostgreSQL; `app.py` vẫn dùng SQLite.

## Bảng trạng thái chia sẻ (mutable — phải biết trước khi đụng vào)

| Trạng thái | Được ghi bởi | Được đọc bởi | Ghi chú |
| --- | --- | --- | --- |
| Bảng `sessions` (`snapshot_json`, `version`) | `create_demo_session` (insert), `patch_profile` (update, tăng `version`) — [app.py:132-146](../services/api/fintwin/app.py#L132-L146), [app.py:152-172](../services/api/fintwin/app.py#L152-L172) | `current_session`, `get_profile`, mọi endpoint gọi `_snapshot_from_json(session[...])` | `version` là token kiểm soát tương tranh kiểu optimistic; xem `drafts.base_version` bên dưới. |
| Bảng `drafts` | `create_draft` (insert) — [app.py:191-207](../services/api/fintwin/app.py#L191-L207); `confirm_plan` (update `status`) — [app.py:250-254](../services/api/fintwin/app.py#L250-L254) | `confirm_plan` | `result` của một draft được tính một lần duy nhất lúc tạo draft và không bao giờ tính lại lúc confirm — confirm chỉ kiểm tra lại version, không chạy lại `simulate_purchase`. |
| Bảng `plans` | `confirm_plan` (insert) — [app.py:250-253](../services/api/fintwin/app.py#L250-L253) | `list_plans` — [app.py:261-279](../services/api/fintwin/app.py#L261-L279) | Chỉ được append; không có chỗ nào trong repo update hoặc xoá một row plan. |
| Bảng `idempotency` | `confirm_plan` (insert) — [app.py:255-257](../services/api/fintwin/app.py#L255-L257) | `confirm_plan` (kiểm tra replay) — [app.py:219-233](../services/api/fintwin/app.py#L219-L233) | Khoá theo `(session_id, request_key)`; dùng lại key với một `draft_id` khác sẽ trả về 409, không ghi đè âm thầm. |
| File `fintwin.db` | chỉ app này, qua ba bảng trên | chỉ app này | Không bao giờ sửa tay từ shell — được enforce bởi `scripts/harness/block-protected-writes.sh` (xem `AGENTS.md`, "Enforcement layer"). |
| Trạng thái turn/active-turn của session (các tham số `active_turn`, `snapshot_id` trong `events.py`) | chưa có gì trong repo ghi vào | `accept_event` | Hợp đồng placeholder cho UI adapter tương lai; hiện chưa có nơi gọi thực sự nên chưa có va chạm, nhưng người tiếp theo thêm nó nên đọc `events.py:20-29` trước. |
| PostgreSQL test/release schema (`FINTWIN_POSTGRES_URL`) | Alembic migration; `repository.confirm_plan()` (plans/drafts/idempotency/audit_events trong một transaction); `seed.seed_demo_session()` (sessions/financial_snapshots/cashflow_items/goals); test PostgreSQL | `repository.list_plans()`; test PostgreSQL | DB riêng, không đồng bộ với SQLite. `repository.py`/`seed.py` đã được chứng minh bằng test container Postgres thật (`compose.pgtest.yaml`), nhưng **chưa được `app.py` gọi** — app runtime vẫn chỉ đọc/ghi SQLite. Chưa chuyển G2 sang PASS vì route sống chưa nối (B04). |

## Giữ file này trung thực

- Khi thêm hoặc di chuyển một hành vi, cập nhật mục tương ứng (và range dòng) trong cùng lần thay đổi, không để làm sau.
- Khi không chắc một mục còn khớp với code (ví dụ lúc sửa gấp trước hạn thi), đánh dấu `[STALE: cần kiểm tra lại]` thay vì để một số dòng sai — một con trỏ sai còn tệ hơn một khoảng trống được khai báo trung thực.
- File này nói về *hành vi*, không phải *lịch sử* — nó phải luôn mô tả code đang làm gì bây giờ, không phải nó từng làm gì hoặc tại sao (đó là việc của commit message).
