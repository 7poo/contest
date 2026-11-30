# Báo cáo nhanh: chọn phương án xử lý voice (2026-11-30)

Viết cho: chủ dự án và các bạn trong nhóm, không cần biết về xử lý tiếng nói. Mọi con số lấy từ [nhật ký quyết định D1–D13](../evals/asr_bench/DECISIONS.md) và [danh sách các lần đo](../evals/asr_bench/results/INDEX.md). Máy đo: laptop Ryzen 5 4500U, chỉ dùng CPU.

## 1. Mục tiêu

FinTwin Live cần một **cuộc trò chuyện bằng giọng nói**, không chỉ đổi giọng nói thành chữ. Người dùng nói, trợ lý hỏi lại khi chưa rõ, gọi các công cụ tài chính trên server, rồi trả lời bằng giọng nói.

Tiêu chí chọn:

| Tiêu chí | Nghĩa là |
|---|---|
| Tiếng Việt tốt | Nghe đúng câu, **trên hết là nghe đúng số tiền** |
| Nhẹ | Chạy được trên CPU, không cần GPU |
| Ổn định | Không bịa chữ khi im lặng, chịu được nhiễu vừa phải |
| License ổn | Được phép dùng cho dự án, kể cả thương mại |

## 2. Nhận dạng giọng nói (STT): chọn gì và vì sao

**Đã chọn:** Zipformer tiếng Việt bản int8 (phát hành 2025-04-20, Apache-2.0, 74 MB), chạy qua sherpa-onnx, đặt sau **Silero VAD** (MIT). VAD là bộ lọc "có người đang nói không": im lặng thì không gọi STT. Xem [D1, D2](../evals/asr_bench/DECISIONS.md).

So sánh chính (WER là tỉ lệ từ sai, càng thấp càng tốt; "bộ tài chính" là 160 câu tổng hợp bằng TTS):

| Engine | License | WER tiếng Việt chung (sạch) | WER bộ tài chính | Đúng số tiền (giọng sạch) | Bịa chữ khi im lặng | Thời gian lệnh ngắn (P95) |
|---|---|---|---|---|---|---|
| **Zipformer-vi int8 (chọn)** | Apache-2.0 | 7,7% | **21,8%** | 96% | 100% → **0% nhờ VAD** | 167 ms |
| Zipformer-vi 30M | **cấm thương mại** | 6,9% | 26,2% | 96% | 0% | 146 ms |
| Moonshine-base-vi | **cấm thương mại** | 9,0% | 29,8% | 81% | 75% | 278 ms |
| PhoWhisper-small | BSD-3 | 10,0% | 31,2% | 85% | 100% | 2490 ms |
| PhoWhisper-base | BSD-3 | 14,4% | 34,4% | 85% | 100% | 975 ms |

Đã bỏ và lý do:

- **PhoWhisper:** kém chính xác hơn và chậm hơn khoảng 15 lần (gần 2,5 s cho một câu ngắn), nặng 464 MB, bịa cả câu khi im lặng.
- **Model cấm thương mại** (Zipformer 30M, Moonshine): license không cho phép, dù bản 30M nhỉnh hơn một chút trên tiếng Việt chung.
- **Khử nhiễu GTCRN và DPDFNet:** làm kết quả *tệ hơn*. Với tiếng người nói chen to, số câu đúng số tiền giảm từ 28 xuống 21 (GTCRN) và xuống 10 (DPDFNet) trên 104 câu ([D13](../evals/asr_bench/DECISIONS.md)).
- **Bỏ phiếu đa số** giữa nhiều lần giải mã: chỉ thay đổi ±1 câu, không có lợi.
- **Beam search** (và "hotwords" tài chính): cải thiện nhỏ, nằm trong sai số đo; hotwords còn làm giọng sạch tụt một câu. Giữ cách giải mã đơn giản (greedy).

Lớp an toàn quanh STT (cập nhật theo [D14](../evals/asr_bench/DECISIONS.md)): câu nghe được giờ là **một lượt hội thoại** chứ không còn điền vào ô nhập. Trợ lý **hỏi lại bằng lời** khi số tiền mơ hồ, thiếu đơn vị ("nghìn hay triệu?", [D10](../evals/asr_bench/DECISIONS.md)), hoặc khi lần giải mã lại nghe ra số khác ("15 hay 25 triệu?"). Mỗi câu trả lời đều **đọc lại số tiền đã dùng**, và không có gì được lưu nếu người dùng chưa bấm Xác nhận.

## 3. Cách tránh "học thuộc đề"

Rủi ro: sửa code cho khớp đúng các câu thử, rồi gặp câu mới lại sai. Nhóm đã tách dữ liệu ([D13](../evals/asr_bench/DECISIONS.md)):

- **Bộ dev** (520 lần nhận dạng): chỉ dùng để thiết kế cách sửa.
- **Bộ held-out:** câu và số tiền **sinh ngẫu nhiên** bằng một bộ sinh độc lập, giọng mới, nhiễu mới (người thật nói chen, vang, ngắt quãng, nói nhanh). Seed 9000 dùng để chọn cách; **seed 31337 chỉ chạy một lần** với code cuối.
- Parser số tiền được thử thêm 40.000 câu sinh ngẫu nhiên: 0 sai, 0 hỏi thừa.

Chỉ số chính là **"sai im lặng"**: số tiền sai mà hệ thống không hỏi lại. Kết quả trên held-out cuối (240 câu, [báo cáo](../evals/asr_bench/results/holdout-20261130-171645.md)):

| Phiên bản | Sai im lặng |
|---|---|
| Trước khi sửa | 103 câu (42,9%) |
| + đọc lại từ bị lệch dấu thanh | 86 câu (35,8%) |
| + giải mã lại ở tốc độ ×0,9 và ×1,1 rồi so số tiền | **79 câu (32,9%)** |

Cái giá: hỏi thừa 9,4% (chỉ là một dòng nhắc, không chặn gì), thời gian xử lý trung vị tăng từ 111 lên 237 ms. Bộ kịch bản qua API thật đạt **56/56**. Với giọng người thật (FLEURS), WER khi sạch là 8,7%, qua điện thoại 8 kHz là 11,4%.

**Giới hạn cần nói rõ:**

- Phần lớn audio thử là **giọng TTS tổng hợp**, không phải người thật đọc số tiền. Mức 32,9% còn cao một phần do vài giọng TTS chất lượng rất thấp.
- Khi có người khác nói to ngang người dùng (babble SNR 0), hệ thống **vẫn có lúc nghe 25 triệu thành 15 triệu mà không báo** (1/3 lần thử).
- Cần thu **giọng người thật** (lý tưởng ≥ 3 người, khác vùng miền) để có bằng chứng cuối ([D6](../evals/asr_bench/DECISIONS.md)).

## 4. Lớp hội thoại

> Đã chạy được end-to-end. Số đo nằm ở [D14](../evals/asr_bench/DECISIONS.md).

- **Endpoint mới `POST /agent/turns`.** Một bộ lập kế hoạch tiếng Việt dựa trên luật (không dùng LLM, không cần API key, vì `OPENAI_API_KEY` đang trống) hiểu ý định và **hỏi lại** khi:
  - số tiền không rõ ("2,5 hay 25 triệu?");
  - thiếu đơn vị;
  - thiếu kỳ hạn trả góp, phí, hoặc ngày trả đầu tiên. Nó **không bao giờ tự bịa phí**.
- **Chỉ gọi công cụ trong danh sách cho phép:** summary, simulate, compare, optimize-goals, create-draft, list-plans. **Không có công cụ xác nhận**; việc lưu chỉ xảy ra khi người dùng bấm trên màn hình.
- **Nhớ ngữ cảnh theo phiên:** hiểu "phương án vừa rồi", tự sửa ("à không …"), và bỏ dữ liệu cũ khi hồ sơ đã thay đổi.
- **Thay được về sau:** một planner LLM hoặc GPT-Live/Gemini Live có thể thay vào sau cùng một interface. Đây là lựa chọn của chủ dự án: *làm local trước, LLM sau* (kiến trúc realtime ở [architecture §6](architecture.md) và [release-plan-ai](release-plan-ai.md) vẫn giữ).
- **Trả lời bằng giọng nói:** `POST /agent/speak` dùng giọng Piper `vi_VN-vais1000-medium` (dữ liệu CC-BY-4.0). Nhanh: khoảng 0,15 s để tạo 2,5 s audio, sau 0,6 s tải model.

Vấn đề license của phần đọc:

| Lựa chọn | Tình trạng |
|---|---|
| Gói `piper-tts` | GPL-3.0-or-later → **không đưa vào dependency của dự án**, chỉ thêm khi chạy local. Không có gói này thì dùng giọng của trình duyệt, hoặc chỉ hiện chữ |
| sherpa-onnx 2.x | Không chạy được giọng Piper này vì đã bỏ bộ phiên âm espeak |
| espeak-ng | Cũng là GPL |
| MMS-TTS tiếng Việt | Cấm thương mại |

Lưu ý: máy Windows dùng để phát triển **không có giọng tiếng Việt của hệ thống**, nên Chrome không tự đọc được tiếng Việt nếu không có TTS phía server.

**Kiểm thử:** 33 bài thử hội thoại và an toàn qua API thật, cộng các bài thử câu **sinh ngẫu nhiên** (số tiền, kỳ hạn, ngày viết bằng chữ hoặc chữ số, đảo thứ tự vế câu, câu tự sửa, gõ không dấu). Các bài sinh ngẫu nhiên đã tìm ra **hơn 10 lỗi thật** mà các bài viết tay bỏ sót.

**Đo cả vòng bằng âm thanh** (giọng TTS → STT → hội thoại; 6 hội thoại, 17 lượt; [kết quả](../evals/asr_bench/results/conversation-20261130-210449.md)):

| Đường vào | Lượt đúng | Sai im lặng (trên 17 lượt) |
|---|---|---|
| Gõ chữ | 100% | 0 |
| Giọng vais1000 (sạch / người nói chen / vang) | 76% / 94% / 82% | 0 / 0 / 2 |
| Giọng vivos30, chất lượng thấp (sạch / chen / vang) | 59% / 65% / 59% | 1 / 1 / 0 |

Phần hiểu câu và gọi tool đúng 100% khi gõ chữ, nên gần như toàn bộ chỗ hụt là do **nghe sai** ("hai năm triệu" thành "hàng năm triệu"). Bộ hội thoại này đã được dùng để tìm 3 lỗi, nên con số chỉ để tham khảo: mỗi điều kiện chỉ có 17 lượt, và script đo không trả lời câu hỏi lại của trợ lý. Giọng TTS cũng thay đổi giữa các lần chạy.

## 5. Việc cần chủ dự án quyết

| # | Câu hỏi | Bối cảnh |
|---|---|---|
| 1 | Giữ bật mặc định kiểm tra số tiền bằng giải mã lại? | Tốn khoảng 120 ms, giảm sai im lặng 35,8% → 32,9%, hỏi thừa 9,4%. Với giọng sạch nhất không bắt thêm lỗi nào. Tắt bằng `FINTWIN_VOICE_AMOUNT_CHECK=0` |
| 2 | Chấp nhận `piper-tts` (GPL) chỉ cho chạy local/demo, hay chờ giọng của provider? | Hiện chỉ thêm lúc chạy, không nằm trong dependency |
| 3 | Cấp API key cho hướng LLM / realtime? | Cần để thay planner luật bằng LLM hoặc GPT-Live/Gemini Live |
| 4 | Thu âm giọng người thật để đánh giá? | Khoảng 5 phút/người với `bench.py record` ([README](../evals/asr_bench/README.md)); là bằng chứng cuối cho câu hỏi 1 |
