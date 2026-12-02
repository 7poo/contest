# Hướng thiết kế chat FinTwin

## Tham chiếu

- Logo MoMo do người dùng cung cấp: lấy sắc hồng tím đậm làm màu nhấn (`#a50064`); không dùng wordmark hay linh vật MoMo trong sản phẩm.
- Ảnh tham chiếu trong [design-ref](design-ref/moni-chat-bubble.jpg) và [màn chào](design-ref/moni-greeting-suggestions.jpg): nền tím rất nhạt, chat theo một cột, bong bóng người dùng màu hồng, ô soạn dạng viên ở đáy màn hình. Đây là ảnh tham chiếu trong repo, không khẳng định là phiên bản MoMo hiện hành.
- [Trang MoMo về trợ thủ tài chính](https://www.momo.vn/tro-thu-tai-chinh) xác nhận ngữ cảnh sản phẩm là trợ giúp tài chính qua chat; cách trình bày cụ thể ở đây dựa trên các ảnh tham chiếu của repo.
- `ui-ux-pro-max` được tra cứu với `personal finance mobile chat assistant trust` và `mobile chat composer conversation`. Kết quả thiết kế hệ thống thiên về navy cho fintech nói chung nên không dùng bảng màu đó; giữ các nguyên tắc khoảng trắng, tương phản, vùng chạm và tập trung vào hội thoại.

## Quy tắc áp dụng

- Nền sáng hơi tím, lớp hồng nhẹ ở chân màn hình; magenta dùng cho tin người dùng và hành động chính, thẻ trả lời dùng nền trắng.
- Lời chào trái cạnh linh vật FinTwin, không đặt các thẻ gợi ý cố định lên màn chat. Lịch sử, tạo phiên mới và công cụ nghiệp vụ nằm trong bảng tiện ích mở từ biểu tượng lưới cạnh ô nhập; voice đứng riêng.
- Vùng chạm tối thiểu 44px. Chữ chat 13px theo yêu cầu hiển thị gọn; ô nhập 16px để tránh iOS tự phóng trang. Dải hồng bắt đầu `#d9278c` có tương phản trắng khoảng 4,55:1; đầu đậm `#a50064` khoảng 7,54:1.
- Khung điện thoại trên desktop là mockup trình diễn; trên điện thoại thật giao diện dùng toàn viewport.
- Header và chọn phiên nằm ngoài vùng cuộn. Chỉ nội dung hội thoại cuộn, kết thúc phía trên ô soạn; thanh cuộn được ẩn về mặt hình ảnh nhưng vùng hội thoại vẫn dùng được bằng chạm, chuột và bàn phím.
