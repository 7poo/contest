# Kế hoạch release — Các tầng mở rộng (Semantic / Predictive / Personalization / Ingestion)

**Trạng thái ngày 29/11:** IL01 module, IL03 CSV parser và IL04 helper đã có; IL02 là forecast prototype trên dữ liệu tổng hợp; IL05 chưa bắt đầu. Working tree có route code cho IL01/IL02 và wiring IL04 vào optimizer, cùng test mới trong `app.py`/`tests/test_api.py`; các thay đổi này chưa được xác minh bằng lệnh test/handoff nên vẫn để mở. IL03 chưa có HTTP/UI flow. Đây là một **giai đoạn mở rộng**, không thay thế `docs/release-plan-be.md` (B01–B02 còn phần việc, B08–B10 vẫn mở) hay `docs/release-plan-ai.md` (A01–A07 chưa triển khai do thiếu provider credential). Xem `docs/architecture-intelligence-layers.md` để biết trạng thái từng tầng.

**Phụ thuộc tối thiểu:** B05/B06 (`finance.py`, `optimizer.py`) đã PASS cục bộ (gate G1, xem `docs/release-gates.md`) — mọi bước dưới đây build **trên** engine đó, không viết lại. Không bước nào ở đây được bắt đầu nếu nó phá vỡ test đang xanh của B05/B06.

**Phụ trách:** Finance sở hữu IL01/IL02/IL04/IL05 (mở rộng từ `services/api/fintwin/finance.py`/`optimizer.py` theo đúng ownership map ở `AGENTS.md`). Backend/data sở hữu IL03 (ingestion là một đường ghi mới vào Ledger, cùng họ với `POST /profile/drafts`). Đổi interface (route mới, tool mới) phải cập nhật `docs/api-contract.md` trước khi triển khai song song — xem mục "Đề xuất v0.3" ở đó.

**Nguồn cần đọc:** [README](../README.md), [kiến trúc bảy tầng](architecture-intelligence-layers.md), [kiến trúc](architecture.md), [API contract](api-contract.md), [codemap](codemap.md), [release gates](release-gates.md), [AGENTS](../AGENTS.md). Đề xuất gốc (bản chat/docx bảy tầng) là đầu vào sản phẩm, không phải nguồn sự thật — hành vi hiện tại do code/test/contract quyết định, giống mọi role khác trong repo này.

## Ranh giới bắt buộc (áp dụng cho cả bốn bước dưới)

| Được làm | Không được làm |
| --- | --- |
| Thêm metric/forecast/điểm ưu tiên như **input** cho draft đã có (`POST /plans/drafts`, `optimizer.optimize_goals`) | Tự commit một plan/profile mới ngoài luồng draft → xác nhận UI → transaction idempotent → receipt |
| Semantic Layer sinh SQL **tham số hoá nội bộ**, gọi bởi tool đã allowlist | Model tự viết SQL hoặc semantic layer nhận filter string ghép trực tiếp từ input chưa validate |
| Forecast hiển thị kèm khoảng bất định (quantile/median), tính trước và cache theo `snapshot_id` | Trình bày một con số dự báo như thể là số đã xác nhận bởi `safe_to_spend`/`simulate_purchase` |
| Personalization đọc từ `plans`/`drafts` đã commit | Personalization đọc transcript thô hoặc ghi field tự do vào `audit_events` ngoài allowlist |
| Ingestion (OCR/CSV) tạo **đề xuất giao dịch** chờ xác nhận | Ingestion tự ghi thẳng vào `financial_snapshots`/`cashflow_items` |

## IL01 — Semantic Layer nhẹ (YAML + SQL + Python metric registry)

**Tiến độ đã review: HOÀN TẤT ở mức module nội bộ.**

- [x] IL01.1–IL01.4: ba metric YAML, registry SQLAlchemy tham số hoá, validate filter/period và đối chiếu tay trên fixture.
- [x] Bằng chứng: `tests/test_semantic.py` — 16 passed; full suite tại lần review IL01 — 76 passed/7 skipped; Ruff sạch.
- [ ] Route `POST /tools/query-metric` có code trong working tree, nhưng chưa có test result/handoff xác nhận; AI tool allowlist chưa được cập nhật.

**Phụ thuộc:** B03/B04 (schema + repository đã có). **File dự kiến:** `services/api/fintwin/semantic/metrics.yaml`, `services/api/fintwin/semantic/registry.py`, `tests/test_semantic.py`.

1. IL01.1 Định nghĩa trong YAML 3 metric đầu: `net_cashflow` (thu − chi theo kỳ), `actual_expense` (tổng chi theo category/kỳ), `savings_rate` (1 − chi/thu theo kỳ). Mỗi metric ghi rõ đơn vị (VND nguyên hoặc tỉ lệ 0..1), bảng/cột nguồn.
2. IL01.2 `registry.py` đọc YAML lúc khởi động (không đọc lại mỗi request), expose `query_metric(session_id, metric, filters, period, compare=None) -> MetricResult` — build SQL qua SQLAlchemy `select()` có tham số hoá (không `f"...{filter}"` nối chuỗi trực tiếp từ input).
3. IL01.3 `filters`/`period` validate bằng Pydantic trước khi tới registry (category phải nằm trong enum đã biết, period là `current_month`/`previous_month`/khoảng ngày cụ thể) — input không tin cậy (có thể tới từ model qua L7 sau này) không bao giờ chạm SQL chưa validate.
4. IL01.4 Test đối chiếu tay: trên fixture demo (`finance.demo_snapshot()`), tính tay `net_cashflow`/`savings_rate` một tháng cụ thể, so với `query_metric()` — giống kỷ luật B06 đã dùng cho optimizer.

**Kiểm tra:** `uv run --frozen --extra dev python -m pytest -q tests/test_semantic.py`. **Đạt khi:** 3 metric đầu khớp số tính tay trên fixture; không có nơi nào khác trong code tự viết lại công thức `savings_rate`/`net_cashflow` (DRY qua registry, không phải mỗi tool tự tính).

## IL02 — Predictive baseline (forecast có khoảng bất định)

**Tiến độ: MỘT PHẦN — prototype module, chưa phải dự báo lịch sử thật.**

- [x] IL02.2 phần prototype: `forecast_cashflow(snapshot, horizon_date)` trả median từ `finance.cashflow()` cùng p10/p90 tổng hợp; `basis` luôn là `synthetic`.
- [ ] IL02.1: baseline mùa vụ theo lịch sử chưa làm; hiện median là cashflow xác định đã khai báo, không phải mô hình mùa vụ.
- [ ] IL02.3–IL02.4: chưa có feature engineering/regression, precompute hoặc cache theo snapshot. Route code có trong working tree nhưng chưa kiểm chứng.
- [x] Bằng chứng prototype: `tests/test_forecasting.py` — 8 passed; full suite — 126 passed/7 skipped; Ruff sạch (HANDOFF IL02).

**Phụ thuộc:** IL01 (đọc metric lịch sử qua registry thay vì tự query), dữ liệu lịch sử thật từ IL03 **nếu muốn demo trên dữ liệu không phải fixture tổng hợp** — nếu IL03 chưa xong, chạy trên fixture và ghi rõ "forecast trên dữ liệu tổng hợp, chưa phải lịch sử thật" trong HANDOFF, không báo cáo như đã đo thật (cùng kỷ luật A01.3's "NOT RUN" trong `release-plan-ai.md`). **File dự kiến:** `services/api/fintwin/forecasting.py`, `tests/test_forecasting.py`.

1. IL02.1 Baseline theo mùa vụ trước (vd. trung bình X tuần gần nhất theo ngày-trong-tháng) — làm baseline **trước**, để có cái so sánh khi/ nếu thêm LightGBM; không nhảy thẳng vào ML phức tạp khi chưa có baseline để đo cải thiện.
2. IL02.2 `forecast_cashflow(session_id, horizon_date) -> ForecastResult` trả `median` theo ngày + khoảng (vd. p10/p90) — không bao giờ trả một con số duy nhất không kèm khoảng bất định.
3. IL02.3 Feature engineering tối thiểu nếu dùng regression: `day_of_week`, `days_until_payday`, `spending_last_7/30_days` — tách thời gian train/test theo trình tự thời gian (không shuffle ngẫu nhiên), tránh rò rỉ từ tương lai.
4. IL02.4 Tính trước (precompute) và cache theo `(session_id, snapshot_id)` — không train/tính lại trong lúc một turn giọng nói đang chạy thật (đúng yêu cầu latency ở bản gốc và ở A06 trong `release-plan-ai.md`).

**Kiểm tra:** `uv run --frozen --extra dev python -m pytest -q tests/test_forecasting.py`; so baseline với một fixture lịch sử giao dịch tổng hợp đã biết trước kỳ vọng. **Đạt khi:** forecast luôn kèm khoảng bất định, cache theo snapshot, và có ghi rõ "fixture" hay "lịch sử thật" trong mọi bằng chứng đo.

## IL03 — Data Ingestion tối thiểu (CSV trước, OCR sau nếu còn thời gian)

**Tiến độ: MỘT PHẦN — parser CSV đã có, chưa nối vào draft/UI.**

- [x] IL03.1–IL03.2: pure parser/validator tạo candidate rows và danh sách lỗi; accepted rows được kiểm tra tương thích với `CashflowItemInput`.
- [ ] IL03.3: parser chưa được gọi từ route/UI để tạo `POST /profile/drafts`; chưa có bước import CSV cho người dùng.
- [ ] IL03.4: OCR hoá đơn chưa bắt đầu.
- [x] Bằng chứng parser: `tests/test_ingestion.py` — 30 passed sau review; full suite ở lần review parser — 106 passed/7 skipped; Ruff sạch (HANDOFF IL03).

**Phụ thuộc:** B04 (draft/confirm đã có). **File dự kiến:** `services/api/fintwin/ingestion/csv_parser.py`, (sau) `ingestion/receipt_vision.py`, `tests/test_ingestion.py`.

1. IL03.1 Parser CSV: map cột (ngày, số tiền, mô tả, category thô) → danh sách `CashflowItemInput` **nháp** (chưa validate đầy đủ) — không tự suy category chắc chắn, để trống/`"khác"` nếu không rõ.
2. IL03.2 Validate lại đúng `CashflowItemInput` đã có (VND integer, ngày không trước `as_of`, `recurrence` chỉ `none`/`monthly`) — dùng lại schema đã có ở `app.py`, không viết schema song song.
3. IL03.3 Kết quả parser đi thẳng vào `POST /profile/drafts` đã có (không phải route ghi mới) — người dùng vẫn phải xác nhận trên UI trước khi bất kỳ dòng nào vào `financial_snapshots`. Dòng không chắc chắn (số tiền không đọc được, ngày sai định dạng) bị loại ra một danh sách riêng để hỏi lại, không đoán.
4. IL03.4 (Nếu còn thời gian) OCR hoá đơn qua vision LLM — áp dụng đúng validate ở IL03.2; log **không bao giờ** chứa ảnh gốc hay nội dung hoá đơn thô (PII), chỉ log kết quả đã validate/loại lỗi.

**Kiểm tra:** `uv run --frozen --extra dev python -m pytest -q tests/test_ingestion.py`; thử một CSV có dòng cố ý sai (số âm, ngày tương lai quá xa, thiếu cột) → bị loại/hỏi lại, không crash và không lọt vào draft. **Đạt khi:** ingestion không bao giờ bỏ qua `POST /profile/drafts`/validate đã có; mọi dòng sai bị từ chối tường minh, không âm thầm bỏ qua hay đoán số.

## IL04 — Personalization tối thiểu (behavioral scoring)

**Tiến độ: MỘT PHẦN — helper và optimizer input đã có, chưa chạy trong API route.**

- [x] IL04.1–IL04.4: đọc draft history, tính `priority_hint` xác định, optimizer nhận hint tuỳ chọn; không thêm ghi audit hay schema.
- [ ] Route wiring `fetch_draft_history()` → `compute_priority_hint()` → optimizer có trong working tree; test đã viết nhưng chưa có kết quả chạy/handoff, nên chưa đánh dấu hoàn tất.
- [x] Bằng chứng: `tests/test_personalization.py` cùng `tests/test_optimizer.py` — 23 passed; full suite — 118 passed/7 skipped; Ruff sạch (HANDOFF IL04).

**Phụ thuộc:** B06 (optimizer nhận trọng số goal), B07 (lịch sử `plans`/`drafts` để học từ đó). **File dự kiến:** `services/api/fintwin/personalization.py`, `tests/test_personalization.py`.

1. IL04.1 Đọc lịch sử `plans`/`drafts` đã commit của session (qua `repository.list_plans()`/tương đương) — đếm bao nhiêu lần một loại phương án (trả thẳng/trả góp/tối ưu) được xác nhận, bao nhiêu lần một gợi ý bị huỷ (`status != 'committed'`).
2. IL04.2 Sinh một `priority_hint` nhẹ (vd. trọng số điều chỉnh cho từng category/goal) — đây là **input tuỳ chọn** cho `optimizer.optimize_goals()`, không đổi public API hiện tại của nó nếu không truyền vào (mặc định None/không đổi hành vi cũ).
3. IL04.3 Test: hai lịch sử hành vi khác nhau (một session hay chọn an toàn quỹ dự phòng, một session hay chọn trải nghiệm/mua ngay) phải cho `priority_hint` khác nhau và tái lập được (không random).
4. IL04.4 Không ghi gì mới vào `audit_events` ngoài allowlist đã có; nếu cần một bảng riêng cho profile hành vi, đó là schema change — phải qua `docs/api-contract.md`/`db_schema.py` như mọi schema change khác, không tự thêm cột tự do.

**Kiểm tra:** `uv run --frozen --extra dev python -m pytest -q tests/test_personalization.py`. **Đạt khi:** `optimizer.optimize_goals()` vẫn pass nguyên bộ test B06 khi gọi không có `priority_hint` (tương thích ngược), và cho kết quả khác đúng hướng khi có hint.

## IL05 — Optimization sâu hơn (chỉ khi có nhu cầu MIP thật)

**Trạng thái: ĐÃ ĐÁNH GIÁ, không cần triển khai.** Một phiên Codex CLI độc lập (29/11) đọc `optimizer.py`, bộ test của nó, và tài liệu này rồi kết luận: domain hiện tại (phân bổ vốn cho từng goal) không có lựa chọn rời rạc nào (không "chọn đúng một gói", không goal loại trừ nhau) mà LP liên tục chưa biểu diễn được — không viết code, không sửa file nào. Nếu một ràng buộc nguyên/nhị phân cụ thể xuất hiện sau này (ví dụ sản phẩm thêm tính năng "chọn một gói mua cố định"), đánh giá lại từ đầu theo đúng tiêu chí ở trên, không tự động coi đánh giá này là vĩnh viễn.

**Phụ thuộc:** B06, IL04 (nếu personalization cần optimizer chọn một gói rời rạc). **Không bắt đầu bước này nếu chưa xác định được một ràng buộc cụ thể mà LP liên tục hiện tại không biểu diễn được** — xem `docs/architecture-intelligence-layers.md` §7 lý do.

1. IL05.1 Viết rõ ràng buộc nguyên/nhị phân cần thêm (vd. "chọn đúng một trong N gói mua") thành một bài toán con, **không sửa** `_solve_lp()`/`optimize_goals()` hiện có.
2. IL05.2 Nếu xác nhận cần, dùng OR-Tools CP-SAT cho đúng bài toán con đó; `uv add ortools` qua lockfile (`uv.lock` không tự sửa tay).
3. IL05.3 Áp dụng đúng kỷ luật B06.2: làm tròn VND nguyên rồi tái xác minh bằng số nguyên trước khi trả kết quả — không tin solver cho số cuối.
4. IL05.4 Test: bài toán con có nghiệm nguyên đúng, và toàn bộ test B06 cũ vẫn xanh (không có regression trên phần LP liên tục).

**Kiểm tra:** `uv run --frozen --extra dev python -m pytest -q tests/test_optimizer.py tests/test_optimizer_mip.py`. **Đạt khi:** có bằng chứng cụ thể (ràng buộc nào, vì sao LP không đủ) được ghi vào HANDOFF trước khi đổi solver, không đổi "cho chắc" hay vì bản gốc liệt kê OR-Tools.

## Mốc bàn giao

| Hoàn thành | Gửi cho | Bằng chứng tối thiểu |
| --- | --- | --- |
| IL01 | IL02/IL04, AI (A03 nếu thêm tool mới) | Metric khớp tính tay trên fixture, SQL tham số hoá (không string-format input) |
| IL02 | Finance, AI (nếu lộ ra tool giọng nói) | Forecast luôn kèm khoảng bất định, cache theo snapshot, ghi rõ fixture hay dữ liệu thật |
| IL03 | Finance (IL02 cần dữ liệu thật), Backend/data | Dòng CSV sai bị từ chối tường minh; vẫn qua đúng `POST /profile/drafts` |
| IL04 | Finance (nối vào optimizer) | `optimize_goals()` tương thích ngược; hint tái lập được |
| IL05 | Finance | Ràng buộc MIP cụ thể đã ghi lý do trước khi đổi solver; test B06 cũ vẫn xanh |

Mỗi bước hoàn thành ghi vào [HANDOFF](../HANDOFF.md): ID bước, file đổi, lệnh/kết quả thật, giới hạn còn lại (đặc biệt: fixture hay dữ liệu thật, NOT RUN nếu thiếu gì). Không nâng `docs/release-gates.md` từ bước nào ở đây — các gate G0–G6 đo một phạm vi khác (MVP giọng nói/workspace); nếu muốn các tầng này có gate riêng, đề xuất thêm gate mới ở đó trước, đừng tự gắn PASS vào gate sẵn có.
