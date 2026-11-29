# Kiến trúc và ranh giới tin cậy

## 1. Tổng quan

FinTwin Live là một backend tài chính xác định (deterministic), tách rời khỏi lớp giọng nói. Mọi phép tính tiền và quyền ghi dữ liệu thuộc về server; mô hình giọng nói (voice model) chỉ là một giao diện có thể thay thế. Tài liệu này mô tả: ranh giới tin cậy giữa các thành phần, trạng thái nào được ai đọc/ghi, và những gì đã tồn tại trong code so với những gì còn là mục tiêu thiết kế.

Trạng thái thực tế hôm nay: FastAPI, finance engine, goal optimizer, SQLAlchemy schema/repository, và React web workspace đã có. SQLite phục vụ local demo; schema Alembic/PostgreSQL có nhưng Compose chính hiện vẫn dùng SQLite. Chưa có voice provider/agent, text fallback hay client event reducer nối với voice — xem `docs/release-gates.md` và các release plan.

## 2. Sơ đồ ranh giới tin cậy (kiến trúc mục tiêu)

```mermaid
flowchart LR
  B[Trình duyệt: giọng nói + workspace] -->|HTTPS, bearer session| A[FastAPI]
  B <-->|kênh truyền của provider| V[Voice provider]
  V -->|yêu cầu delegation/tool| A
  A --> E[Finance engine xác định]
  A --> D[(DB session và plan)]
  A -->|UI event có version| B
  B -->|xác nhận rõ ràng + idempotency key| A
```

Đây là sơ đồ kiến trúc **mục tiêu**, chưa phải hiện trạng. Mũi tên `V -> A` thể hiện quyết định "client delegation": voice provider gửi yêu cầu gọi tool thẳng vào backend, không phải để frontend tự điều phối (xem mục 6).

## 3. Các thành phần

| Thành phần | Trách nhiệm | Trạng thái |
| --- | --- | --- |
| FastAPI (`services/api/fintwin/app.py`) | Xác thực session, API tài chính, profile/plan draft và confirm | Đã có |
| Finance engine (`services/api/fintwin/finance.py`) | Cashflow, safe-to-spend, mô phỏng mua hàng, số nguyên VND | Đã có |
| Goal optimizer (`services/api/fintwin/optimizer.py`) | Phân bổ mục tiêu bằng LP, tái kiểm tra ràng buộc với VND nguyên | Đã có |
| Persistence (`db_schema.py`, `repository.py`, migrations) | SQLite local hoặc PostgreSQL theo cấu hình; migration Alembic | Đã có; Compose chính chưa nối PostgreSQL |
| React web workspace (`services/web/`) | Session, sửa hồ sơ, workspace tài chính, scenario và plan history | Đã có; các luồng voice chưa nối |
| Event guard (`services/api/fintwin/events.py`) | Kiểm tra envelope UI event theo session/turn/snapshot | Đã có; chưa nối vào adapter voice hoặc client reducer |
| Intelligence modules | Semantic metrics, CSV parser, forecast prototype, personalization hint | Module đã có; working tree đang thêm route cho metric/forecast và nối hint optimizer, chưa có evidence kiểm thử cho phần route này; CSV vẫn chưa có route |
| Voice provider adapter | Chuẩn hoá GPT-Live/Gemini Live events | Chưa xây dựng |

SQLite được dùng để harness chạy được mà không cần thông tin đăng nhập cloud. Schema PostgreSQL và migration đã có, nhưng Compose chính chưa chạy migration job/PostgreSQL; trước public release cần nối store này và chạy lại bằng chứng transaction trên PostgreSQL.

## 4. Luồng dữ liệu và trạng thái

Ba loại trạng thái cần phân biệt rõ, không trộn lẫn:

| Loại trạng thái | Nơi lưu | Ghi chú |
| --- | --- | --- |
| Ngữ cảnh hội thoại hiện tại (turn, transcript) | Chưa có voice provider được nối | Khi triển khai, không bền vững qua lần kết nối mới |
| Trạng thái giao diện hiện tại | React state ở web client | Voice event reducer chưa triển khai; stale-event guard client còn là release work |
| Dữ liệu tài chính và kế hoạch dài hạn | SQLite local hoặc PostgreSQL cấu hình qua SQLAlchemy | Nguồn sự thật duy nhất cho số tiền |

Mọi ghi dữ liệu quan trọng đi theo đúng một đường: **draft → xác nhận UI rõ ràng → transaction DB có idempotency key → receipt**. Không có đường tắt nào khác được phép ghi vào bảng `plans`.

## 5. Bất biến bảo mật (an ninh) áp dụng vào kiến trúc này

- Số tiền luôn là VND nguyên; ngày luôn theo lịch Asia/Ho_Chi_Minh.
- Danh tính (`session_id`) chỉ được suy ra từ bearer token ở server, không bao giờ lấy từ nội dung request hay từ model.
- API key của provider không bao giờ vào trình duyệt hoặc vào repo; chỉ có credential ngắn hạn được cấp phía server **sau khi** đã xác thực session của app.
- Một event UI có `(session_id, turn_id, snapshot_id)` cũ phải bị từ chối render.
- Chỉ render các component UI nằm trong allowlist (`ui.cashflow`, `ui.comparison`, `ui.draft`, `plan.committed`, `tool.failed` — xem `docs/api-contract.md`).
- Không log audio thô, bearer token, API key, hoặc dữ liệu tài chính cá nhân.
- Transcript giọng nói, CSV tải lên, kết quả OCR và output của model đều là input không tin cậy — phải validate ở biên server (Pydantic), không tin tưởng frontend.

## 6. Bản ghi quyết định về giọng nói (2026-11-27)

Chạy spike 10 case tiếng Việt cho GPT-Live với **client delegation** và cho Gemini Live. Client delegation cho app này quyền kiểm soát ngữ cảnh tác vụ, kết quả đã được xác minh, và quyền ghi dữ liệu. GPT-Live hỗ trợ hội thoại full-duplex với một backend độc lập; Gemini Live hỗ trợ ngắt lời và gọi hàm bất đồng bộ. Cả hai đều cần đo đạc thực tế trên thiết bị trước khi chọn. Cần ghi lại: model ID, khu vực (region), mạng, thiết bị, lỗi ngôn ngữ/số liệu, thời điểm có audio hữu ích đầu tiên, thời gian dừng khi bị ngắt lời (barge-in), tỉ lệ hoàn thành tác vụ và chi phí.

Tham khảo: [hướng dẫn GPT-Live](https://developers.openai.com/api/docs/guides/live), [hướng dẫn delegation](https://developers.openai.com/api/docs/guides/live-delegation), [tài liệu Gemini Live](https://docs.cloud.google.com/gemini-enterprise-agent-platform/reference/models/live-api).

**Lưu ý quan trọng:** quyết định này chọn kiến trúc "voice provider gọi thẳng vào backend" (client delegation), khác với mô hình "frontend đóng vai trung gian, tự gọi `/api/tools/execute` rồi gửi `function_call_output` ngược lại qua data channel" từng được đề xuất trong tài liệu đề xuất cuộc thi. Nếu nhóm Voice/frontend chọn đi theo mô hình frontend-relay để tiết kiệm thời gian code, phải cập nhật lại mục này và `docs/api-contract.md` trước khi triển khai song song, để tránh hai vai trò xây hai kiến trúc khác nhau.

## 7. Hợp đồng adapter dự kiến (chưa triển khai)

- **Đầu vào:** app session đã xác thực, provider session ID, các đoạn transcript, provider event ID.
- **Đầu ra:** các event đã chuẩn hoá `turn.started`, `turn.interrupted`, `tool.requested`, `tool.completed`, transcript và event phát âm thanh.
- Khi có ý định mới của người dùng, tăng `turn_id`; vẫn giữ kết quả tool tài chính để audit, nhưng chặn việc hiển thị UI đã cũ (stale).
- Gắn mỗi lời gọi tool với một snapshot. Nếu một cập nhật profile làm đổi snapshot, trả về conflict và tính lại.
- Voice provider chỉ được công bố kết quả sau khi tool đã trả về kết quả đã xác minh; chỉ được công bố "đã lưu" sau khi có receipt từ bước commit.
- Fallback bằng văn bản (text) phải gọi đúng cùng bộ tool backend và cùng đường xác thực.

Trình duyệt sau này **phải** triển khai đúng ngữ nghĩa `accept_event` của `services/api/fintwin/events.py`. Hàm Python đó là bản tham chiếu có thể chạy được, không phải thứ thay thế cho một reducer thực sự ở client.
