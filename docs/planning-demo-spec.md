# Đặc tả đề xuất cho luồng Bình đổi ưu tiên tài chính

**Đích sản phẩm:** Sau khi mở phiên và cấp quyền mic, Bình có thể hoàn thành cuộc tư vấn bằng tiếng Việt, kể cả khi không nhìn màn hình. Agent giữ ngữ cảnh, tự gọi công cụ tính và giải thích theo câu hỏi. Biểu đồ tự xuất hiện để đối chiếu. Theo quy ước dự án hiện hành, lưu kế hoạch chính thức cần một lần xác nhận trên UI.

**Trạng thái hiện tại:** Mic dùng thao tác bắt đầu và chốt từng lượt. Transcript đi qua cùng API với text. Provider thật và thiết bị thứ hai còn chờ nghiệm thu. Các lượt rảnh tay bên dưới là yêu cầu triển khai. [Luồng hiện có](../README.md#bật-thử-webrtc-local)

## Bộ kiểm thử chat trước khi nối voice

Chạy từ thư mục gốc. Bộ API dùng SQLite riêng cho từng ca, fixture demo và phản hồi semantic planner kiểm soát được. Các phép tính, truy vấn, kiểm revision và ghi bản nháp chạy qua code thật.

```powershell
uv run --frozen --extra dev python -m pytest -q tests/test_agent_prevoice_acceptance.py tests/test_agent_llm.py tests/test_semantic_api.py tests/test_semantic_query.py tests/test_semantic_graph.py
uv run --frozen --extra dev python -m pytest -q
uv run --frozen --extra dev ruff check .
npm --prefix services/web test
npm --prefix services/web run typecheck
```

Khởi động API và Vite theo [README](../README.md#chạy-local-với-sqlite), sau đó chạy `npm --prefix services/web run test:e2e`. Có thể dùng `npm --prefix services/web run test:e2e:planning` để chỉ chạy hai luồng hoạch định trên Chromium.

| Ca | Dữ liệu kiểm thử | Kết quả cần đạt |
| --- | --- | --- |
| CHAT-01 Hội thoại của Bình | Mở hai mục tiêu, ưu tiên khẩn cấp, đổi sang du lịch, hỏi cách tính và nhắc lại | Giữ ngày 01/10/2027 khi đổi ưu tiên, tăng revision khi tính lại. Hai phương án đạt 50 triệu và 20 triệu tại hạn. Hỏi lại không làm mất bảng hoặc tính lại phương án. |
| CHAT-02 Tra cứu giữa luồng | Hồ sơ An, đếm giao dịch và hỏi tổng chi tháng 10/2026 qua chat và semantic API | Đếm 122 dòng, tổng chi 18 triệu VND theo v2. Hỏi chen không đổi revision và có thể quay lại planning. |
| CHAT-03 Có đánh đổi | Bình có 70 triệu, sàn 30 triệu, bỏ thu chi dự kiến và ưu tiên quỹ khẩn cấp trong hồ sơ | Nâng ưu tiên du lịch làm phân bổ chuyển sang du lịch. Cả hai phương án phải giữ sàn theo lịch dự kiến và stress. |
| CHAT-04 Thủng sàn khi stress | Bình có 45 triệu, sàn 30 triệu và không có thu chi dự kiến | Lịch dự kiến giữ sàn, stress tháng 12 thấp hơn sàn ít nhất 5,2 triệu VND. Không tạo được nháp. |
| CHAT-05 Số tiền viết bằng chữ | Provider giả trả sai tiền mua hoặc phí trả góp | Agent yêu cầu làm rõ. Kết quả model sai không được dùng làm đầu vào mô phỏng. |
| CHAT-06 Retry và dữ liệu cũ | Gửi đồng thời cùng UUID, retry sau khi request xong, đổi nội dung, phiên, snapshot hoặc revision | Một lần thực thi cho cùng lượt. Cache trả đúng kết quả trước nếu còn hiện hành. Trả 409 cho lần đang xử lý hoặc dữ liệu cũ. Không lấy được kết quả của phiên khác. |
| CHAT-07 Ghi và tải lại | Tạo nháp theo tên, nói “đồng ý”, rồi xác nhận bằng UI và gửi lại cùng khóa | Trước xác nhận có một nháp pending và không có kế hoạch. Sau xác nhận có đúng một kế hoạch và một biên nhận, kiểm được sau khi tải lại. |
| CHAT-08 Giao diện | Chromium 390 px, hỏi tiếp trong workflow và gửi yêu cầu với phương án cũ | Giữ bảng khi hỏi thêm. Request cũ bị từ chối, nháp hợp lệ vẫn có nút xác nhận. |

Mã kiểm thử ở [API acceptance](../tests/test_agent_prevoice_acceptance.py), [NLU](../tests/test_agent_llm.py), [semantic API](../tests/test_semantic_api.py) và [Chromium E2E](../services/web/e2e/planning-workflow.spec.mjs). Để nghiệm thu giọng nói thật, chạy các ca ở [voice cases](../evals/voice-cases.csv) và ghi số đo vào [voice results](../evals/voice-results.csv).

**Quyết định sản phẩm còn mở:** Nếu phạm vi “100% giọng nói” bao gồm cả ghi kế hoạch chính thức, cần chốt cơ chế ủy quyền cho đúng bản nháp, cập nhật quy ước xác nhận trong `AGENTS.md` và hợp đồng API, rồi kiểm thử trường hợp nháp cũ, câu nhận nhầm và phát lại. Trong luồng MVP hiện hành, một câu “đồng ý” có thể chốt tham số mô phỏng nhưng không cấp quyền ghi kế hoạch.

### Kịch bản nói cần chạy được

| Lượt | Bình nói | Agent và hệ thống thực hiện |
| --- | --- | --- |
| 1 | “Lập kế hoạch cho quỹ khẩn cấp và chuyến du lịch của mình.” | Đọc hồ sơ của Bình, dùng hạn đã khai báo và hỏi một câu về ưu tiên nếu cần. Khi cần hỏi thời gian mô phỏng, gợi ý ngày hợp lệ theo các hạn đang có để Bình có thể đáp “đúng rồi”. |
| 2 | “Ưu tiên quỹ khẩn cấp trước.” | Chọn đúng mục tiêu tiếng Việt trong hồ sơ, lấy dữ liệu tài chính, tính hai phương án. Nói kết luận và hệ quả quan trọng nhất. Nếu thiếu dự phòng, nói rõ số thiếu và ngày ngay trong lượt này. |
| 3 | Bình ngắt lời: “Khoan, nếu ưu tiên du lịch thì sao?” | Dừng phát âm thanh cũ, giữ hồ sơ và thời hạn, thay ưu tiên rồi tính lại. Bỏ kết quả đến muộn của lượt đã bị thay thế. |
| 4 | “Số đó tính thế nào?” | Giải thích số vừa nhắc bằng kết quả tool của phương án hiện hành. Nếu có hai số có thể được nhắc tới, hỏi “Bình muốn nghe về khoản dành cho du lịch hay phần quỹ khẩn cấp còn thiếu?”. Cho phép nói “nhắc lại” để nghe lại cùng kết quả. |
| 5 | “Lấy phương án ưu tiên du lịch, tạo nháp giúp mình.” | Đối chiếu tên phương án với phiên bản kết quả hiện hành, kiểm điều kiện, tạo nháp đúng một lần và đọc lại tên phương án cùng trạng thái chờ xác nhận. Nếu bị chặn, nói lý do. |
| 6 | “Dừng ở đây.” | Dừng nghe và phát âm thanh. Bình có thể kết thúc demo tư vấn tại bản nháp. Nếu chọn lưu chính thức, UI yêu cầu xác nhận rồi agent đọc biên nhận sau khi server trả thành công. |

Đầu việc phía agent là hiểu tham chiếu tiếng Việt, chọn tool, giữ ngữ cảnh và tạo lời đáp có thể hiểu khi chỉ nghe. Đầu việc bàn giao cho người phụ trách voice là tự chốt lượt khi người dùng nói xong, ngắt phát khi người dùng chen lời, nghe tiếp trong phiên và dừng mic theo yêu cầu. Chỉ chuyển transcript đã chốt sang nghiệp vụ. Khi nghe không rõ mục tiêu, ngày hay số tiền, hỏi lại đúng chi tiết đó trước khi dùng tool. Transcript lặp cùng lượt không được tạo thêm nháp.

## 1. Chốt dữ liệu và lời thoại demo

Mở phiên Bình và ánh xạ “quỹ khẩn cấp”, “chuyến du lịch” về hai mục tiêu của snapshot. Dùng kịch bản QA hiện có với Emergency fund và Annual travel làm mốc so kết quả. Bình dùng tên tiếng Việt và ngày nói tự nhiên trong kịch bản nghiệm thu voice.

Chạy luồng trên bộ seed hiện hành và ghi lại hai kết quả thật. Kiểm tra có mục tiêu nào đổi phân bổ, phương án nào đủ điều kiện tạo nháp. Nếu mọi chênh lệch bằng 0, dùng lời giải thích ở bước 2. Nếu muốn trình diễn sự đánh đổi, chuẩn bị một bản hồ sơ Bình có ngân sách hạn chế bằng luồng cập nhật hồ sơ đã xác nhận, ghi rõ số đầu vào và chạy lại. Chốt lời thoại theo kết quả đo được.

## 2. Rút gọn lời trả lời của agent

Sửa hàm `_planning_comparison_text` trong `services/api/fintwin/app.py`. Trả lời về phương án vừa yêu cầu. Dùng tên mục tiêu và tên phương án xuyên suốt. Hai phương án phải thuộc cùng lần so sánh, cùng snapshot và cùng ngày kết thúc mô phỏng.

| Điều kiện từ tool | Nội dung trả lời |
| --- | --- |
| Có thay đổi | “Nếu ưu tiên du lịch, khoản dành thêm cho du lịch tăng [X đồng]. Đến [ngày hạn], quỹ khẩn cấp còn thiếu [Y đồng].” Lấy X từ chênh lệch phân bổ của du lịch, Y từ phần thiếu ở phương án mới. Nếu Y bằng 0, ghi “quỹ khẩn cấp vẫn đạt mục tiêu”. Chọn động từ tăng/giảm theo dấu thực tế. |
| Tất cả chênh lệch bằng 0 | “Hai cách ưu tiên cho cùng mức phân bổ.” Nêu mục tiêu đã đủ hoặc còn thiếu theo kết quả tại hạn. |
| Lịch dự kiến thủng sàn | Nêu số tiền thiếu lớn nhất, ngày số dư thấp nhất và trạng thái chưa thể tạo nháp. |
| Chỉ kịch bản bất lợi thủng sàn | “Lịch dự kiến giữ được mức dự phòng. Nếu tháng [M] diễn biến theo kịch bản bất lợi, số dư sẽ thấp hơn sàn [S đồng] vào [D].” Đưa cảnh báo vào phần luôn hiển thị. |
| Đủ điều kiện tạo nháp | Nêu số dư thấp nhất sau phân bổ và ngày tương ứng. Cho người dùng chọn tạo nháp của phương án đó. |

Trình tự đọc là kết quả cho mục tiêu, hệ quả với dự phòng, hành động có thể làm. Nếu hai kịch bản đều thiếu, ghi riêng kết quả của từng kịch bản. Nếu bộ tối ưu trả về phương án không khả thi, dùng lý do server cung cấp. Lời nói mặc định gồm một hoặc hai câu ngắn. Đọc tên mục tiêu, đơn vị tiền và ngày theo tiếng Việt. Trả phần chi tiết khi Bình hỏi tiếp.

## 3. Thêm biểu đồ ngay dưới câu trả lời

Trong `ComparisonTable.tsx`, khi payload hoạch định hợp lệ, hiển thị nhóm thanh ngang theo mục tiêu. Mỗi nhóm ghi tên, ngày hạn và số tiền đích. Trong nhóm có hai thanh “Giữ ưu tiên hiện tại” và “Đổi ưu tiên”. Tất cả thanh dùng một trục VND bắt đầu từ 0. Đánh dấu đích riêng cho từng mục tiêu.

| Nhãn trên biểu đồ | Trường của từng mục tiêu trong `planning_output.goals[]` |
| --- | --- |
| Đã có | `already_funded_vnd`, đoạn đầu thanh |
| Dự kiến thêm tại ngày hạn | `new_allocation_vnd`, đoạn nối tiếp |
| Tổng dự kiến vào hạn | `funded_at_deadline_vnd`, nhãn cuối thanh |
| Còn thiếu / đã đạt | `remaining_gap_vnd`, nhãn chữ bên cạnh |
| Đích và hạn | `target_vnd`, `deadline` |

Ghép mục tiêu giữa hai phương án bằng `goal_id`. Frontend chỉ định dạng số và vẽ tỷ lệ. Người dùng đọc được kết quả qua nhãn và bảng trên điện thoại, kể cả khi không phân biệt màu hoặc không thể hover. Khi hai phương án trùng nhau, giữ nhãn kết luận ở bước 2. Biểu đồ diễn tả khoản phân bổ một lần tại hạn mục tiêu.

## 4. Cho phép kiểm tra số liệu

Bình có thể hỏi “Vì sao?” hoặc “Tính thế nào?” để nghe số gốc và giả định liên quan đến câu vừa trả lời. Màn hình cung cấp thêm nút “Xem cách tính” ngay sau biểu đồ. Khi mở, dùng lại bảng so sánh hiện có. Hiển thị kỳ mô phỏng, lịch thu chi dự kiến, tháng áp dụng kịch bản bất lợi và nguồn dự báo giả lập theo dữ liệu server đã trả. Với Bình, khoản chi tương lai hiện được gộp theo tháng. Chỉ giải thích nguyên nhân xuống đáy đến mức lịch thu chi thực sự hỗ trợ.

Số thiếu so với sàn lấy từ `planned.after_allocation.reserve_shortfall_vnd` hoặc `stress.after_allocation.reserve_shortfall_vnd`. Lấy ngày từ `minimum_balance_date` của chính kịch bản đó. Chênh lệch giữa các phương án dùng `allocation_deltas[].delta_vnd`. Bảng chi tiết giữ cả trước và sau phân bổ để kiểm tra. Nếu cần hiển thị thêm dữ kiện chưa có trong payload, đề xuất trường trong API contract trước khi triển khai.

## 5. Ràng buộc hành động trên kết quả hiện hành

Mỗi nút “Tạo bản nháp” gắn với đúng phương án. Chỉ bật khi `draft_eligible` bằng true và kết quả còn hiện hành. Khi Bình đổi ưu tiên, khóa thao tác ở kết quả cũ. Nếu thẻ cũ vẫn còn trong lịch sử, ghi “Đã có phương án mới”. Server kiểm lại quyền sở hữu, snapshot, revision và điều kiện dự phòng khi nhận yêu cầu. Nếu bị từ chối do kết quả cũ, đưa người dùng về kết quả mới.

Payload thiếu trường bắt buộc hoặc sai kiểu phải có thông báo lỗi và không có hành động tạo nháp từ thẻ lỗi. Khi tool thất bại, hiển thị trạng thái chưa tính được. Một khoản thiếu bằng 0 chỉ được hiển thị khi tool trả đúng số 0. Sau bước tạo nháp, hiển thị “Chờ xác nhận”. Chỉ hiển thị “Đã lưu” khi người dùng bấm xác nhận trên UI và server trả biên nhận. Retry cùng khóa phải trả cùng biên nhận.

## 6. Nghiệm thu trước demo

Sau khi cấp quyền mic và mở phiên, thử trọn các lượt 1–5 trên thiết bị thật với màn hình quay khỏi người dùng. Bình phải nghe được phương án nào thay đổi, dự phòng có đủ không và nháp đã được tạo chưa. Đo thời gian từ cuối câu đến lúc bắt đầu được trả lời, thời gian dừng phát khi chen lời và kiểm số nháp khi transcript bị gửi lặp. Ghi kết quả đo của provider vào `evals/voice-results.csv`. Chạy thêm một lượt có tên mục tiêu mơ hồ và một lượt nói “dừng ở đây” để kiểm tra hỏi lại và đóng mic.

| Ca | Kết quả phải quan sát được |
| --- | --- |
| Đổi ưu tiên có đánh đổi | Chat dùng đúng dấu và đúng mục tiêu. Thanh, bảng và nhãn hiển thị cùng số backend trả. |
| Hai phương án trùng nhau | Chat nói rõ phân bổ giữ nguyên. Hai thanh tương ứng dài bằng nhau. |
| Lịch dự kiến đủ, kịch bản bất lợi thiếu | Cảnh báo hiện cả lúc đóng phần chi tiết. Số thiếu, ngày và trạng thái nút khớp đúng phương án. |
| Đổi ưu tiên khi đang xem thẻ cũ | UI khóa thẻ cũ. Gửi lại yêu cầu trực tiếp với phương án cũ nhận 409. |
| Payload lỗi hoặc tool thất bại | Người dùng thấy trạng thái lỗi, không thấy số tiền hay nút xác nhận giả. |
| Tạo nháp, xác nhận, tải lại | Chỉ bước xác nhận tạo kế hoạch. Tải lại vẫn thấy đúng một kế hoạch. |

Mở rộng test nghiệp vụ ở `tests/test_agent_planning.py`, test hiển thị ở `ComparisonTable.test.tsx` và chạy xuyên suốt bằng `services/web/e2e/planning-workflow.spec.mjs`. Dùng fixture kiểm thử riêng cho các nhánh khó xuất hiện trong seed. Kiểm trên màn hình điện thoại, bằng bàn phím và đọc thành tiếng đoạn tóm tắt. Hoàn thành khi một người xem trả lời được ba câu từ màn hình kết quả: mục tiêu nào thay đổi, dự phòng có đủ không, và kế hoạch đã lưu hay mới ở dạng nháp?

Lệnh kiểm tra sau khi triển khai, chạy từ thư mục gốc. Chạy E2E với API và web dev server đang hoạt động theo cấu hình của dự án.

```powershell
uv run --frozen --extra dev python -m pytest -q
uv run --frozen --extra dev ruff check .
npm --prefix services/web run typecheck
npm --prefix services/web test
npm --prefix services/web run test:e2e:planning
```
