# Các cổng release và phân quyền sở hữu

Trạng thái ngày 27 tháng 11 năm 2026: mới chỉ có harness backend. `PASS` yêu cầu bằng chứng đã nêu, không phải một slide demo. Các owner là vai trò cho một nhóm 3–4 người và có thể gắn với tên người cụ thể.

| Gate | Owner | Bằng chứng yêu cầu | Trạng thái hiện tại |
| --- | --- | --- | --- |
| G0 Backend cục bộ | Backend/QA | Tool tài chính xác định, cài đặt sạch, test, lint | PASS cục bộ; Docker demo slice 28/11: image API/web build, 11 test pass trong container, web proxy gọi safe-to-spend = 12.000.000 VND |
| G1 Lõi tài chính | Finance | Cashflow hàng ngày, safe spend, fixture trả thẳng/trả góp/trì hoãn, các ngày biên | PARTIAL: fixture lõi đã pass; phần lặp định kỳ (recurrence) và phân bổ mục tiêu (goal allocation) còn chờ |
| G2 Dữ liệu và ghi | Backend | Cách ly session, draft plan, một lần commit, version cũ (stale), rate limit, restore và audit | PARTIAL: cách ly/commit đã pass; rate limit/restore/audit còn chờ |
| G3 Spike giọng nói | Voice | Provider adapter triển khai `AgentModel`; chạy cùng 10 case tiếng Việt trên GPT-Live và Gemini, có bảng latency/lỗi/chi phí | NOT STARTED; cần credential |
| G4 Workspace live | Frontend | Audio trình duyệt, phụ đề, ngắt lời, event reducer, mobile | NOT STARTED |
| G5 Fallback văn bản | Frontend/backend | Cùng luồng tool khi micro bị từ chối/offline cần kết nối lại | NOT STARTED |
| G6 Release công khai | Integration/QA | HTTPS, E2E trên thiết bị thứ hai, quota, rà soát secrets, `/health`, video | NOT STARTED |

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
