# Cuộc gọi hội thoại 2 chiều theo vai (voice call)

> Trạng thái: **service độc lập, chưa nối vào API/web** (nhánh `feat/voice-call-duplex`). Mã nguồn ở [`services/voice_call/`](../services/voice_call/README.md). Không sửa file nào của `services/api` hay `services/web`.
> Cập nhật: 01/12/2026.

## 1. Tính năng

Persona (Mẹ chồng xéo sắc, Mẹ dạy chi tiêu, Quản gia, Thầy giảng, Văn mẫu) **chủ động gọi** cho người dùng và nói về chi tiêu tháng bằng số liệu thật. Người dùng đáp lại, cãi, đùa ngược hoặc chen ngang bất cứ lúc nào. Persona phản ứng ngay theo đúng vai.

Đây là cuộc gọi **chỉ đọc**: không tạo draft, không ghi DB. Hỏi đáp tài chính có ghi (mua sắm, hoạch định, xác nhận) vẫn đi qua `/agent/turns` và xác nhận bằng click UI, theo các invariant trong [AGENTS.md](../AGENTS.md).

## 2. Tư duy thiết kế

| Nguyên tắc | Cách làm |
|---|---|
| **Một prompt duy nhất, đủ ngắn** | Một system prompt cho cả cuộc gọi, khoảng 1.500 ký tự (khoảng 450 token), gồm luật giọng nói, vai và FACTS. Prefix này không đổi trong suốt cuộc gọi nên DeepSeek/OpenAI tự cache, TTFT thấp và rẻ. Mỗi lượt chỉ thêm câu người dùng cùng 0–2 ghi chú ngắn (bị chen ngang, đã mở lời bằng câu đệm, gia vị). |
| **Lời mở đầu soạn sẵn trước khi gọi** | `POST /voice-call/sessions` cho LLM viết lời mở đầu và TTS sinh sẵn audio (batch GPU, khoảng 2 s). Khi cuộc gọi bắt đầu, câu chào phát ngay và text đã có để hiện transcript. |
| **Số liệu do code tính, LLM chỉ diễn đạt** | `facts.py` tính FACTS tất định. Số tiền và ngày được đưa vào ở **dạng nói** ("18 triệu", "ngày 1 tháng 12") với khóa tiếng Việt. Thử nghiệm cho thấy LLM từng đọc 18.000.000 thành "1 triệu 800 nghìn", tự trừ sai 12 − 2 = 12 và đọc nguyên "safe to spend". |
| **Xử lý song song, âm thanh nối tiếp** | VAD, STT, LLM và TTS chạy song song. Câu trả lời được soạn trước khi người dùng nói xong. Đầu ra chỉ có **một hàng phát FIFO**, nên bot không bao giờ chồng tiếng và không bị cắt giữa chừng. |
| **Người dùng nói thêm giữa chừng** | Chính sách `graceful` (mặc định): câu bot **đang đọc được đọc hết**, các câu chưa đọc bị bỏ, LLM của lượt cũ bị hủy, rồi câu trả lời mới nối vào ngay sau. Lịch sử chỉ giữ phần thực sự đã nói, kèm dấu " —". Prompt yêu cầu "đáp NGAY câu của họ trước". Chính sách `hard` (im ngay) chỉ dùng khi có tai nghe hoặc AEC tốt. |
| **Lấp khoảng trễ khi cần** | Còn khoảng trống trước khi nội dung LLM sẵn sàng thì chèn **câu đệm 2–4 tiếng theo vai và ý định** ("Ối dào!", "Cãi à?", "Dạ, tra ngay."), audio sinh sẵn. Độ dài vừa với khoảng trống đo được. Nội dung đã sẵn thì bỏ câu đệm. |
| **Chắc người dùng đã nói xong** | Chốt lượt sau **1 s im lặng**. Từ mốc 0,35 s im lặng, hệ thống đã chép lời và soạn trước nhưng **giữ** chưa phát. Người dùng nói tiếp thì hủy bản soạn, ghép câu và soạn lại. Nhờ vậy chờ 1 s mà gần như không cộng thêm độ trễ. |
| **LLM theo contest: DeepSeek** | Dùng lại `FINTWIN_LLM_PROVIDER`, `FINTWIN_LLM_BASE_URL`, `FINTWIN_LLM_MODEL` (`deepseek-chat`, không suy luận) và `FINTWIN_DEEPSEEK_API_KEY`. `FINTWIN_VOICE_LLM_*` ghi đè riêng cho giọng nói nếu cần model nhanh hơn. OpenAI là phương án dự phòng. |

## 3. Pipeline và model

```
mic 16 kHz ─► lọc ù <100 Hz ─► Silero VAD (CPU) ─► Zipformer-vi int8 (CPU, ~45 ms/câu)
                                  │ im 0,35 s: soạn trước (GIỮ) · im 1 s: chốt lượt
                                  ▼
             1 system prompt (luật + vai + FACTS dạng nói) + lịch sử ─► DeepSeek stream
                                  │ SentenceChunker: câu đầu nhả ở dấu phẩy, câu ≤ ~90 ký tự
                                  ▼
             VieNeu-TTS v3 Turbo (GPU, chunk đầu ~120 ms) ─► hàng phát FIFO duy nhất ─► loa/WebSocket
```

| Tầng | Lựa chọn | Lý do và số đo trên máy dev (i5-11400H, RTX 3050 Laptop 4 GB) |
|---|---|---|
| VAD | Silero (sherpa-onnx), thêm 300 ms đệm đầu câu | Dưới 1 ms/khung. Đệm đầu câu sửa lỗi mất âm tiết đầu khi chen ngang ("khoan" bị nghe thành "vàng") |
| STT | `sherpa-onnx-zipformer-vi-int8-2025-04-20` (Apache-2.0) trên **CPU** | p50 43–48 ms cho câu 2 s, WER 1,6% trên giọng tổng hợp sạch. Whisper large-v3-turbo trên GPU mất 427 ms |
| LLM | DeepSeek `deepseek-chat` | Text router đo 0,5–1,2 s/lượt (HANDOFF 01/12). Chưa đo TTFT streaming của cuộc gọi vì chưa có key trên máy dev. OpenAI cho đối chứng: `gpt-5.4-nano` 609–668 ms, `gpt-5.4-mini` 800–877 ms (p50) |
| TTS | VieNeu-TTS v3 Turbo, 25 giọng preset, Apache-2.0 | GPU: chunk đầu khoảng 115 ms, VRAM khoảng 1,5 GB. CPU int8 (cần AVX-VNNI): 230–350 ms |
| Đặt phần cứng | **GPU chỉ chạy TTS, STT chạy CPU, LLM gọi cloud** | Cho STT (Whisper) chạy chung GPU thì TTS chunk đầu tăng từ 114 lên 963 ms và chậm hơn thời gian thực (RTF 3,66). STT trên CPU chỉ làm TTS chậm thêm khoảng 40 ms |

## 4. Số đo end-to-end

Chạy bằng `python -m voice_call.sim --n 3`: 3 cuộc gọi, 9 lượt, model thật. "Người dùng" là giọng tổng hợp bơm vào mic theo thời gian thực, 60% lượt chen ngang. LLM tạm dùng OpenAI `gpt-5.4-mini` vì chưa có key DeepSeek trên máy đo.

| Chỉ số | P50 | P95 |
|---|---|---|
| Soạn sẵn lời mở đầu (trước khi gọi) | 1,9–2,5 s | |
| Chờ im lặng để chốt lượt | 993 ms | 1088 ms |
| STT | 48 ms | 70 ms |
| LLM token đầu | 957 ms | 1459 ms |
| TTS chunk đầu | 127 ms | 606 ms (chờ đọc hết câu đang đọc khi bị chen) |
| **Người dùng dứt câu → nghe tiếng đầu** | **1008 ms** | 2819 ms |
| **Người dùng dứt câu → nghe nội dung** | **1864 ms** | 2991 ms |

- 1 s đầu là thời gian chờ im lặng theo yêu cầu. Phần chạy sau đó chủ yếu là TTFT của LLM.
- P95 cao ở các lượt chen ngang, vì bot đọc hết câu đang đọc trước khi trả lời. Câu được giới hạn khoảng 90 ký tự để khoảng chờ này ngắn: p95 nghe tiếng đầu giảm từ 5,4 s xuống 2,8 s.
- **Còn mở**: đo lại bằng DeepSeek, đo bằng người thật qua micro (giọng Bắc, Trung, Nam) và đo trên thiết bị thứ hai qua HTTPS.

## 5. API (service độc lập, cổng gợi ý 8020)

| Phương thức | Đường dẫn | Mô tả |
|---|---|---|
| GET | `/voice-call/health` | Engine TTS, provider/model LLM, số phiên |
| GET | `/voice-call/personas` | Danh sách vai và câu chào |
| POST | `/voice-call/sessions` | `{persona, profile_id, do_cay}` → `{session_id, opening_text, voice, sample_rate, mic_sample_rate, audio_format}`. Lời mở đầu đã được soạn sẵn cả text lẫn audio |
| DELETE | `/voice-call/sessions/{id}` | Cúp máy |
| WS | `/voice-call/sessions/{id}/stream` | Client gửi binary PCM16LE mono 16 kHz (mic, bật `echoCancellation`) hoặc JSON `{"type":"user_text"}` / `{"type":"hangup"}`. Server gửi binary PCM16LE mono `sample_rate` (24 kHz), **phát nối tiếp theo thứ tự nhận**, cùng JSON sự kiện `assistant.text`, `transcript.final`, `turn.started`, `turn.interrupted`, `transcript.ignored`, `metrics`, `error` |

Phiên đã tạo mà không kết nối WebSocket trong 120 s sẽ bị hủy (`session_ttl_s`), mỗi phiên chỉ nhận một kết nối. Tin nhắn audio lớn hơn 64 KB, text lớn hơn 4 KB hoặc JSON hỏng bị bỏ qua.

Tên sự kiện `turn.started`, `turn.interrupted` và `transcript.final` khớp `NormalizedVoiceEventType` trong `services/web/src/voice/providerAdapter.ts`.

## 6. Cô lập và cách nối sau này

**Hiện tại**:
- Toàn bộ nằm trong `services/voice_call/` với `pyproject.toml` riêng. VieNeu, torch và sherpa-onnx không vào `uv.lock` hay image của API.
- Test của service chạy trong môi trường gốc bằng thành phần giả, không cần GPU, model hay key.
- Facts lấy qua `SeedFactsProvider`: chỉ đọc catalog seed demo của `fintwin`, không ghi `__pycache__` vào `services/api`.

**Các bước nối** (mỗi bước nhỏ, đề xuất qua `api-contract.md` trước):
1. **Xác thực**: service kiểm bearer của API chính (hoặc API cấp token ngắn hạn cho cuộc gọi), không nhận `profile_id` từ client.
2. **Facts theo phiên**: thêm `ApiFactsProvider` gọi typed read tools (`metric.query`, `profile.read`, `forecast.monthly_ledger`) theo session/snapshot. Giao diện `FactsProvider.facts()` giữ nguyên.
3. **Mount**: chạy như container riêng có GPU (khuyên dùng, giữ image API nhẹ), hoặc `app.include_router(build_router(...))`.
4. **Web**: viết thêm một adapter cho chế độ gọi. Mic dùng `getUserMedia({audio: {echoCancellation: true}})` rồi qua AudioWorklet thành PCM16 16 kHz gửi WS. Loa phát các khối PCM nối tiếp. Transcript hiện từ sự kiện. Không đổi `/agent/turns` và reducer hiện có.
5. **Eval**: ghi `evals/voice-results.csv` khi có số đo người thật và thiết bị thật.

## 7. Ranh giới

- Không log audio, transcript, prompt, response hay key. Event `metrics` chỉ chứa thời gian.
- Key LLM chỉ ở server.
- Persona chỉ trêu hành vi chi tiêu, không dùng định kiến vùng miền, quốc gia hay dân tộc. Ý "nghĩ đến người khác" được làm bằng quy đổi có nguồn: 10.000 đ/suất ăn bán trú vùng cao (`facts.GIVING_UNIT`, `verified=False`). **Phải xác minh đơn giá và kênh quyên góp trước khi demo.**
- Không clone giọng người thật khi chưa có đồng ý. Vai "Văn mẫu" dùng giọng preset.
- Loa ngoài không có AEC sẽ thu lại giọng bot. Đã có bộ lọc vọng âm theo nội dung (`_is_echo`), chỉ áp dụng khi bot đang phát hoặc vừa dứt lời dưới 1,2 s, để người dùng nhắc lại lời bot vẫn được nhận. Trên web dùng `echoCancellation` của trình duyệt. Demo nên dùng tai nghe.
- LLM lỗi khi soạn lời mở đầu thì cuộc gọi vẫn mở bằng câu chào có sẵn của vai.
