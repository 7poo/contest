# Hướng thiết kế chat FinTwin

## Tham chiếu

- Logo MoMo do người dùng cung cấp: lấy sắc hồng tím đậm làm màu nhấn (`#a50064`); không dùng wordmark hay linh vật MoMo trong sản phẩm.
- Ảnh tham chiếu trong [design-ref](design-ref/moni-chat-bubble.jpg) và [màn chào](design-ref/moni-greeting-suggestions.jpg): nền tím rất nhạt, chat theo một cột, bong bóng người dùng màu hồng, ô soạn dạng viên ở đáy màn hình. Đây là ảnh tham chiếu trong repo, không khẳng định là phiên bản MoMo hiện hành.
- [Trang MoMo về trợ thủ tài chính](https://www.momo.vn/tro-thu-tai-chinh) xác nhận ngữ cảnh sản phẩm là trợ giúp tài chính qua chat; cách trình bày cụ thể ở đây dựa trên các ảnh tham chiếu của repo.
- `ui-ux-pro-max` được tra cứu với `personal finance mobile chat assistant trust` và `mobile chat composer conversation`. Kết quả thiết kế hệ thống thiên về navy cho fintech nói chung nên không dùng bảng màu đó; giữ các nguyên tắc khoảng trắng, tương phản, vùng chạm và tập trung vào hội thoại.

## Quy tắc áp dụng

- Nền sáng hơi tím, lớp hồng nhẹ ở chân màn hình; magenta dùng cho tin người dùng và hành động chính, thẻ trả lời dùng nền trắng.
- Lời chào mời người dùng nêu điều cần trợ giúp. Lịch sử, tạo cuộc trò chuyện mới và các công cụ nằm trong bảng tiện ích. Mic nằm ở thanh soạn.
- Vùng chạm tối thiểu 44 px. Ô nhập 16 px để tránh iOS tự phóng trang. Hồng tím đậm là màu của hành động chính.
- Lưới Bootstrap xếp hội thoại và kết quả trên hai cột ở màn hình rộng. Điện thoại hiển thị một cột với thanh soạn luôn trong tầm chạm.
- Các mục Kết quả, Kế hoạch và Hồ sơ có hành động mở rõ ràng. Bản nháp từ hội thoại xuất hiện cùng kết quả và cần một lần bấm xác nhận.
- Lượt gõ và lượt mic dùng chung lịch sử hội thoại. Web chỉ gửi bản chép lời cuối đã chốt, còn số liệu và sự kiện giao diện đến từ API.
