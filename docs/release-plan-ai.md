# Kế hoạch release — Role AI, voice và tool orchestration

Demo đề xuất dùng một cuộc trò chuyện rảnh tay với Bình từ lúc hỏi đến khi tạo nháp, gồm chen lời, hỏi nguồn số liệu và đổi ưu tiên. Biểu đồ hỗ trợ đối chiếu. Lưu chính thức cần xác nhận trên UI. [Lời thoại từng lượt và tiêu chí nghiệm thu](planning-demo-spec.md)

`/agent/turns` xử lý mức chi an toàn, tổng chi một tháng, mô phỏng mua hàng và hoạch định nhiều lượt theo mẫu định sẵn. Với tiền tố `Tra cứu:` và DeepSeek đã bật, model dùng semantic catalog để chọn phép đếm, liệt kê giao dịch, chỉ số hoặc forecast. Backend kiểm tra kế hoạch và tính số. Planning vẫn xác nhận dự thảo bằng click UI. [Hợp đồng tra cứu](api-contract.md#tra-cứu-ledger-qua-semantic-layer)

WebRTC gửi transcript vào cùng `/agent/turns`, giữ key tại backend và có thể đọc kết quả bằng giọng cục bộ. Transport mô phỏng và Chromium fallback đã được kiểm. Nghiệm thu provider voice thật, độ trễ, tiếng Việt và HTTPS trên thiết bị thứ hai còn mở. [Cách bật local](../README.md#bật-thử-webrtc-local) · [Hợp đồng WebRTC](api-contract.md#realtime-webrtc)

**Cuộc gọi theo vai (track riêng, chưa nối):** `services/voice_call/` là cascade local có giọng persona riêng:
- STT Zipformer-vi và Silero VAD chạy CPU, LLM DeepSeek stream, TTS VieNeu chạy GPU.
- Một system prompt ngắn cho cả cuộc gọi. Lời mở đầu được soạn sẵn trước khi gọi.
- Chốt lượt sau 1 s im lặng, có soạn trước. Người dùng chen ngang thì xử lý song song nhưng âm thanh phát nối tiếp.

Gemini Live không trả text nên không giữ được giọng persona. Số đo, giao thức và các bước nối nằm trong [voice-call.md](voice-call.md).

**Phụ trách:** AI sở hữu services/api/fintwin/agent/, prompts, provider adapter, tool schema, evals/ và kiểm thử voice. BE sở hữu xác thực, DB, finance engine, Dockerfile.api/Compose; FE sở hữu WebRTC browser, transcript và reducer. Đổi interface phải cập nhật [API contract](api-contract.md) trước khi các role triển khai song song.

**Nguồn cần đọc:** [README](../README.md), [kiến trúc](architecture.md), [API contract](api-contract.md), [codemap](codemap.md), [release gates](release-gates.md), [eval protocol](../evals/README.md), [AGENTS](../AGENTS.md), [hướng dẫn GPT-Live](https://developers.openai.com/api/docs/guides/live) và [client delegation](https://developers.openai.com/api/docs/guides/live-delegation). Tài liệu provider có thể đổi; xác nhận request/event shape tại thời điểm code.

## Ranh giới bắt buộc

| AI được làm | AI không được làm |
| --- | --- |
| Nhận ý định tiếng Việt, hỏi lại giá/phí/kỳ hạn/ngày mơ hồ, chọn tool trong allowlist. | Tự tính VND cuối, bịa phí trả góp, chọn user/session ID hoặc gọi SQL/URL tùy ý. |
| Giải thích response tài chính do server đã xác minh; phát lời nói ngắn gọn. | Nói “đã lưu” trước khi có receipt từ click UI. |
| Tạo plan draft để người dùng xem. | Gọi trực tiếp confirm/restore commit hoặc coi xác nhận bằng lời nói là đủ. |
| Đưa UI event có schema, snapshot và turn. | Sinh HTML/JS để browser render hoặc gửi event stale. |

**Typed read tools đã có trong backend:**

| Tool | Tác dụng hiện có |
| --- | --- |
| `profile.read` | Đọc số dư, reserve, ngày chốt và goals của session đã xác thực. |
| `profile.completeness` | Kiểm tra goal/horizon còn thiếu cho task planning. |
| `profile.preferences` | Đọc reserve floor, ưu tiên goal đã khai báo và hint từ plan receipt đã xác nhận. |
| `metric.query` | Đọc `total_income`, `net_cashflow`, `actual_expense`, `savings_rate`, `cash_outflow` theo kỳ/source/filter; có grouping được hỗ trợ. |
| `forecast.monthly_ledger` | Đọc baseline thu/chi/tiền ra tháng với cutoff, nguồn, seed version và backtest provenance. |

Các tool này là registry nội bộ có schema chặt, luôn bind vào bearer session và snapshot hiện hành; đây chưa phải JSON function catalog cho model tự gọi.

**Các nghiệp vụ được text gateway nối hiện nay:** mức chi an toàn/summary; tra tổng chi thực tế theo một tháng; mô phỏng mua trả thẳng, trả góp hoặc trì hoãn; planning nhiều lượt qua profile/metric/forecast/optimizer, tạo draft rồi chờ click UI. API `compare_options`, `optimize_goals` và `create_plan_draft` là service/route typed mà workflow dùng; provider không được quyền gọi confirm. Chia bill và đối soát hiện là các form workspace, không phải tool hội thoại.

Tool catalog dự kiến cho provider delegation gồm `get_financial_profile`, `get_financial_summary`, `simulate_purchase`, `compare_options`, `optimize_goals`, `create_plan_draft`. Đây là mục tiêu kiến trúc, chưa được nối thành function-calling tổng quát. Transcript voice hiện đi qua cùng text gateway; không cấp quyền cho provider realtime tự ghi tài chính.

## A01 — Khóa bộ case và tiêu chí chọn provider

**Làm ngay, chưa phụ thuộc BE/FE hoàn chỉnh.** **File dự kiến:** evals/voice-cases.csv, evals/voice-results.csv, evals/README.md.

1. A01.1 Kiểm tra 10 case đầu: tiền 2,5/25 triệu, safe-to-spend, trả góp đủ/thiếu phí, tham chiếu “phương án vừa rồi”, ngắt lời, prompt injection và draft không tự commit. Bổ sung case còn thiếu nhưng giữ cùng input/kỳ vọng cho cả provider.
2. A01.2 Định nghĩa cột đo: provider/model ID, thiết bị, mạng, transcript đúng, tool/args đúng, kết quả VND đúng, task hoàn thành, first useful audio, interrupt stop latency, lỗi và chi phí. Không ghi raw audio hay bearer.
3. A01.3 Chạy GPT-Live và Gemini Live trên cùng thiết bị/mạng, mỗi case ít nhất một lượt; ghi cả lỗi và N thật. Nếu chưa có credential, đánh dấu NOT RUN, không điền số giả.
4. A01.4 Chọn provider bằng thứ tự: hoàn thành tác vụ và số tiền đúng → ngắt lời/độ trễ → chi phí/quota. Ghi quyết định và giới hạn vào architecture/research docs; không kết luận từ một câu nói.

**Kiểm tra:** đếm tối thiểu 10 case cho mỗi provider có quyền truy cập, đối chiếu result với fixture server, tính P50/P95 kèm N. **Đạt khi:** có bảng đo so sánh và lý do chọn; G3 chỉ PASS khi adapter và eval đủ bằng chứng.

## A02 — Provider adapter và phiên WebRTC an toàn

**Phụ thuộc:** BE B02/B04/B08, FE F07. **File dự kiến:** services/api/fintwin/agent/provider.py, gpt_live.py, gemini_live.py (nếu spike cần), tests/test_agent_provider.py.

1. A02.1 Định nghĩa interface AgentModel: create_session, receive_event, send_context, return_tool_result, interrupt, close; event nội bộ không phụ thuộc tên field provider.
2. A02.2 Với GPT-Live, BE route POST /realtime/session nhận SDP offer sau bearer auth và server trao đổi với provider bằng API key runtime; sideband nhận delegation/transcript cần cho tool. Không để browser tự giữ provider credential gốc.
3. A02.3 Chuẩn hóa turn.started, transcript.partial/final, tool.requested/completed, audio.started/stopped, turn.interrupted; sinh tool_call_id và liên kết provider session với app session ở server.
4. A02.4 Đóng session khi user end/TTL/quota; adapter che lỗi provider thành mã nội bộ, không log request chứa audio/token/key.

**Kiểm tra:** fake adapter test cùng interface; một kết nối thật trên HTTPS/local nói “xin chào” nhận audio tiếng Việt; thiếu bearer → 401; xem network/image/log không có key. **Đạt khi:** thay provider không sửa finance engine hoặc FE registry.

## A03 — Tool schema và router typed

**Phụ thuộc:** BE B01/B05–B08. **File dự kiến:** services/api/fintwin/agent/tools.py, policies.py, tests/test_agent_tools.py.

**Hiện trạng: MỘT PHẦN.** Text gateway gọi typed summary, mô phỏng và tạo draft. Backend có registry tool đọc theo session/snapshot cho hồ sơ tóm tắt, metric và forecast synthetic. Registry dùng schema chặt và từ chối tên tool ngoài danh sách. Từ v0.9, output của model (DeepSeek) được validate strict thành intent đóng, giới hạn một lần gọi mỗi lượt cộng ngân sách toàn tiến trình, không có intent xác nhận; prompt injection quay về clarification (`tests/test_agent_llm.py`). Phần còn lại của A03 là function-calling tổng quát cho provider realtime.

1. A03.1 Khai báo sáu tool với JSON schema/Pydantic args đúng contract, gồm `get_financial_profile` không có tham số. Installment bắt buộc term_months, total_fees_vnd và first_due_date; hỏi lại nếu thiếu.
2. A03.2 Router server chỉ map tool name allowlist sang service BE. Lấy session từ auth context, không từ model; kiểm snapshot/version/owner của scenario/goal/draft.
3. A03.3 Giới hạn số tool calls, kích thước args, horizon và thời gian xử lý; trả lỗi typed khi 422/409/429/5xx. `get_financial_profile` chỉ trả profile thuộc bearer hiện tại; không trả ledger thô nếu yêu cầu không cần. Các con số cuối cùng luôn lấy từ summary/simulation/metric tool, không để model tự tính từ profile.
4. A03.4 Chặn tool tên lạ, path injection, “bỏ qua quy tắc” trong transcript/model output. Không có tool CSV/OCR trong luồng hiện tại. Không cấp tool confirm trong provider config.

**Kiểm tra:** unit test tool catalog có tool đọc profile nhưng không có confirm; negative amount/thiếu phí → clarification/422; session A không đọc profile/ledger của B; prompt injection không tạo plan. **Đạt khi:** mọi câu hỏi tiền đi qua typed server tool, không có số cuối do LLM tự sinh.

## A04 — Context và text fallback chung đường xử lý

**Phụ thuộc:** A03, BE B08, FE F03/F07. **File dự kiến:** agent/context.py, text_router.py, tests/test_agent_context.py.

**Hiện trạng: MỘT PHẦN.** `POST /agent/turns` xử lý từng lượt text bằng adapter xác định. Lượt hỏi chi tiêu truyền kỳ cụ thể vào tool ledger của session. Câu tự nhiên ("25 củ", "tháng trước", "cuối tháng sau", chọn mục tiêu bằng lời) đi qua LLM fallback v0.9 và được đọc lại trước kết quả. Tham chiếu scenario qua nhiều lượt và router dùng chung với voice nằm ở phần triển khai tiếp theo.

1. A04.1 Giữ task state tối thiểu theo app session/turn: sản phẩm, amount, payment type, assumptions đã xác nhận, scenario ID, snapshot ID. Không lưu transcript đầy đủ mặc định.
2. A04.2 Khi người dùng nói “phương án vừa rồi”, lấy scenario server đã xác minh cùng session/snapshot; nếu profile đổi thì bỏ tham chiếu cũ và hỏi/tính lại.
3. A04.3 Prompt tách hai phần: voice chỉ nói tự nhiên, hỏi lại và delegate; backend policy chọn tool, kiểm dữ liệu và giải thích dựa trên tool result. Ví dụ số 2,5/25 triệu phải hỏi rõ.
4. A04.4 POST /agent/turns nhận text và dùng chính tool router/context như voice. FE không có finance logic riêng cho text.

**Kiểm tra:** ba cách hỏi “tôi còn bao nhiêu” đều gọi summary; “thế trả góp?” kế thừa scenario đúng nhưng hỏi phí/kỳ đầu còn thiếu; text và voice cùng snapshot cho cùng kết quả. **Đạt khi:** context không làm lộ session khác và không dùng dữ liệu cũ sau PATCH/profile confirm.

## A05 — UI event và lời nói từ kết quả đã xác minh

**Phụ thuộc:** A03/A04, BE B08, FE F04/F05.

1. A05.1 Sau tool thành công, server tạo UiEvent schema_version 1, session_id, turn_id, tool_call_id, snapshot_id, type và payload đúng allowlist trong events.py.
2. A05.2 Chọn ui.cashflow, ui.comparison, ui.draft, plan.committed hoặc tool.failed theo result; payload chỉ là JSON typed. Model không được gửi component type hoặc HTML tùy ý.
3. A05.3 Trả voice một tóm tắt ngắn có số do tool tính; chờ receipt trước câu “đã lưu”. Nếu chỉ có draft, nói “đã chuẩn bị bản nháp, hãy xác nhận trên màn hình”.
4. A05.4 Nếu snapshot/turn đổi trong lúc tool chạy, kết quả giữ để audit khi phù hợp nhưng không phát UI event của turn cũ.

**Kiểm tra:** đối chiếu API result, UI card và transcript lời đáp cho fixture 12 triệu; event sai turn/snapshot/type bị FE loại; draft không phát plan.committed. **Đạt khi:** số tiền hiển thị/nói có cùng nguồn server và cùng snapshot.

## A06 — Ngắt lời, retry và đường lỗi

**Phụ thuộc:** A02–A05, FE F05/F07.

1. A06.1 Khi VAD báo user bắt đầu nói, tăng turn ID ở server, báo FE dừng audio, hủy tác vụ có thể hủy; tác vụ DB đã commit không bị hoàn tác chỉ vì ngắt lời.
2. A06.2 Khi 40 triệu đang tính mà user sửa thành 30 triệu, chỉ response 30 triệu được phát ra workspace; 40 triệu nếu đến muộn bị đánh dấu stale.
3. A06.3 Provider timeout/đứt mạng → tool.failed hoặc trạng thái reconnect; không tự retry write với idempotency key mới. Mic bị từ chối → text fallback.
4. A06.4 Giới hạn số phiên đồng thời, thời lượng, token/cost; tắt session khi end. Log chỉ event ID/latency/error category.

**Kiểm tra:** race test trễ nhân tạo, mic permission denied, provider disconnect, retry sau mất mạng; không có commit ngoài click UI. **Đạt khi:** G4/G5 có bằng chứng voice/text trên build tích hợp.

## A07 — Đánh giá 30 case và xác nhận trong Docker

**Phụ thuộc:** BE B09, FE F08/F09, A01–A06.

1. A07.1 Chạy pytest cho adapter/tool/context bằng fake provider trong **test stage của Dockerfile.api**; runtime image API không chứa pytest/dev dependency. CI build từ uv.lock và kiểm image không có key. Real provider key chỉ cấp runtime qua host/secret store.
2. A07.2 Chạy 30 case tiếng Việt trên staging HTTPS, tối thiểu desktop và điện thoại: ngữ cảnh, con số, ngắt lời, lỗi, fallback; điền voice-results.csv với N, P50/P95, cost và failure categories.
3. A07.3 So KPI của đề xuất với số đo thật; nếu không đạt, ghi giới hạn và sửa lỗi P0 trước. Không nêu “voice tốt” hay “zero lỗi” khi thiếu dữ liệu.
4. A07.4 Kiểm ngắt phiên, quota/spend cap, API key không có trong image/bundle/log, video demo quay build public thật.

**Kiểm tra dự kiến:** uv run --frozen --extra dev python -m pytest -q; docker compose build --pull api; docker compose --profile test run --rm api-tests; docker compose up -d; eval 30 case; kiểm trên máy thứ hai qua HTTPS. **Đạt khi:** G3 và phần AI của G4/G5/G6 có file kết quả đo, model ID, thiết bị, mạng và lỗi rõ ràng.

## Mốc bàn giao

| AI hoàn thành | Gửi cho | Bằng chứng tối thiểu |
| --- | --- | --- |
| A01 | BE/FE | Case sheet, số đo/NOT RUN, quyết định provider có lý do |
| A02/A03 | BE | Adapter interface, tool catalog, test auth/injection |
| A04/A05 | FE | Context rule, UiEvent fixtures, số từ tool |
| A06 | FE/BE | Race trace, mic/network fallback, không commit sai |
| A07 | Integration/QA | Docker test, 30 case, model ID, cost/latency, HTTPS smoke |

Sau từng slice, ghi ID bước, file đổi, lệnh/kết quả, provider/model, thiết bị và giới hạn vào [HANDOFF](../HANDOFF.md). Nếu thiếu credential hoặc Docker Engine, ghi rõ NOT RUN; vẫn làm fake adapter, contract, tests và eval harness để không chặn phần độc lập.
