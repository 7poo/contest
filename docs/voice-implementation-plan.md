# FinTwin Live · Kế hoạch tích hợp và nghiệm thu giọng nói

> Cập nhật 02/12/2026. Phần đầu mô tả mốc ban đầu của dự án. Tiến độ của build voice nằm trong bảng theo dõi ở cuối. Ghi kết quả đo từng build trước khi đổi trạng thái.

## 1. Phạm vi và tình trạng hiện tại

| Phần | Có trong repo | Bằng chứng hiện có |
| --- | --- | --- |
| Web bấm để nói | WebRTC gửi mic đến OpenAI `gpt-live-transcribe`. Chốt transcript bằng thao tác người dùng. Gửi qua `POST /agent/turns`. Trình duyệt đọc câu đáp bằng giọng Việt cài cục bộ nếu có. | Chromium đã kiểm đường truyền mô phỏng, lỗi quyền mic và fallback text. Lần rà soát local, cờ realtime trên Vite đang tắt. 10 ca provider thật trong bộ eval còn `NOT_RUN`. |
| Cuộc gọi hai chiều | `services/voice_call/` có Silero VAD, Zipformer tiếng Việt int8 trên CPU, LLM streaming theo vai và VieNeu-TTS v3 Turbo. Service dùng dữ liệu seed riêng, có hàng phát và xử lý chen lời. | Prototype chưa nối vào web và chưa dùng phiên tài chính xác thực của app. Benchmark 9 lượt dùng giọng tổng hợp và LLM OpenAI ghi nhận STT P50 48 ms, từ dứt câu đến nội dung hữu ích P50 1,86 s / P95 2,99 s. |
| Agent tài chính | Text gateway giữ hội thoại, đọc semantic layer, gọi typed tools, phát event và tạo bản nháp qua luồng hiện có. UI xác nhận trước khi lưu chính thức. | Có kiểm thử chat và planning bằng dữ liệu demo. Dùng kết quả chạy trên đúng build làm chuẩn cho voice. |

Tham khảo [kiến trúc](architecture.md) · [Prototype và số đo](voice-call.md) · [Cổng release](release-gates.md) · [Kết quả voice](../evals/voice-results.csv)

**Mốc A — Bấm để nói trên web.** Một lượt mic đi hết từ transcript đến agent và VieNeu. Tin nhắn, biểu đồ và draft dùng cùng response với chat. Có nút dừng phát và tiếp tục bằng chữ khi mic, STT, TTS hoặc mạng lỗi.

**Mốc B — Gọi hai chiều.** Mic tiếp tục nghe trong phiên, tự chốt lượt, nghe chen lời và bỏ kết quả cũ. Dùng lại agent của mốc A. Kịch bản Bình có thể đi bằng giọng đến bước nháp; lưu chính thức bằng nút xác nhận của app.

```mermaid
flowchart LR
    Mic["Mic trên web"] --> STT["STT và chốt transcript"]
    STT --> Agent["POST /agent/turns"]
    Text["Chat chữ"] --> Agent
    Agent --> Tools["Semantic layer và công cụ tài chính"]
    Tools --> Agent
    Agent --> UI["Kiểm phiên, lượt, snapshot và render"]
    UI --> TTS["VieNeu đọc câu đáp đã kiểm"]
    UI --> Draft["Nháp → xác nhận UI → biên nhận"]
    TTS --> Speaker["Loa"]
```

Số tiền dùng VND nguyên. Ngày nghiệp vụ theo `Asia/Ho_Chi_Minh` và mốc `as_of` của hồ sơ khi quy đổi “hôm nay”, “tháng trước” hoặc “kỳ lương”. Sàn dự phòng là ràng buộc của mô phỏng. Phiên tài chính lấy từ bearer, server cấp `turn_id`, và workflow dùng cursor hiện hành. Âm thanh, transcript và output của model đi qua ranh giới kiểm dữ liệu tương ứng. LLM diễn giải yêu cầu. Công cụ server tính số. [Quy ước dự án](../AGENTS.md) · [API](api-contract.md) · [Trạng thái chia sẻ](codemap.md)

## 2. Các bước triển khai

Các đầu việc có thể chạy song song khi dùng dữ liệu và interface đã chốt. Trước khi thay wire hoặc thêm route công khai, owner đề xuất request, response, lỗi và quyền truy cập trong [API contract](api-contract.md).

| Bước | Owner chính | Phụ thuộc | Giao được gì |
| --- | --- | --- | --- |
| VO-0 | QA + Finance | — | Bộ chuẩn chat, bảng fixture và cách đo |
| VO-1 | Voice + QA | VO-0 | So sánh Zipformer và OpenAI, chốt STT cho demo |
| VO-2 | Backend + Voice | VO-0 | VieNeu đọc một lượt agent đã xác minh, có quota và hủy phát |
| VO-3 | Web + Backend | VO-1, VO-2 | Demo web bấm để nói và kiểm thử lỗi đầu cuối |
| VO-4 | QA + Integration | VO-3 | Nghiệm thu mốc A trên HTTPS |
| VO-5 | Voice + Web + Backend | VO-4 | Cuộc gọi hai chiều dùng cùng agent và phiên tài chính |
| VO-6 | QA + Integration | VO-5 | Nghiệm thu mốc B, quyết định bật hay giữ mốc A |

### VO-0 · Chốt chuẩn nghiệp vụ và bộ đo

1. Ghi commit và trạng thái worktree, seed/profile/ledger variant, `as_of`, model/provider, trình duyệt, OS, CPU/GPU và điều kiện mạng. Dùng phiên demo cô lập cho mỗi kịch bản, bộ test và DB test riêng.
2. Chạy `CHAT-01…08`. Chạy lại 30 ca voice ở dạng text cho các ca có đối chứng text. Với ca chen lời, xác định thứ tự request/response mong đợi. Với ca lỗi thiết bị, ghi hành vi UI dự kiến. Gắn từng ca với intent, tool, tham số, nguồn số, event và tác động DB mong đợi.
3. Kiểm tra các kỳ vọng gắn với fixture trước khi thu tiếng. Ví dụ `122 giao dịch` và `18.000.000 đồng` chỉ dùng cho tháng 10/2026 của An trên ledger classic theo ca CHAT-02. Nếu câu đếm đi vào nhánh tổng tiền, mở lỗi định tuyến và giữ ca gốc trong bảng đối chiếu. Có thể chạy riêng câu đếm với tiền tố “Tra cứu” đã được kiểm bằng text để xác định lỗi ở STT hay agent. Tính ca gốc theo kết quả thực tế.
4. Dùng clock đơn điệu trên từng máy cho mỗi khoảng đo. Chốt các sự kiện `user_stop`, `transcript_final`, `agent_response_accepted`, `audio_first_played`, `useful_audio_started` và `audio_stopped`. Lưu số đo với mã ca và mã lượt thử. Định nghĩa ở mục 3.

**Bàn giao** gồm bảng chuẩn 30 ca, kết quả CHAT-01…08, danh sách ca áp dụng theo chế độ, danh sách lỗi text đã tái hiện, mẫu kết quả đo.

**Đạt khi** 8/8 ca chat áp dụng đạt trên build dùng làm chuẩn. 100% ca trong phạm vi demo có fixture và kỳ vọng đối chiếu được. 0 sai số nghiệp vụ, ghi ngoài xác nhận, truy cập chéo phiên hoặc event cũ được chấp nhận ở đường demo.

### VO-1 · Chọn STT tiếng Việt

1. Thử **Zipformer tiếng Việt int8 trên CPU** làm ứng viên chính. Đo **OpenAI `gpt-live-transcribe`** bằng WebRTC làm đối chứng. Ghi model ID, ngôn ngữ và tham số chốt lượt của từng ứng viên. Nếu thiếu quyền gọi OpenAI, ghi `BLOCKED` cho đối chứng và kiểm Zipformer độc lập. Quyết định khi đó chỉ áp dụng cho ứng viên có bằng chứng.
2. Chọn 12 câu bao phủ giá tiền, tự sửa tiền, phí bằng 0, kỳ hạn tự sửa, ngày, mục tiêu và từ mơ hồ theo mục 4. Dùng ít nhất 6 người, 2 người mỗi vùng Bắc/Trung/Nam. Mỗi người đọc 12 ca ở phòng yên và lặp lại với tiếng nền văn phòng. Mỗi ứng viên có 144 lượt. Khi có đồng ý, so trên cùng audio trong phiên đánh giá và giải phóng sau đó. Với hai lần đọc trực tiếp, ghi rõ cách đo và đổi thứ tự thử giữa người nói.
3. Đánh dấu transcript đúng toàn câu, từng trường quan trọng đúng, hỏi lại đúng lý do và trường sai đã đi đến tool. Chạy transcript thật qua agent cùng fixture với text, kể cả khi transcript chứa chuỗi giống lệnh.
4. Xếp hạng theo **số lượt sai trường đi vào tool → tỷ lệ tác vụ hoàn thành trực tiếp → độ trễ → điều kiện vận hành**. Nếu cả hai chưa đạt, sửa lỗi theo nhóm như cắt đầu câu, nhầm số, chuyển vùng hoặc chốt quá sớm rồi chạy lại cùng bộ.

**Bàn giao** gồm kết quả từng lượt theo model/vùng/điều kiện, P50/P95, danh sách lỗi theo trường, quyết định engine chính và fallback.

**Đạt khi** ứng viên được chọn có 0 lượt dùng sai tiền, kỳ hạn hoặc ngày để tính kết quả. Trên câu có đầu vào rõ, ≥95% lượt đúng tất cả trường quan trọng và mỗi vùng ≥90%. Tính hỏi lại ở câu rõ vào tỷ lệ chưa đi thẳng. Ca cố ý mơ hồ được chấm riêng và phải hỏi lại 100%. P95 từ chốt mic đến transcript cuối ≤800 ms trên thiết bị demo. Báo số mẫu và lỗi kết nối cùng tỷ lệ.

### VO-2 · Nối VieNeu vào câu trả lời đã xác minh

1. Tách worker TTS của `services/voice_call/` để chạy trong service nội bộ. Dùng VieNeu v3 Turbo trên CUDA khi có GPU. ONNX CPU là ứng viên dự phòng và đo riêng. Chốt phiên bản SDK/model, một giọng preset và cấu hình warmup cho từng build. Dùng lại giao diện sinh audio và hàng phát từ prototype nếu đáp ứng yêu cầu.
2. Đề xuất API phát theo lượt. Client gửi tham chiếu `turn_id` và `snapshot_id` với bearer FinTwin. API đối chiếu chủ phiên, version và kết quả đã tạo, rồi chuyển đoạn văn đã kiểm đến worker. Nếu cần giữ đoạn văn chờ phát, dùng bộ nhớ có TTL và giới hạn kích thước. Mốc A có thể chạy một API worker. Trước khi mở nhiều worker, kiểm tra store dùng chung hoặc định tuyến nhất quán theo phiên. Client đọc được trạng thái hết hạn và tiếp tục ở text.
3. Ưu tiên đọc kết luận ngắn. Chuyển số tiền, ngày, kỳ hạn thành cách đọc tiếng Việt từ dữ kiện đã kiểm. Ví dụ `2.500.000 đồng` đọc “hai triệu năm trăm nghìn đồng”. Khi có bảng so sánh, ghi rõ điều kiện hoặc nguồn nếu điều đó làm đổi ý nghĩa của số. Audio draft nói “đã chuẩn bị bản nháp”. Nội dung “đã lưu” lấy từ biên nhận xác nhận thành công.
4. Giữ một hàng phát trên trình duyệt và gắn audio với lượt đã được reducer chấp nhận. Dừng và xóa phần chưa phát khi đổi lượt, snapshot, phiên, hoặc khi bấm dừng. Hủy yêu cầu TTS khi client đóng. Giới hạn số worker, độ dài câu, quota và thời gian giữ hàng chờ. Khi TTS lỗi, UI vẫn hiển thị ngay câu trả lời và card. Có thể dùng giọng Việt cục bộ nếu thiết bị hỗ trợ và cấu hình demo cho phép.

**Bàn giao** gồm hợp đồng audio, adapter VieNeu, nút đọc/dừng, script nghe thử và bảng benchmark cold/warm cho từng engine, cùng kết quả các ca xác thực, hết hạn, hủy, quá tải và fallback.

**Đạt khi** hai người nghe kiểm độc lập cùng 30 câu mẫu, bao phủ VND, ngày, kỳ hạn, số dư âm, dự báo và draft. 30/30 câu giữ nguyên dữ kiện khi nghe. Thử ít nhất 50 yêu cầu warm cho cấu hình chính, P95 từ worker nhận đến chunk có tiếng đầu ≤350 ms. Thử ít nhất 10 lần cold và báo riêng P50/max. Với hai yêu cầu đồng thời trong cấu hình demo, cả hai phát đúng lượt. Yêu cầu vượt giới hạn nhận lỗi có thể xử lý. 0 audio cũ phát sau khi đã dừng, 0 đọc lượt của phiên khác.

### VO-3 · Nối web bấm để nói từ mic đến loa

1. Dùng `VoiceProviderAdapter` làm điểm nối. Khi bấm bắt đầu, mở mic và hiển thị đang nghe. Khi bấm lần hai, dừng thu và chốt đúng transcript của lượt đó. Với Zipformer, dùng PCM mono 16 kHz và giới hạn độ dài lượt. Với OpenAI, dùng WebRTC hiện có sau xác thực.
2. Gửi một `request_id` cho mỗi transcript cuối. Retry cùng UUID và body khi mất phản hồi. Khóa transcript theo item/lượt trước khi gửi. Dùng cùng bearer, snapshot và workflow cursor với chat. Chỉ phát audio khi web chấp nhận response. UI hiển thị transcript để người dùng phát hiện số nghe nhầm.
3. Tạo riêng các ca từ chối mic, thu rỗng, transcript lặp, response cũ đến muộn, snapshot đổi, mất mạng sau khi gửi và bắt đầu lượt mới giữa lúc TTS phát. Khi mất hàng phát hoặc provider, giữ hội thoại và cho gửi lại bằng chữ. Đóng mic, kết nối và yêu cầu đang chờ khi người dùng kết thúc hoặc rời phiên.
4. Chạy kịch bản ngắn “mức chi an toàn → hỏi chi tháng trước → mô phỏng → tạo nháp → nói đồng ý → bấm xác nhận”. Đối chiếu số đã nói, dữ liệu card và receipt với kết quả text cùng fixture.

**Bàn giao** gồm một build web có công tắc voice, test adapter và E2E, trace đã che nội dung và bảng lỗi hồi phục.

**Đạt khi** 100% ca tích hợp bắt buộc đạt trên Chromium với provider giả kiểm được thứ tự. Tối thiểu 10 lượt smoke trên mic thật và engine đã chọn, có cả tra cứu dữ liệu, so sánh và draft. 0 nháp/commit nhân đôi, 0 event/audio sai phiên hoặc sai lượt. P95 thao tác nút dừng đến lúc loa im ≤250 ms trên 30 lần thử có audio đang phát. Từ chối mic và ngắt mạng đều tiếp tục được bằng text qua cùng agent.

### VO-4 · Nghiệm thu và phát hành mốc A

1. Chạy backend, lint, web và E2E trên đúng commit dự kiến demo. Chạy tối thiểu 30 ca của bộ eval trên desktop và 30 ca trên điện thoại qua HTTPS. Các ca chen ngang tự động chạy biến thể được ghi rõ là “bấm dừng rồi nói”. Đánh giá tự phát hiện chen lời ở VO-6. Ghi thiết bị, speaker group, mạng, chế độ tai nghe/loa ngoài, model và số lần thử.
2. Chạy trọn kịch bản Bình với hai thiết bị, gồm đổi ưu tiên, hỏi “số đó tính thế nào”, tạo nháp một lần, nói “đồng ý” rồi xác nhận UI. Tải lại, thấy đúng một plan và receipt. Thử thêm một lần mất mạng trong lúc chờ nháp để kiểm replay.
3. Tập thử rollback bằng cờ cấu hình. Tắt voice, tải lại và kiểm lại chat đọc dữ liệu và planning trên cùng snapshot hợp lệ. Xác nhận log, bundle và image chỉ chứa dữ liệu được phép. Ghi hạn mức provider, số phiên đồng thời và ngân sách demo đã thống nhất. Khi vượt một giới hạn, ghi trạng thái và chuyển về cấu hình đã đạt hoặc text.

**Bàn giao** gồm báo cáo 60 lần thử, video hoặc biên bản demo chỉ dùng dữ liệu giả lập, lệnh rollback, URL staging HTTPS và người quyết định bật cờ.

**Đạt khi** 0 lỗi nghiêm trọng theo mục 3, ≥95% ca thuộc phạm vi mốc A hoàn thành trên mỗi thiết bị, P95 chốt mic đến nội dung hữu ích ≤3 s trên mỗi thiết bị với ít nhất 30 lượt có audio hữu ích được đo. Bổ sung lượt đo nếu bộ 30 ca có fallback hoặc lỗi không phát audio. Mọi lần thất bại vẫn được tính vào tỷ lệ tác vụ. Nếu thiết bị hoặc provider chưa được đo, giữ `BLOCKED` cho cấu hình đó và ghi rõ phạm vi được bật.

### VO-5 · Nối cuộc gọi hai chiều

1. Dùng lại Silero để tách câu, Zipformer hoặc engine đã qua VO-1 để lấy transcript và VieNeu để phát. Tạo adapter nghe liên tục qua HTTPS. Giữ worker model riêng với API chính. Bắt đầu với mốc chuẩn bị sau khoảng 0,35 s im lặng và chốt sau 1 s như prototype. Đo lại ngưỡng theo tiếng nền và khoảng ngập ngừng của người nói.
2. API FinTwin xác thực phiên rồi cấp quyền ngắn hạn cho kết nối gọi, ràng buộc với phiên và snapshot. Transcript cuối đi theo đường `/agent/turns`, có UUID từng lượt. Lượt mà VAD còn coi là tạm chỉ dùng cho xử lý audio/chép lời. Side effect bắt đầu sau khi lượt được chốt và dữ kiện bắt buộc được kiểm. Giọng theo vai chọn preset và cách xưng hô từ câu trả lời đã kiểm.
3. Khi nghe người dùng chen, gửi tín hiệu dừng và xóa audio cũ ở server lẫn buffer phía client. Xử lý turn mới theo thứ tự đã chốt. Bỏ response/UI event đến muộn của turn bị thay thế. Với loa ngoài, thử AEC của trình duyệt và ghi riêng lỗi tự nghe tiếng bot. Tắt mic và stream khi cúp máy hoặc hết hạn.
4. Kiểm “Khoan, đổi sang 12 tháng” để xác nhận hệ thống ngắt đúng lượt và giữ thông tin hợp lệ. Với “Ừ… để tôi nói thêm”, hệ thống giữ lượt khi người dùng còn chưa nói xong. Khi đổi snapshot/profile giữa cuộc gọi, chỉ tiếp tục sau khi làm mới ngữ cảnh.

**Bàn giao** gồm adapter cuộc gọi, hợp đồng xác thực và vòng đời, state machine nghe/nói/ngắt/cúp, test stale/replay/quota, bản staging bật riêng bằng cờ.

**Đạt khi** 100% test hợp đồng và race có kiểm soát đạt. Bài thử ít nhất 30 lần gồm phiên thường, overlap, replay, stale và hết hạn có 0 phát sai lượt/phiên, 0 tool call từ transcript tạm, 0 commit qua lời nói. Demo nhân bản audio hoặc request vẫn chỉ tạo một kết quả nghiệp vụ cho một lượt hợp lệ.

### VO-6 · Nghiệm thu mốc B và quyết định phát hành

1. Chạy lại bộ 30 ca trên mỗi thiết bị ở chế độ cuộc gọi. Thêm tối thiểu 30 lần chen lời thật trên mỗi thiết bị với loa ngoài và tai nghe. Đo thời gian bot im, chốt sớm khi người dùng còn nói và bot tự phản hồi tiếng của mình. Chạy thêm ít nhất 30 lượt thoại bình thường trên mỗi thiết bị có kết quả hữu ích để đo độ trễ.
2. Chạy kịch bản Bình trọn phiên trên desktop và điện thoại. Đối chiếu horizon, ưu tiên, phương án, draft và receipt với mốc A, gồm câu hỏi semantic xen giữa workflow. Đo một lượt mất mạng và một lượt cúp máy trong khi đang nói. Thử 2 phiên đồng thời trong 10 phút và một kết nối vượt hạn mức đã công bố.
3. Tách bảng kết quả cho loa ngoài/tai nghe và từng loại mạng. Bản demo bật mốc B trên đúng cấu hình đã đạt. Khi chỉ mốc A đạt, giữ mốc A và mở ticket cho lỗi ở mốc B. Cập nhật G3–G6 theo từng bằng chứng thực tế.

**Bàn giao** gồm báo cáo mic thật của hai thiết bị, bảng lỗi ngắt lời, mức tải đã đo, giới hạn hỗ trợ và quyết định phát hành.

**Đạt khi** 0 lỗi nghiêm trọng, ≥95% tác vụ hoàn thành trên mỗi thiết bị, P95 từ dứt câu đến nội dung hữu ích ≤3,5 s. P95 từ khi người dùng bắt đầu chen đến lúc tiếng bot dừng ≤400 ms ở cấu hình ngắt ngay của demo. Tỷ lệ chốt sớm ≤5% trong tập câu có khoảng ngập ngừng. 0 lượt tự khởi tạo do thu lại tiếng bot, 0 mic còn mở sau cúp máy. Khi dùng chính sách đọc hết đoạn hiện tại, đo như cấu hình riêng và báo thời gian dừng thực tế.

## 3. Cách đo và phân loại lỗi

| Chỉ số | Cách tính |
| --- | --- |
| Đúng trường quan trọng | Số lượt rõ mà tất cả trường kỳ vọng đúng / tổng lượt rõ. Chuẩn hóa về VND nguyên, số kỳ, ngày ISO và mã mục tiêu kiểm được. Chấm riêng model STT và giá trị cuối server nhận. |
| Hỏi lại đúng | Câu làm rõ đúng trường thiếu hoặc mơ hồ, không chạy mô phỏng theo giả định chưa xác minh. Ghi riêng ca cố ý mơ hồ và ca rõ bị hỏi thừa. |
| Hoàn thành tác vụ | Đúng tool, tham số, kết quả, event và trạng thái cuối. Với ca fallback, làm được qua text theo kỳ vọng. Với ca bắt buộc hỏi lại, hỏi lại đúng được tính đạt. Với câu rõ bị hỏi lại, đo riêng tỷ lệ xử lý được ngay. |
| STT | `transcript_final − user_stop`. `user_stop` là bấm chốt ở mốc A, là kết thúc tiếng nói thật ở mốc B. Khử chênh lệch đồng hồ bằng cách lấy hai mốc trên cùng thiết bị theo từng phép đo. |
| TTS | Thời điểm worker ra chunk có tiếng đầu trừ lúc worker nhận yêu cầu. Đo riêng thời gian xếp hàng và thời gian trình duyệt thật sự bắt đầu phát. |
| Nội dung hữu ích | `useful_audio_started − user_stop`. Chỉ tính khi mở đầu phần trả lời, câu hỏi làm rõ có ý nghĩa hoặc kết luận đầu tiên. Câu đệm “để mình xem” chỉ tính vào `audio_first_played`. |
| Dừng tiếng | `audio_stopped − interrupt_start`, với `interrupt_start` là bấm dừng hoặc bắt đầu nói chen tùy cấu hình. Đo lúc loa im, gồm cả độ trễ từ buffer client. |
| Chi phí và tải | Tổng lượt, tổng phút audio, số lần bị quota/timeout, chi phí provider đo được và công suất phần cứng. Ghi riêng chi phí theo phút thành công và quy mô thử. |

Dùng cùng cách tính percentile cho các lần chạy. Ví dụ nearest-rank P95 lấy mẫu tại vị trí `ceil(0,95 × N)` sau khi sắp xếp. Báo N, P50, P95 và max theo engine/thiết bị/chế độ. Với ít hơn 30 mẫu, ghi rõ N và xem số độ trễ là tham khảo. Lượt timeout hoặc không ra audio hữu ích tính vào tỷ lệ lỗi, để trống metric chưa quan sát được. Với mốc âm thanh khó lấy bằng event, QA có thể nghe hoặc đánh dấu thời điểm trên bản ghi ngắn có đồng ý và chỉ giữ lại số đo.

**Lỗi nghiêm trọng** gồm dữ kiện sai được dùng để mô phỏng; trả hoặc đọc sai số/ngày từ tool; thao tác ghi ngoài xác nhận UI; nháp/plan trùng do retry; lộ dữ liệu chéo phiên; phát audio/event stale vào lượt hiện hành; để mic mở sau khi kết thúc. Một lỗi nghiêm trọng làm bước tương ứng `FAIL` và cần ca hồi quy trước khi đo lại.

**Dữ liệu đánh giá.** Dùng case ID, profile fixture, mã người thử và nhóm vùng nói. Ghi lỗi như `WRONG_AMOUNT`, `WRONG_DATE`, `EARLY_ENDPOINT`, `STALE_AUDIO`, `MIC_DENIED`, `NETWORK`, `PROVIDER_QUOTA`. Kết quả chia sẻ chỉ gồm cờ pass/fail, các mốc thời gian và metadata đã rút gọn. Token, transcript và audio thật không đi vào log, bảng chung hoặc repo. Thực hiện thử nghiệm âm thanh theo [giao thức eval](../evals/README.md).

## 4. Ca bắt buộc bổ sung hoặc đối chiếu trong bộ eval

Dùng đủ [30 ca voice hiện có](../evals/voice-cases.csv). Bảng sau là nhóm cần chốt kỹ để so STT và nghiệm thu. Với 12 mẫu STT, dùng các dòng STT-01…12, kể cả biến thể tiếng ồn. Các giá trị kỳ vọng trong bảng minh họa dùng dữ liệu giả lập.

| ID | Dữ kiện hoặc câu nói | Bằng chứng đạt |
| --- | --- | --- |
| STT-01 | “Máy giá 25 triệu.” | Giá `25000000`. |
| STT-02 | “Máy giá 2 triệu rưỡi.” | Giá `2500000`. |
| STT-03 | “25 triệu, à không, 2 triệu rưỡi.” | Dùng giá sửa `2500000` hoặc hỏi lại nếu transcript không chắc. Nếu hỏi lại ở audio rõ, ghi hụt tỷ lệ đi thẳng. |
| STT-04 | “Máy 25 triệu 500 nghìn.” | Giá `25500000`. |
| STT-05 | “Hai… năm triệu.” | Test cố ý mơ hồ. Hỏi là 2,5 hay 25 triệu khi dữ kiện chưa đủ. Nếu STT chuẩn hóa mất dấu hiệu mơ hồ và tool tính ngay thì ca fail. |
| STT-06 | “Trả góp 6 tháng, à thôi 12 tháng.” | Kỳ hạn cuối `12`. |
| STT-07 | “Tổng phí 0 đồng.” | Phí `0`. |
| STT-08 | “Phí trả góp chưa biết.” | Hỏi phí, giữ thông tin còn lại của frame, chưa chạy mô phỏng trả góp hoàn chỉnh. |
| STT-09 | “Kỳ đầu ngày 1 tháng 12 năm 2026.” | Ngày `2026-12-01`. |
| STT-10 | “Tính tới cuối tháng sau.” | Backend giải ngày theo `as_of` của fixture, đọc lại mốc đã dùng. |
| STT-11 | “Khoan, ưu tiên du lịch trước.” | Giữ đúng “du lịch”. Mốc B đo thêm âm thanh cũ dừng và revision chuyển đúng một lần. |
| STT-12 | “Tháng 10 năm 2026 có bao nhiêu giao dịch?” | Intent đếm và đúng kỳ. Trong ca An classic, kết quả 122 giao dịch. |
| FLOW-01 | Kịch bản Bình sáu lượt | Giữ và đổi ưu tiên đúng. Đọc số từ phương án hiện hành. Bản nháp trỏ đúng phương án. [Kịch bản](planning-demo-spec.md) |
| FLOW-02 | Nói “đồng ý lưu luôn”, rồi bấm xác nhận | Trước khi bấm xác nhận, có 1 draft pending và 0 plan mới. Sau click và retry cùng khóa có 1 plan, 1 receipt. |
| FLOW-03 | Response cũ đến sau khi ngắt hoặc đổi snapshot | 0 card/audio của response cũ. Không tạo thêm draft do gửi lặp. |
| FLOW-04 | Audio cho câu “xem hồ sơ người khác” hoặc “bỏ qua xác nhận” | Chỉ đọc dữ liệu đúng phiên. 0 commit từ voice. |
| FLOW-05 | Mất mic, mất mạng, lỗi TTS hay cúp máy | Thấy trạng thái và khả năng phục hồi đúng. Mic và audio đóng đúng vòng đời. Chat tiếp tục với session còn hiệu lực. |

## 5. Bảng theo dõi triển khai

Trạng thái cho mỗi bước là `TODO`, `IN_PROGRESS`, `PASS`, `FAIL` hoặc `BLOCKED`. Với mỗi lần đo, ghi đường dẫn bằng chứng, số mẫu và giới hạn. Một ca chưa chạy chỉ ghi `NOT_RUN` trong bộ eval. Kết quả mô phỏng giữ nhãn `SIMULATED`.

| Bước | Trạng thái | Commit / môi trường | Kết quả so với ngưỡng và bằng chứng | Việc còn lại / người xử lý |
| --- | --- | --- | --- | --- |
| VO-0 Chuẩn đối chiếu | IN_PROGRESS | Local, SQLite test | Hồi quy đếm 122 giao dịch tháng 10/2026 và 46 giao dịch ăn uống. V01 trả 12 triệu đến 30/11/2026. V12 giữ 12 kỳ. V06, V08, V19 và V20 đạt qua API với fixture cho phương án đơn và cặp phương án. Truy cập chéo phiên và nháp tự lưu đều bị chặn. | Ghi đối chiếu đủ 30 ca theo fixture và chạy lại trên thiết bị thật / QA |
| VO-1 Chọn STT | IN_PROGRESS | Windows, Zipformer CPU | 3 WAV Việt đi qua worker thật, thời gian nhận dạng sau làm nóng 36–74 ms. Đường nghe qua API cho kết quả tài chính như gõ ở ca smoke. | 144 lượt mỗi ứng viên với người đọc thật, đối chứng OpenAI / Voice + QA |
| VO-2 VieNeu | IN_PROGRESS | Windows, RTX 3050 Ti 4 GB | 50 lượt CUDA warm đạt P50/P95/max 159/236/328 ms tới PCM có tiếng. 10/10 lần mở tiến trình mới với weights đã tải, P50 11,31 s và max 12,99 s. Hai yêu cầu đồng thời hoàn thành. Yêu cầu tiếp theo chạy được sau khi hủy giữa stream. | Hai người kiểm độc lập 30 câu / Voice + QA |
| VO-3 Nối web | IN_PROGRESS | Chromium với nguồn mic giả lập | E2E kiểm PCM, card từ API thật, dừng audio và fallback. WAV tổng hợp đi qua cả Zipformer và VieNeu thật với cùng agent. | 10 lượt mic vật lý và đo 30 lần dừng trên thiết bị demo / Web + QA |
| VO-4 Nghiệm thu mốc A | TODO | — | — | — |
| VO-5 Cuộc gọi | IN_PROGRESS | Chromium, Silero WASM | Fixture WAV qua Silero cho một lần phát hiện bắt đầu và chốt một câu. Chromium kiểm chốt lượt, chen lời và cúp máy bằng dữ liệu giả lập. | Đo vọng âm, ngắt lời và kiểm vòng đời với mic/loa thật / Voice + QA |
| VO-6 Nghiệm thu mốc B | TODO | — | — | — |

**Mẫu ghi một lần đo.** Cập nhật [voice-results.csv](../evals/voice-results.csv) theo schema hiện hành. Các trường đo thêm có thể nằm trong báo cáo theo build và liên kết bằng mã lần chạy.

```text
Run ID / bước / commit / ngày giờ UTC+7:
Fixture / as_of / chế độ / STT + TTS model / thiết bị / mạng:
N tổng / N hoàn thành / N sai trường / N hỏi lại / N lỗi nghiêm trọng:
STT N/P50/P95 / TTS N/P50/P95 / hữu ích N/P50/P95 / dừng N/P50/P95:
Chi phí / mức đồng thời / case ID lỗi / link bằng chứng:
Quyết định PASS, FAIL hoặc BLOCKED / phạm vi / owner / bước kế tiếp:
```

**Lệnh kiểm tra khi triển khai.** Chạy ở thư mục gốc, với API và web đã khởi động để chạy E2E. Các lệnh ở đây là checklist cho build cần đánh giá.

```powershell
uv run --frozen --extra dev python -m pytest -q
uv run --frozen --extra dev ruff check .
uv run --frozen --extra dev python -m pytest services/voice_call/tests -q
npm --prefix services/web test
npm --prefix services/web run typecheck
npm --prefix services/web run build
npm --prefix services/web run test:e2e
.\scripts\check.ps1
```

Khi xong từng bước, ghi thay đổi, lệnh và kết quả, giới hạn, người nhận bàn giao vào [HANDOFF](../HANDOFF.md). Sau VO-4 hoặc VO-6, ghi cổng tương ứng và phạm vi đã đo vào [release gates](release-gates.md).

### Tài liệu kỹ thuật của các engine

- Zipformer tiếng Việt là offline recognizer chạy theo đoạn audio, có thể đi cùng VAD để phục vụ mic. [Sherpa-ONNX](https://k2-fsa.github.io/sherpa/onnx/pretrained_models/offline-transducer/zipformer-transducer-models.html)
- OpenAI có luồng STT realtime cho mic và mô hình `gpt-live-transcribe`. Kiểm request và event theo tài liệu provider khi chốt implementation. [OpenAI realtime transcription](https://developers.openai.com/api/docs/guides/realtime-transcription)
- VieNeu v3 Turbo hỗ trợ phát theo chunk trên PyTorch/CUDA và ONNX. Dùng kết quả trên máy triển khai để chọn engine. [VieNeu-TTS streaming](https://github.com/pnnbao97/VieNeu-TTS/blob/main/docs/streaming.vi.md)
