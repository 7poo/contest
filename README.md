# FinTwin Live

**Cài đặt từ đầu:** xem [Dependency và hướng dẫn local/voice/Docker](docs/installation.md) — phiên bản công cụ, cấu hình key/DB, CPU/GPU, cổng, build, kiểm tra và xử lý lỗi. Docker text/ảnh gồm web + API + PostgreSQL; voice hiện dùng worker riêng trên host.

FinTwin Live là trợ lý hoạch định tài chính trên dữ liệu giả lập. Workspace React cho phép hỏi chi tiêu, mô phỏng mua hàng và so phương án cho mục tiêu có sẵn. FastAPI tính số tiền bằng VND nguyên, kiểm sàn dự phòng và chỉ lưu kế hoạch sau khi người dùng bấm xác nhận.

| Phần | Trạng thái |
| --- | --- |
| Workspace và API | Text gateway có LLM fallback DeepSeek cho câu tự nhiên, thu chi theo tháng, mô phỏng, hoạch định nhiều lượt, bản nháp, xác nhận và lịch sử kế hoạch đã chạy local. |
| Agent core gọi tool | Đang chuyển từ định tuyến theo intent sang agent tự chọn tool trên semantic layer, sau cờ `FINTWIN_AGENT_CORE`. Chưa bật mặc định; điều kiện bật nằm trong [kiến trúc agent core](docs/architecture-agent-core.md#9-lộ-trình-và-gate). |
| Chia hóa đơn và đối soát | Workspace chia khoản chi hiện có trong phiên expanded. Đối soát nhận dòng thu/chi giả lập theo ngày lịch sử. Cả hai có preview, nút xác nhận và biên nhận. |
| Giọng nói | Fallback văn bản đã qua Chromium. Tích hợp WebRTC có cờ bật riêng để thử chép lời bằng OpenAI. Nghiệm thu với provider thật và thiết bị thứ hai còn mở. |

Nguồn demo gồm bốn hồ sơ tổng hợp với 12 tháng ledger mỗi hồ sơ. Baseline trung vị ba tháng được dùng làm đầu vào stress test. [Dữ liệu giả lập](docs/mock-data.md) · [Bằng chứng kiểm thử](docs/release-gates.md)

## Chạy local với SQLite

Cần Python 3.12+, `uv` và Node.js 24 nếu chạy web. Tại thư mục gốc, mở một terminal cho API:

```powershell
uv sync --python 3.12 --frozen --extra dev
uv run --frozen uvicorn fintwin.app:app --host 127.0.0.1 --port 8000
```

Mở terminal thứ hai cho web:

```powershell
cd services/web
npm ci
npm run dev
```

Mở `http://127.0.0.1:5173/`, chọn nhân vật giả lập rồi bấm **Tạo phiên demo**. Bốn lựa chọn ánh xạ tới bốn bộ dữ liệu độc lập; mỗi phiên chỉ đọc profile đã chọn. Vite proxy `/api` tới FastAPI. Swagger ở `http://127.0.0.1:8000/docs`. Khi thử bằng API, gọi `POST /demo/session` rồi dùng token trả về làm bearer. SQLite mặc định lưu trong `fintwin.db`; có thể đặt `FINTWIN_DB_PATH` trỏ tới file mới để chạy phiên thử riêng.

### Thử với hồ sơ mặc định

1. Hỏi “Tổng chi tiêu thực tế tháng 10/2026 là bao nhiêu?” Kết quả của hồ sơ `standard` là **18.000.000 VND**.
2. Gửi “Tạo bản nháp kế hoạch mua máy tính 10 triệu trả thẳng vào ngày 2026-11-28, tính đến ngày 2026-12-28.” Xem kết quả và bấm **Xác nhận lưu kế hoạch**, rồi tải lại để kiểm tra lịch sử.
3. Thử “Lập kế hoạch tài chính của tôi”, rồi gửi “Ưu tiên mục tiêu demo emergency top-up, đến ngày 2027-11-28” để xem bảng so sánh. Phương án chỉ tạo được bản nháp khi qua kiểm tra sàn dự phòng. Kịch bản QA đổi ưu tiên và lưu kế hoạch từ hai mục tiêu dùng hồ sơ `steady_salary`. [Lời thoại và sơ đồ planning](docs/architecture.md#3-hoạch-định-qua-hội-thoại)

Bảng hoạch định cho thấy mỗi mục tiêu dự kiến có bao nhiêu tiền vào hạn, số dư thấp nhất sau phân bổ, kết quả dự phòng theo lịch và stress, cùng số tiền từng mục tiêu tăng hoặc giảm khi đổi ưu tiên.

Để thử chia bill, chọn nhân vật rồi bấm **Bắt đầu demo chia hóa đơn**. Màn chia bill dùng nhóm giả lập gồm An, Bình, Chi và Dũng; chọn 2–4 người, người trả, nhập số tiền từng món và chọn ai dùng món nào. Sau xác nhận, workspace hiển thị phần từng người và khoản phải thu. Có thể mở mục **Đối soát giao dịch trong dữ liệu demo** để thêm dòng thu/chi giả lập và dùng **Xu hướng thu chi theo tháng** để xem số đã cập nhật. [Kiến trúc chia bill và đối soát](docs/architecture.md#4-chia-hóa-đơn-và-đối-soát)

### Tra cứu giao dịch giả lập

Từ Swagger, lấy `snapshot_id` qua `GET /profile`. Gọi `POST /tools/semantic-query` với cùng bearer và body `{"snapshot_id":"<snapshot>","query":{"operation":"count","start_date":"2026-10-01","end_date":"2026-10-31"}}`. Phiên mới của An (`standard`) có **122 giao dịch** trong kỳ này. `GET /tools/semantic-catalog` mô tả các phép đọc và bộ lọc.

Để hỏi bằng tiếng Việt, cấp `FINTWIN_DEEPSEEK_API_KEY` qua môi trường chạy API. Trong workspace, thử “Tra cứu: Tháng 10/2026 có bao nhiêu giao dịch?” hoặc “Tra cứu: Liệt kê 3 giao dịch chi ăn uống tháng 10/2026”. Dùng câu hỏi giả lập vì nội dung sau `Tra cứu:` được gửi đến DeepSeek. [Hợp đồng truy vấn](docs/api-contract.md#tra-cứu-ledger-qua-semantic-layer)

Trong màn hình chia hóa đơn, chọn ảnh JPG, PNG, HEIC/HEIF, AVIF, GIF, WebP, BMP hoặc TIFF tối đa 5 MB rồi bấm **Đọc ảnh hóa đơn**. Backend chuyển HEIC/HEIF, AVIF, BMP và TIFF sang JPEG trong bộ nhớ trước khi gửi tới DeepSeek bằng `FINTWIN_DEEPSEEK_API_KEY` và model `deepseek-flash`; có thể phát sinh phí. Kiểm tra và sửa từng dòng, sau đó chọn khoản chi trước khi xem phân bổ. Tổng phải khớp khoản chi đã chọn; điều chỉnh thủ công nếu có phí hoặc giảm giá. Chức năng này không cần bật `FINTWIN_LLM_ENABLED`.

Để chỉ đếm các khoản tiêu dùng, thêm `"transaction_type":"expense"` vào query. Có thể thay bằng `refund` hoặc `internal_transfer` để kiểm loại giao dịch khác.

## Chạy Docker Compose với PostgreSQL

Đặt `FINTWIN_DB_PASSWORD` trong môi trường hoặc file `.env` đã được Git bỏ qua. Compose khởi động PostgreSQL 16, chạy Alembic migration rồi mở API và web. Tên cũ `FINTWIN_DEV_DB_PASSWORD` vẫn được hỗ trợ.

```powershell
$env:FINTWIN_DB_PASSWORD = "<URL-safe password; 64 hex characters recommended>"
docker compose up --build -d
docker compose ps
```

Mở web tại `http://127.0.0.1:8080/`. DB local ở `127.0.0.1:5433`, database/user là `fintwin`. Dữ liệu seed khi tạo phiên và nằm trong named volume PostgreSQL của Compose. Nếu cần đối soát DWH sau khi tạo phiên, chạy `docker compose exec db psql -U fintwin -d fintwin -c "SELECT dwh.refresh();"`.

`docker compose down` dừng stack và giữ volume. `compose.pgtest.yaml` cũng dùng cổng 5433, nên dừng stack demo trước khi chạy stack test.

Để đưa web và toàn bộ API lên domain HTTPS trên một máy Linux, dùng profile Caddy và hướng dẫn [triển khai Docker Compose](docs/deployment.md). Caddy tự lấy và gia hạn chứng chỉ; PostgreSQL và API chỉ được bind vào loopback của máy chủ.

## Bật thử WebRTC local

Trong terminal API, đặt `FINTWIN_REALTIME_ENABLED=1` và cấp `FINTWIN_OPENAI_API_KEY` hoặc `OPENAI_API_KEY` qua biến môi trường runtime. Trong terminal Vite, đặt `VITE_FINTWIN_REALTIME_ENABLED=1`, rồi khởi động lại hai tiến trình. Cờ Vite là cấu hình công khai. Key chỉ nằm ở backend.

Trên localhost hoặc HTTPS, nút mic bắt đầu lượt thu âm và lần bấm tiếp theo chốt transcript. Transcript đi qua cùng API hội thoại như text. Kết quả được đọc bằng giọng Việt cài cục bộ nếu trình duyệt có hỗ trợ. [Luồng WebRTC và kiểm quyền](docs/api-contract.md#realtime-webrtc)

### Chạy demo Zipformer và VieNeu trên Windows

Cài [worker và model](services/voice_call/README.md#worker-audio-riêng-cho-api-fintwin) vào môi trường riêng của `services/voice_call`. Sau đó, chạy lệnh từ thư mục gốc trong PowerShell 7:

```powershell
.\scripts\start-voice-local.ps1
```

Mở http://127.0.0.1:5174/. Nút mic bắt đầu hoặc chốt một lượt nói; nút điện thoại mở bảng trò chuyện liên tục khi local/duplex bật. Cần tải model STT/VAD trước; script làm nóng bằng một câu giả lập trước khi báo sẵn sàng, VieNeu có thể tải TTS ở lần dùng đầu. Dùng `-TtsEngine turbo-fp32` nếu không có CUDA hoặc `-SkipWarmup` để bỏ qua bước làm nóng. API và worker chạy trên loopback, với DB demo riêng trong thư mục tạm. [Hướng dẫn cài](docs/installation.md#4-cài-voice-worker-trên-windows) · [Kế hoạch nghiệm thu](docs/voice-implementation-plan.md)

Khi triển khai qua HTTPS, API kết nối worker trên mạng nội bộ. Dockerfile.web tự đóng gói Silero đã kiểm size/hash khi `VITE_FINTWIN_LOCAL_VOICE_ENABLED=1`; đổi cờ phải rebuild. Dev server dùng model trong `services/voice_call/models`. Khi thiếu/lỗi model, cuộc gọi liên tục chuyển sang bấm Gửi ngay, không tự gửi dựa vào tiếng động lớn. Độ chính xác và vọng âm cần kiểm trên thiết bị thật.

## Bật LLM DeepSeek cho câu tự nhiên

Đặt `FINTWIN_LLM_ENABLED=1` và `FINTWIN_DEEPSEEK_API_KEY` trong file `.env` đã được Git bỏ qua (mẫu ở `.env.example`), rồi chạy API bằng:

```powershell
uv run --frozen --env-file .env uvicorn fintwin.app:app --host 127.0.0.1 --port 8000
```

Khi bật LLM, DeepSeek phân loại lượt mới trước khi mở workflow hoạch định; parser vẫn là phương án dự phòng nếu model không khả dụng hoặc không hiểu. Lời chào, tra cứu, một số lượt tiếp nối và workflow đang mở có cách xử lý riêng. Server kiểm tra dữ kiện rồi dùng tool tài chính để tính. Docker Compose truyền các biến `FINTWIN_LLM_*` từ `.env` vào container API lúc chạy. [Hợp đồng v0.9](docs/api-contract.md#v09--llm-fallback-cho-câu-tự-nhiên-deepseek-đã-triển-khai)

### Trò chuyện giọng nói liên tục trên bản local

Nút **mic** thu một câu và bấm lần nữa để gửi; nút **điện thoại / Gọi trực tiếp** mở chế độ nghe liên tục khi local voice và duplex được bật. Bấm gọi sẽ hiện bảng “Đang mở mic” và xin quyền trình duyệt nếu cần. Chỉ khi capture sẵn sàng mới hiện “Đang nghe bạn”. Nói rồi ngừng một nhịp để gửi tự động, hoặc bấm **Gửi ngay**. Sau bước chép lời và xử lý câu hỏi, bảng hiện “FinTwin đang trả lời” khi audio thực sự phát; phát xong trở về nghe. Nội dung đi vào cùng cuộc trò chuyện hiện hành, gồm cả ngữ cảnh ảnh. Có thể nói để ngắt hoặc bấm **Dừng đọc**. **Tắt mic** ngừng thu tiếng nhưng vẫn nghe trả lời; **Kết thúc** đóng mic, dừng audio và trả lại ô nhập. Phiên tự kết thúc sau 5 phút. UI luôn cho hủy trong lúc mở mic và báo rõ khi mic bị chặn/ngắt. Đây là vòng STT → agent → TTS từng câu. Chất lượng nghe/ngắt cần nghiệm thu trên mic thật và HTTPS.

Khi tiếng nền lớn, bản local chỉ tự gửi/ngắt lời khi bộ nhận diện giọng nói sẵn sàng. Tắt/bật mic giữ bộ nhận diện đã tải. Nếu nhận diện không tải được hoặc quá tải, bảng gọi hướng dẫn **nói xong bấm Gửi ngay** thay vì tự gửi theo độ lớn tiếng động. Trình duyệt vẫn được yêu cầu giảm ồn/khử vọng, local capture có lọc ù trầm; chưa có khả năng tách riêng chủ giọng giữa nhiều người nói. Dùng tai nghe giúp giảm việc loa trả lời lọt lại vào mic; hiệu quả thực tế cần kiểm trên thiết bị đang dùng.

### Gửi ảnh ngay trong chat

Nhấn **+ (Thêm ảnh)** cạnh ô nhập, chọn ảnh tối đa 5 MB, nhập câu hỏi rồi nhấn **Gửi**. Có thể gửi ảnh không kèm chữ để trợ lý đọc nội dung. Ảnh được xem trước và có thể bỏ trước khi gửi; khi lỗi, ảnh vẫn được giữ để thử lại. Server dùng Vision đọc chữ/mô tả, sau đó trợ lý trả lời và dùng công cụ tính khi cần. Ví dụ gửi ảnh hóa đơn rồi hỏi “Tổng trên ảnh là bao nhiêu?”, tiếp tục “Hai món là gì?”. Nội dung đọc được giữ trong đúng cuộc trò chuyện qua reload; ảnh mới thay ngữ cảnh ảnh cũ sau khi gửi thành công. Ứng dụng không lưu file ảnh, chỉ lưu nội dung trích xuất chưa xác nhận; xóa cuộc trò chuyện sẽ xóa nội dung này. Số đọc từ ảnh chưa trở thành giao dịch hay thay đổi hồ sơ. Tính năng cần key DeepSeek ở backend; cờ core toàn hệ thống vẫn giữ nguyên.

### Agent core gọi tool (thử nghiệm)

Đặt thêm `FINTWIN_AGENT_CORE=1` để model tự hiểu câu và chọn tool thay cho regex và intent cố định. Model có thể trả lời luôn câu kiến thức chung, hoặc gọi tối đa 3 vòng tool như `semantic_query`, `get_financial_profile`, `forecast_cashflow`, `simulate_purchase` hay `simulate_scenario`. Mọi số tiền do tool tính; câu trả lời chỉ tham chiếu số bằng fact và qua output guard. Việc ghi như tạo bản nháp, lập kế hoạch, sửa hồ sơ hay chia bill vẫn chuyển cho luồng typed và chỉ lưu khi bấm xác nhận trên màn hình. Khi bật cờ, giá trị số liệu giả lập được gửi tới DeepSeek để model lập luận; đặt `FINTWIN_AGENT_SHOW_VALUES=0` để chỉ gửi nhãn. [Kiến trúc agent core](docs/architecture-agent-core.md) · [Hợp đồng v0.16](docs/api-contract.md#đề-xuất-v016--agent-core-gọi-tool-đang-triển-khai-03122026)

## Kiểm tra

Tại thư mục gốc:

```powershell
uv run --frozen --extra dev python -m pytest -q
uv run --frozen --extra dev ruff check .
```

Trong `services/web`, dùng `npm test` cho unit tests và `npm run typecheck` cho TypeScript. Khi API và web dev đang chạy, `npm run test:e2e` chạy hội thoại, planning, mic fallback, chia bill, đối soát và thu chi theo tháng. Cài Chrome hoặc Edge cho E2E. Dùng `CHROME_PATH` nếu trình duyệt ở đường dẫn khác mặc định và `WEB_URL` nếu web server ở cổng khác. [Điều kiện nghiệm thu và các gate còn mở](docs/release-gates.md)

Để chạy bộ backend test trong container, dùng `docker compose --profile test run --rm --build api-tests`.

[Bộ nghiệm thu chat trước khi nối voice](docs/planning-demo-spec.md#bộ-kiểm-thử-chat-trước-khi-nối-voice) có dữ liệu kiểm thử, kết quả mong đợi và lệnh chạy từ API đến Chromium.

## Tài liệu

- Kiến trúc đang chạy, sơ đồ planning và ranh giới ghi dữ liệu. [Kiến trúc MVP](docs/architecture.md)
- Định hướng agent: LLM hiểu câu và chọn tool, engine xác định tính toán, policy engine giữ an toàn. [Kiến trúc agent core](docs/architecture-agent-core.md)
- Thiết kế từng tầng và các khả năng mở rộng được đề xuất. [Kiến trúc L1–L7](docs/architecture-intelligence-layers.md)
- Route, payload, lỗi và cách truy vết tới module. [API contract](docs/api-contract.md) · [Codemap](docs/codemap.md)
- Việc còn mở và cách nghiệm thu theo kịch bản. [Checklist MVP](docs/release-plan-intelligence.md) · [Backend](docs/release-plan-be.md) · [Frontend](docs/release-plan-fe.md) · [Voice](docs/release-plan-ai.md)
- Cuộc gọi hội thoại 2 chiều theo vai: service độc lập `services/voice_call/`, chưa nối vào API/web. [Voice call](docs/voice-call.md)
- Các bước nối STT, VieNeu và cuộc gọi hai chiều, kèm ngưỡng và bảng theo dõi. [Kế hoạch triển khai giọng nói](docs/voice-implementation-plan.md)

Mã backend ở `services/api/fintwin/`, frontend ở `services/web/`, kiểm thử backend ở `tests/` và bộ đo voice ở `evals/`. Quy ước làm việc và hook của dự án nằm trong [AGENTS.md](AGENTS.md).
