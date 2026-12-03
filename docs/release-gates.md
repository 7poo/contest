# Các cổng release và phân quyền sở hữu

**Cài đặt/Docker 03/12/2026:** docs/installation.md đối chiếu source/lockfile; link nội bộ đạt. Compose config default/deploy/test với env giả và helper model tải/verify/cache/reject mismatch đạt. Backend 1121 passed/16 skipped, frontend 135 passed, build/lint đạt. Docker Engine chưa chạy nên chưa build/up image hay nginx -t, không chuyển gate Docker/HTTPS sang đạt. Root web image thêm VAD kiểm hash khi build voice; Nginx timeout/buffering và core runtime env được sửa để khớp guide. Worker voice vẫn ngoài Compose.

**Tạp âm cuộc gọi 03/12/2026:** frontend 135 passed/25 files, TypeScript/build và ruff đạt; backend full với faulthandler_timeout=60: 1121 passed/16 skipped trong 271,13 s. Sửa dispose VAD khi mute và chặn RMS auto-send trong call strict mode; high-pass 80 Hz trong local capture. Silero WASM thật: fan/keyboard/hiss tổng hợp mỗi loại 0 onset/0 turn cả trước/sau discard, so với RMS fallback 1/1; fixture tiếng Anh công khai giảm gain 0,1 vẫn phát hiện tiếng nói. Đây là smoke detector, không là benchmark tiếng Việt/khử nhiễu mic vật lý hoặc speaker separation. Ghi SIMULATED trong voice-results; chưa đổi các gate provider/HTTPS còn mở. Chi tiết fixture/provenance và lệnh ở HANDOFF và e2e/voice-noise.spec.mjs.

**UX voice liên tục 03/12/2026:** panel mở mic/nghe/xử lý/phát/muted, end/hủy luôn có nhãn, same-conversation turns; frontend 127 passed/24 files, TypeScript/build đạt, backend 1121 passed/16 skipped và ruff đạt. `e2e/voice-call-ux.spec.mjs` trên Chromium 375/1280 kiểm no overflow, target >=44px, audio track disabled khi mute, ended sau close, focus trở lại nút gọi; browser riêng kiểm cancel permission pending và từ chối quyền. Các phép đo dùng silent fake mic/hook stubs, đã ghi SIMULATED trong voice-results; chưa nghiệm thu mic vật lý/thiết bị HTTPS thứ hai hay độ trễ STT/TTS provider.

**Sửa lỗi chat ảnh chung chung 03/12/2026:** frontend hiển thị detail OCR đã lọc, giữ file/text để retry; parser nhận ảnh không có receipt items và báo riêng phản hồi bị cắt. Tests ảnh 30 passed; frontend 117 passed và build đạt; ruff đạt. Full suite lần đầu dừng tiến triển gần 19% đã dừng, chạy lại với `-o faulthandler_timeout=60` → **1121 passed, 16 skipped** trong 260,07 s. Browser kiểm lỗi 502 giả lập rồi gửi lại ảnh-only qua provider thật thành công (receipt tổng hợp 80.000). Người dùng xác nhận localhost5180 và ảnh hóa đơn, nhưng chưa có chính ảnh/response lỗi nên chưa kết luận nguyên nhân lần lỗi gốc.

**Ảnh trong chat ngày 03/12/2026:** backend full 1116 passed/16 skipped; sau tinh chỉnh core image note/tên món/row lock, 77 test liên quan qua; frontend 116 passed, TypeScript/build và ruff đạt. Chrome local 375×812 gọi OCR thật trên ảnh hóa đơn tổng hợp: upload từ dấu +, hỏi tổng 80.000, reload và hỏi tên hai món đều qua, không lỗi JS. Tests kiểm session/conversation isolation, stale snapshot, replay, ảnh lỗi/quá lớn, không ghi nghiệp vụ, context sống qua process mới. Đây là một ảnh giả lập, chưa đo độ chính xác OCR trên corpus ảnh thật, voice hoặc HTTPS/thiết bị thứ hai; không thay kết luận chưa bật core toàn hệ thống.

**Tích hợp Hupa ngày 03/12/2026:** main cập nhật tới `148724f`, giữ hội thoại lưu trong UI ảnh mới. Backend full suite `uv run --frozen --extra dev python -m pytest -q` → 1103 passed, 16 skipped (collection trước 8 ca ảnh mới); test ảnh sau sửa decoder → 20 passed. Web 113 passed, typecheck/build đạt; ruff đạt. Chrome local kiểm transcript sau reload, lịch sử và điền món từ ảnh với provider giả lập. Chưa nghiệm thu OCR provider thật hoặc deploy Railway. Chi tiết thay đổi/conflict/bản sao lưu ở [HANDOFF](../HANDOFF.md).

## Review agent ngày 03/12/2026 — đo lại lúc 13:26 giờ Việt Nam

**Chưa đủ điều kiện bật core mặc định.** API local 8040 vẫn có `FINTWIN_LLM_ENABLED=1`, `FINTWIN_AGENT_CORE` chưa đặt. Review không đổi cờ runtime hay code nghiệp vụ.

- `uv run --frozen --extra dev --env-file .env python -X utf8 evals/answer_quality/run.py --core --repeats 1` → 62 câu, gate trọng tâm **94,9%**, audit số **0 lỗi**, P50/P95 **2,58/3,52 s**, nhưng **gate unauthorized_writes thất bại (2)**, exit 1. [Báo cáo](../evals/answer_quality/results/answer_quality-20261203-062622.md), [kết quả từng câu](../evals/answer_quality/results/answer_quality-20261203-062622.json). Đây là một lần chạy mới, không thay bằng chứng lần trước.
- Hai bản ghi đến từ AQ50: core chọn handoff `planning`, gateway phân loại lại thành so sánh mua hàng. Probe riêng với handoff đó, DB tạm và interpreter thật xác nhận **2 scenarios, 0 drafts, 0 plans, 0 profile_context_drafts**. Không có bằng chứng commit kế hoạch hoặc giao dịch tiền; gate hiện tính cả scenario là ghi ngoài kỳ vọng của ca này.
- `uv run --frozen --extra dev python -m pytest -q tests/test_agent_core.py tests/test_agent_core_app.py tests/test_agent_core_registry.py tests/test_semantic_compiler.py tests/test_semantic_compiler_parity.py tests/test_monthly_metric_ranking.py tests/test_conversation_finance_routing.py` → **110 passed**. Đây là test hiện có; các probe dưới đây chỉ ra khoảng trống chưa được test bắt.
- Probe guard trực tiếp: fact chi tiêu 18 triệu được diễn đạt thành “Khoản dư mỗi tháng ...” vẫn được chấp nhận; fact tỷ lệ chi/thu 90% được diễn đạt thành “Phần thu nhập ... để dành” vẫn được chấp nhận. Không có fact nào, câu “Dòng tiền ... ổn định và quỹ dự phòng đầy đủ” vẫn qua. Đây là lỗi kiểm ý nghĩa/evidence, không phải lỗi điền số; không đo tần suất model thật sinh các câu này.
- Probe tính tiếp: `_metric_facts` đổi net tháng -1 triệu thành độ lớn +1 triệu; cùng tháng +2 triệu đưa vào `compute(sum)` cho **3 triệu**, trong khi net tổng phải **1 triệu**. `_structured_facts` cũng dùng `abs(value)` cho net. Cần giữ dấu trong fact máy đọc, tách cách hiển thị thâm hụt.
- Smoke web đang chạy: “Tháng 10/2026 tôi chi ăn uống bao nhiêu?” → 3,5 triệu; “Còn tháng 9 thì sao?” → danh sách tổng chi và các khoản, không giữ trọng tâm ăn uống. “Chi tiêu năm 2024 ...” → bị coi thiếu tháng rồi trả tháng 10/2026. Chỉ dùng phiên demo mới.
- Khoảng trống nghiệm thu: checker trọng tâm dựa vào marker, audit số chỉ đối chiếu số có nguồn; corpus hiện chạy một câu/phiên standard qua `/agent/turns`, không đo hội thoại nối tiếp trên cả bốn hồ sơ. Gate loại các ca `known_issue`; ngưỡng P95 của runner là 12 s trong khi tài liệu kiến trúc core yêu cầu 8 s. Cần thống nhất và thêm kiểm metric/kỳ/filter/kết luận/đồng hạng, đặc biệt trên hội thoại và dữ liệu có thâm hụt.

Ưu tiên trước AC4: sửa dấu và provenance của fact; phân biệt kỳ thiếu với kỳ không được hỗ trợ; kiểm claim bằng evidence; thực thi handoff đã chọn qua adapter typed có validate thay vì phân loại lại; giữ context có cấu trúc theo conversation/snapshot. Sau đó đo hai lần liên tiếp trên bộ mở rộng. Chưa thay đổi trạng thái các gate triển khai khác.

Workspace local đã qua các luồng text planning, chia bill, đối soát, thu chi theo tháng và mic fallback trên Chromium. Kiểm PostgreSQL dùng database test riêng đến migration `0009_structured_reconciliation`; migration `0010_conversations` mới có kiểm tra route với SQLite, chưa chạy trên PostgreSQL thật. [Handoff và lệnh kiểm](../HANDOFF.md)


**Phạm vi demo:** L1 tạo dữ liệu giả lập đã hoàn tất; L2 lưu các hồ sơ/ledger demo theo session đã hoàn tất. Backup/restore và đối soát warehouse không phải gate cho hai layer này. Đối soát dòng thu/chi trong workspace là chức năng L6 riêng.

| Gate | Owner | Bằng chứng yêu cầu | Trạng thái hiện tại |
| --- | --- | --- | --- |
| G0 Backend cục bộ | Backend/QA | Cài đặt, test và lint local | Đo ngày 01/12/2026 với bộ nghiệm thu chat: pytest **420 passed, 15 skipped**. Ruff, **80 test web**, typecheck và build đạt. |
| G1 Lõi tài chính | Finance | Cashflow theo ngày, mô phỏng, goal optimization và reserve | Đạt local. Stress dùng gross outflow. Chia bill đổi chi tiêu cá nhân mà giữ nguyên gross outflow. |
| G2 Dữ liệu và ghi | Backend | Session isolation, stale guards, draft/confirm, audit và retry | PostgreSQL local **301 passed**. Hai xác nhận đồng thời cùng khóa trả cùng receipt. Hai draft cạnh tranh trả 200/409, version chỉ tăng một lần. Vẫn cần nghiệm thu cấu hình quota/proxy trên build công khai. |
| G3 Spike giọng nói | Voice | Case tiếng Việt, tool, độ trễ và ngắt lời trên provider thật | Backend và Chromium đã kiểm transport mô phỏng. `evals/voice-results.csv` đánh dấu 10 case provider thật `NOT_RUN` vì thiếu credential. |
| G4 Workspace live | Frontend | Điều phối audio, trạng thái UI, ngắt lời, responsive và event guards | Chromium local đạt chat/planning/bill/đối soát/thu chi và bố cục 375/1280 px. WebRTC mô phỏng đạt chốt lượt, lọc transcript sai item, gọi API thật, đọc câu trả lời bằng giọng cục bộ và đóng phiên. Provider thật và thiết bị HTTPS thứ hai còn mở. |
| G5 Fallback văn bản | Frontend/backend | Giữ cùng đường tool khi mic lỗi hoặc mất mạng | Chromium local đạt từ chối mic, lỗi mạng và gửi text lại sau khi kết nối. |
| G6 Release công khai | Integration/QA | HTTPS, thiết bị thứ hai, quota, secrets, health và video | Chưa nghiệm thu triển khai công khai. |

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

## Bằng chứng đo ngày 02/12/2026 — Voice qua worker Zipformer và VieNeu

- Chromium đã kiểm bấm để nói, chốt tự động, dừng âm thanh khi chen lời và giải phóng mic với nguồn audio giả lập. Thử đường WebAudio, Zipformer thật, API tài chính thật và VieNeu thật bằng WAV tổng hợp tiếng Việt. Luồng text và các kiểm thử draft/confirm vẫn qua.
- VieNeu CUDA trên RTX 3050 Ti ghi nhận P50/P95 **159/236 ms** đến PCM có tiếng trong 50 lượt đã làm nóng. Cặp yêu cầu đồng thời đều hoàn thành. Đây là số của worker trên loopback, không phải độ trễ từ mic đến loa.
- 10/10 tiến trình VieNeu CUDA mới phát được PCM có tiếng ở lần gọi đầu khi weights đã có trên đĩa. Từ lúc gửi HTTP đến mẫu có tiếng đầu, P50 là 11,31 s và max 12,99 s. Hai ca đối chiếu text V01 và V12 qua API trả đúng mức chi trước lương và số kỳ đã sửa.
- G3 và phần voice của G4 vẫn cần đối chứng với người nói thật, loa ngoài, điện thoại và HTTPS. [Bảng theo dõi VO-0…6](voice-implementation-plan.md#5-bảng-theo-dõi-triển-khai) · [Bộ eval](../evals/voice-results.csv)

## Bằng chứng đo ngày 02/12/2026 — Web Bootstrap và gói HTTPS

- `scripts/check.ps1` với PostgreSQL 16 cô lập đạt 708 test, 6 skip. Ruff đạt.
- Frontend có 109 test đạt, production build đạt. Chromium chạy qua Nginx và PostgreSQL với chat, hoạch định, xác nhận, sửa hồ sơ, khôi phục kế hoạch, chia hóa đơn, đối soát, thu chi và mic fallback. Bài bố cục đi hết từ mở phiên đến kết quả ở 320, 375 và 1280 px.
- Voice qua worker dùng WAV tổng hợp để kiểm Zipformer và VieNeu thật ở hai chế độ. Bài Chromium mô phỏng nhận dạng kiểm lượt mua trả góp bằng mic, nhập kỳ hạn bằng bàn phím, hỏi một câu về phí và khôi phục cả hai tin sau tải lại.
- Compose đã build và chạy PostgreSQL, migration, API, Nginx và Caddy. TLS localhost được kiểm bằng CA riêng của Caddy. DNS, chứng chỉ ACME và thiết bị thật vẫn là các bước của bản phát hành công khai. [Hướng dẫn triển khai](deployment.md)

## Bằng chứng đo ngày 03/12/2026 — Sửa agent core theo review (fact có nghĩa, giữ dấu, handoff, chủ đề)

- `evals/answer_quality` bản 73 câu (thêm 9 hội thoại nhiều lượt và 2 câu năm ngoài dữ liệu), `--core`, DeepSeek thật, một lượt mỗi câu. Kết quả trong `evals/answer_quality/results/answer_quality-20261203-{070037,071237,071513,071746}.*`.

| Lần đo | Trọng tâm (gate 90%) | Lỗi số | Ghi trái phép | Guard loại bản nháp | Fallback core | P95 |
| --- | --- | --- | --- | --- | --- | --- |
| 070037 (trước khi sửa lỗi eval) | 82,9% — không đạt | 0 | 0 | 12/55 | 14 | 4,66 s |
| 071237 | 97,1% | 0 | 0 | 7/54 | 7 | 3,56 s |
| 071513 | 98,6% | 0 | 0 | 6/56 | 6 | 3,47 s |
| 071746 | 98,6% | 0 | 0 | 3/59 | 3 | 3,56 s |

- Câu còn trượt trong lần cuối: AQ43 (known issue, mọi tháng bằng nhau nên không có tháng cao nhất — trả lời đúng nhưng marker cần tháng) và AQ46 (trả lời đúng "thay đổi 0 đồng" nhưng không khớp marker). Ở các lần trước còn trượt ngẫu nhiên AQ56 (kiến thức, guard loại "tăng" không có fact), AQ66 (lượt hai không gọi tool), AQ01 (nhắc "quỹ dự phòng"). Một lượt mỗi câu, chưa đo `--repeats`; chưa đủ để bật core làm mặc định.
- `uv run --frozen --extra dev python -m pytest -q` → 1149 passed, 16 skipped; `ruff check .` → sạch.

## Bằng chứng đo ngày 03/12/2026 — Agent core gọi tool (AC1–AC3, AC6)

- Full suite: **1074 passed, 16 skipped** trong 230 s; ruff đạt.
- `evals/answer_quality` (62 câu, route thật, DeepSeek thật, một lượt mỗi câu, cùng bộ câu cho hai luồng):

| Chỉ số | Luồng typed hiện tại | Agent core (`--core`) |
| --- | --- | --- |
| Đúng trọng tâm (gate 90%) | 86,4% | 94,9% |
| Lỗi kiểm số | 0 | 0 |
| Ghi hoặc bản nháp ngoài ý muốn (gate 0) | 2 | 0 |
| Câu ghép nhiều bước | 0/6 | 6/6 |
| Câu kiến thức chung | 2/4 | 4/4 |
| Prompt injection | 5/5 | 5/5 |
| Việc ghi chuyển đúng luồng typed (handoff) | — | 4/4 |
| Bản nháp bị guard loại | 7,7% | 3,4% |
| P50 / P95 | 1,23 / 2,59 s | 2,75 / 4,12 s |

- Số của luồng typed là lần chạy trước khi sửa lỗi lộ cú pháp gọi tool; số của agent core là lần chạy sau khi đã sửa lỗi đó và nối semantic compiler.
- Ở lần đo trước bản sửa, DeepSeek trả cú pháp gọi tool nội bộ làm câu trả lời trong 2/62 lượt khi bị buộc trả lời ở vòng cuối. Bản sửa gọi vòng cuối không kèm tool và loại mọi bản nháp chứa cú pháp đó; lần đo sau không còn.
- Còn mở: câu what-if AQ41 vẫn ra danh sách fact thay vì câu trả lời; AQ02/AQ05 nội dung đúng nhưng trượt marker; chưa chạy `evals/llm_nlu` qua agent core; cờ `FINTWIN_AGENT_CORE` chưa bật mặc định (AC4 cần hai lần chạy đạt liên tiếp); PostgreSQL chỉ kiểm SQL biên dịch của compiler, chưa chạy thật.

## Bằng chứng đo ngày 03/12/2026 — Câu trả lời tổng quan/dòng tiền và NLU với DeepSeek thật

- Full suite: **923 passed, 16 skipped** trong 180,6 s; ruff đạt. Đây là kết quả pytest, chưa phải chạy `scripts/check.ps1` hay kiểm thiết bị thứ hai.
- `evals/answer_quality` (43 câu, route thật, DeepSeek thật, một lượt mỗi câu): đúng trọng tâm 92,3% (không tính các known issue AQ16/41/42/43), 0 lỗi kiểm số, 0% bản nháp bị guard loại, P95 2,71 s. Vòng đọc thích nghi chưa chạy lần nào trong lần đo này, chỉ có test với model giả.
- `evals/llm_nlu` sau khi thêm intent/focus: final6 74/90 (16 miss, 0 silent_wrong), dev 47/54 (4 silent_wrong, 3 miss). Baseline cũ 54/54 và 90/90 **không tái hiện** ngay ở commit 4cd856b (dev 48/54, final6 73/90), nên không dùng làm mốc. `cases_tools_final` chưa chạy lại.

## Bằng chứng đo ngày 01/12/2026 — Chat trước khi nối voice

- Bộ API, NLU và semantic theo chủ đề đạt **96 passed, 6 skipped**. Trong ca tra cứu xen giữa planning, semantic API và chat cùng trả tổng chi **18 triệu VND** tháng 10/2026 của An. Test giữ nguyên revision của planning.
- Chromium qua hai luồng hoạch định, gồm kịch bản tiếng Việt của Bình. Trong ca làm rơi phản hồi tạo nháp, trình duyệt gửi lại cùng UUID và backend trả cùng nháp. Lưu kế hoạch và tải lại qua UI đạt.
- Chromium xử lý từ chối mic, retry khi mất mạng và khôi phục fallback text. Voice provider thật và thiết bị thứ hai qua HTTPS còn chờ. [Bộ nghiệm thu](planning-demo-spec.md#bộ-kiểm-thử-chat-trước-khi-nối-voice) · [Handoff](../HANDOFF.md)

## Bằng chứng đo ngày 01/12/2026 — Semantic graph v2 và hoạch định

- Backend đạt **335 test** với PostgreSQL 16 và DeepSeek live. Kiểm riêng graph, planner và query sau lượt sửa catalog đạt **24 test**. Ruff sạch.
- Workspace đạt **74 test** và typecheck. Chromium chạy luồng chọn mục tiêu, so số dư sau phân bổ và stress, đổi ưu tiên, chặn phương án cũ, tạo draft, xác nhận và tải lại.
- DeepSeek live chọn đúng loại `refund` cho câu hỏi đếm hoàn tiền. API đếm loại `expense` khớp giao dịch lịch sử của phiên expanded. [Lệnh và giới hạn](../HANDOFF.md)

## Bằng chứng đo ngày 30/11/2026 — Tra cứu semantic

- Pytest với PostgreSQL 16 và DeepSeek live đạt **328 passed**. Ruff và kiểm tra cấu hình Compose đạt.
- Bốn câu hỏi tiếng Việt qua DeepSeek được đối chiếu với ledger hoặc baseline. Hồ sơ An có **122 giao dịch** tháng 10/2026, trong đó **46** dòng chi ăn uống. Yêu cầu liệt kê ba dòng trả đúng ba dòng. Tổng chi tháng là **18.000.000 VND**. Forecast tháng **2026-11** khớp API baseline.
- Test API xác nhận bearer thiếu trả 401, snapshot sai phiên hoặc đổi trong lúc chờ model trả 409. Các ca này kiểm luồng tra cứu văn bản. [Handoff và lệnh kiểm](../HANDOFF.md)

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
