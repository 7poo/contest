# Nhật ký quyết định — xử lý voice đầu vào tiếng Việt (2026-11-30)

Viết cho: chủ dự án đọc lại sau phiên làm việc tự động qua đêm. Mỗi quyết định ghi **đã chọn gì · vì sao · bằng chứng · cách đảo ngược**. Quyết định đánh dấu **[TẠM]** là tự quyết theo yêu cầu "quyết định quan trọng tạm thời tự quyết" — cần bạn duyệt.

Tiêu chí bạn đặt ra: **xử lý tiếng Việt tốt, nhẹ, ổn định.**

> Số liệu: xem mục "Kết quả đo" (điền từ `results/<run>/report.md`). Máy đo: AMD Ryzen 5 4500U (6 nhân), 7,4 GB RAM, Windows 11, chỉ CPU.

---

## D1 — Engine STT chính: `sherpa-onnx` + `zipformer-vi-int8-2025-04-20` **[TẠM]**

- **Chọn:** Zipformer transducer tiếng Việt (~70k giờ pseudo-label, repo gốc `zzasdf/viet_iter3_pseudo_label`), bản int8 74 MB, chạy bằng `sherpa-onnx` trên CPU.
- **Vì sao:** trong các engine **được phép dùng thương mại**, đây là engine tốt nhất ở mọi chỉ số:
  - **Chính xác:**
    - WER FLEURS 7,7% (sạch) và 8,5% (có nhiễu SNR 10).
    - Trên giọng TTS sạch (vais1000), đoán đúng số tiền 96%.
  - **Nhanh:** RTF 0,03. Lệnh ngắn có P95 khoảng 170 ms.
  - **Nhẹ:** nặng 74 MB.
  - **So với PhoWhisper-small:** WER 10,0%, P95 khoảng 2,5 s, chậm hơn khoảng 15 lần.
  - **So với model 30M (cấm thương mại):** chỉ thua khoảng 0,8 điểm WER trên FLEURS. Trên bộ tài chính thì lại tốt hơn: WER 21,8% so với 26,2%, đúng số tiền 66% so với 56%.
  - **Điểm yếu duy nhất:** bịa chữ "Ừ" khi không có tiếng nói. Pipeline xử lý điểm này bằng VAD (D2).
- **Không chọn:**
  - `zipformer-vi-30M-int8` (32 MB, nhỏ nhất): license gốc **CC-BY-NC-ND-4.0 — cấm thương mại**. Lưu ý: trong lúc nghiên cứu, mình từng ghi nhầm là Apache-2.0; đã kiểm tra lại trên Hugging Face (`hynt/Zipformer-30M-RNNT-6000h`) và sửa.
  - `moonshine-base-vi`: Moonshine Community License — **phi thương mại**.
  - PhoWhisper (base/small, qua faster-whisper):
    - **Kém chính xác hơn:** WER FLEURS 10,0% (small) và 14,4% (base).
    - **Chậm hơn khoảng 15 lần trên CPU:** P95 khoảng 2,5 s cho một lệnh ngắn, vì Whisper luôn xử lý cửa sổ 30 s.
    - **Nặng hơn:** 464 MB.
    - **Bịa câu khi im lặng:** 100% clip không có tiếng nói ra chữ. Bật VAD built-in thì xuống 0%, nhưng độ trễ không giảm.
  - Whisper-small gốc: chỉ làm mốc; tiếng Việt kém.
- **Đảo ngược:** đổi `FINTWIN_STT_MODEL` (thư mục model trong `FINTWIN_VOICE_MODEL_DIR`) sang một sherpa transducer khác; interface `SpeechRecognizer` trong `services/api/fintwin/voice/stt.py` cho phép thêm engine khác mà không đụng route.

## D2 — Luôn chạy VAD trước STT; im lặng thì không gọi STT

- **Chọn:** Silero VAD (MIT, 628 KB) chạy qua sherpa-onnx.
  - Dưới 0,15 s tiếng nói: trả `speech_detected=false` và **không gọi STT**.
  - Có tiếng nói: cắt audio theo một khoảng liền từ đầu đến cuối vùng nói, chừa thêm 0,25 s ở mỗi đầu.
- **Fail closed:** thiếu `silero_vad.onnx` thì route trả 503. Energy VAD chỉ được dùng khi đặt `FINTWIN_VOICE_VAD=energy`, vì đo được nó hỏng khi có nhiễu (xem mục "Tối ưu đã thử"). Ban đầu mình để energy VAD làm fallback âm thầm; sau khi đo thì đã bỏ.
- **VAD nhìn bản audio đã chuẩn hoá biên độ** (tối đa +40 dB). STT vẫn nhận audio gốc.
  - Lỗi benchmark phát hiện: Silero bỏ sót đầu câu khi giọng nhỏ (FLEURS có clip chỉ ở -56 dBFS).
  - Ví dụ: câu "tôi mua điện thoại hai mươi lăm triệu ngay được không" bị nói nhỏ đi 45 dB chỉ còn nhận ra "ngay được không".
  - Có test hồi quy: `tests/test_voice_engine.py::test_quiet_speech_keeps_its_first_words`. Mình đã kiểm tra test này fail khi không có bản sửa.
- **Vì sao:** model chạy trần **ra chữ trên 100% clip không có tiếng nói** (Zipformer ra "Ừ"; PhoWhisper bịa cả câu "một ngày qua tôi đang tham gia..."). Với pipeline có Silero: **0%**. Cắt audio còn giảm thời gian xử lý.
- **Bằng chứng:** engine `fintwin-pipeline-silero` trong benchmark (chạy đúng code của `POST /voice/transcribe`).

## D3 — STT chạy phía server, browser gửi WAV PCM16 16 kHz **[TẠM]**

- **Chọn:** route mới `POST /voice/transcribe` (bearer, rate limit theo session, ≤30 s, ≤6 MB). Browser thu bằng `getUserMedia` (bật echo cancellation / noise suppression / AGC), tự downsample + mã hoá WAV (`services/web/src/voice/wav.ts`).
- **Vì sao:** server không cần ffmpeg/codec; giới hạn kích thước/thời lượng chính xác; một chỗ kiểm soát model và quyền riêng tư. Không mâu thuẫn kiến trúc GPT-Live/Gemini Live: đây là **đường dự phòng / text fallback**, không thay `/realtime/session`.
- **Không chọn:** STT trong browser (WASM) — tải model 75 MB về mỗi máy, chậm trên điện thoại yếu; có thể xem lại sau vì sherpa-onnx có bản WASM.
- **Đảo ngược:** route độc lập, có thể tắt bằng không cài extra `voice` (→ 503).

## D4 — Transcript chỉ **điền vào ô nhập**, người dùng bấm Gửi

- **Vì sao:** AGENTS.md coi transcript là input không tin cậy; STT có thể nghe sai số tiền ("ba củ" → "bà cụ"). Người dùng thấy câu trước khi nó thành câu hỏi. Server trả `amount_ambiguous` khi câu kiểu "hai năm triệu" và UI nhắc sửa cho rõ.
- **Đảo ngược:** `InputBar.tsx` — nếu muốn auto-send khi `needs_clarification` rỗng.

## D5 — Một parser tiếng Việt dùng chung cho production và benchmark

- `services/api/fintwin/voice/vi_text.py`: chuẩn hoá WER (NFC, chữ thường, dấu kiểu cũ "hóa", chữ số → chữ, "lăm/mốt/tư/ngàn/lẻ") và trích số tiền nói ("hai lăm triệu", "bốn triệu rưỡi", "hai triệu tư", "ba củ", "năm trăm k/ca", "2,5 triệu", "25.500.000 đồng"). 71 unit test.
- Sửa trong lúc đo (do benchmark phát hiện): chấp nhận "hai **mười** lăm" (STT bỏ dấu) = 25; "năm trăm **ca**" (cách đọc chữ k) = 500.000, nhưng "làm hai ca" không phải tiền.
- Số tiền vẫn chỉ là *ứng viên*; tool tài chính vẫn validate bằng Pydantic `strict=True`.

## D6 — Dữ liệu đo **[TẠM]**

- FLEURS vi_vn test, 200 câu (CC-BY-4.0, seed 0): tiếng Việt tổng quát.
- Bộ tài chính 40 câu × 4 giọng TTS piper = 160 câu **tổng hợp** (chưa có giọng thật — bạn đang ngủ). Phát hiện: giọng `vais1000` (medium) sạch; 3 giọng low/x_low làm WER tăng mạnh do chất lượng TTS chứ không do STT → báo cáo tách theo giọng, dùng `vais1000` làm tín hiệu chính.
- **Cần bạn làm:** `uv run --script bench.py record --speaker <tên>` (40 câu, ~5 phút/người, lý tưởng ≥3 người khác vùng miền) rồi `run` lại — đó mới là bằng chứng cuối.
- Không dùng Bud500/VIVOS: license phi thương mại / không tải tự động được.

## D7 — Extra `voice` tuỳ chọn; Docker image chưa bật voice **[TẠM]**

- `pyproject.toml` thêm `voice = ["sherpa-onnx>=2.0,<3"]`, `uv.lock` tạo lại bằng `uv lock` (+sherpa-onnx 2.0.3). CI (`--extra dev`) không đổi; test cần model tự skip.
- Docker image hiện **không** cài extra/model → route trả 503. Bật trong Docker cần: `uv sync --extra voice` ở stage build + mount `models/voice` + `FINTWIN_VOICE_MODEL_DIR`. Để lại cho role Backend/QA quyết (ảnh hưởng kích thước image ~+60 MB).
- `services/web/nginx.conf`: thêm `client_max_body_size 6m` (mặc định nginx 1 MB, sát mức 28 s WAV ≈ 0,9 MB).

---

## Kết quả đo

Run `results/20261130-011654/report.md` (chi tiết theo bộ, điều kiện, giọng; khoảng tin cậy 95% bootstrap). CPU 4 thread, greedy.

| Engine | License | WER FLEURS sạch / SNR10 | WER finance (4 giọng) | Đúng số tiền (vais1000) | Bịa khi im lặng | P95 lệnh ngắn | RAM đỉnh* | Disk |
|---|---|---|---|---|---|---|---|---|
| zipformer-vi-30m-int8 | **NC** | 6,9% / 7,8% | 26,2% | 96% | 0% | 146 ms | 956 MB | 32 MB |
| **zipformer-vi-int8** (chọn) | Apache-2.0 | 7,7% / 8,5% | **21,8%** | 96% | 100% → 0% với VAD | 167 ms | 1009 MB | 74 MB |
| moonshine-base-vi-q | **NC** | 9,0% / 14,7% | 29,8% | 81% | 75% | 278 ms | 574 MB | 135 MB |
| phowhisper-small-int8-vad | BSD-3 | 9,5% / 13,7% | 30,6% | 89% | 0% | 2538 ms | 699 MB | 464 MB |
| phowhisper-small-int8 | BSD-3 | 10,0% / 14,0% | 31,2% | 85% | 100% | 2490 ms | 699 MB | 464 MB |
| phowhisper-base-int8 | BSD-3 | 14,4% / 20,1% | 34,4% | 85% | 100% | 975 ms | 354 MB | 278 MB |
| whisper-small-int8 (mốc) | MIT | 22,5% / 31,2% | 35,3% | 48% | 75% | 2376 ms | 699 MB | 464 MB |

\* RAM đỉnh của **worker benchmark**: cả process, bao gồm việc decode file FLEURS dài 20–30 s. Recognizer production đo riêng chỉ dùng khoảng 184 MB sau khi load, khoảng 210–230 MB với câu ngắn và khoảng 440 MB với câu 28 s.

Đọc kết quả:
- **Bộ tài chính:** 3 giọng TTS chất lượng thấp đẩy WER lên 25–35% cho mọi engine, nhưng thứ hạng các engine không đổi giữa các giọng.
- **Trên vais1000** (giọng sạch nhất):
  - zipformer-vi-int8 có WER 5,9% và đúng số tiền 26/27 câu.
  - Câu sai còn lại là "ba củ" bị nhận thành "bà cụ". Đây là lỗi thật của model. Mình không hack parser để che lỗi này.
- **Mức nhiễu:** white noise SNR 10 làm Zipformer giảm ít (+0,8 điểm). Moonshine và Whisper giảm mạnh (+4–9 điểm).

## Tối ưu đã thử

Các run dùng: `results/20261130-032055` (beam/hotwords), `results/20261130-034333` (pipeline sau khi sửa), `results/20261130-0332*`–`0333*` (số thread).

| Thử nghiệm | WER FLEURS sạch | WER finance | Đúng số tiền (tất cả / vais1000) | P95 lệnh ngắn | Kết luận |
|---|---|---|---|---|---|
| greedy (mặc định) | 7,7% | 21,8% | 66% / 96% | 187 ms | **giữ** |
| beam search 4 đường | 7,8% | 20,5% | 69% / 96% | 193 ms | cải thiện nhỏ, nằm trong khoảng tin cậy; chưa đổi |
| beam 4 + hotwords tài chính (score 1,5) | 7,9% | 20,2% | 69% / 93% | 195 ms | như trên; vais1000 còn tụt một câu; chưa đổi |
| pipeline Silero (route thật), trước khi sửa | 8,2%† | 21,6% | 66% / 96% | 184 ms | lỗi mất đầu câu nói nhỏ, xem D2 |
| **pipeline Silero, sau khi sửa** | **7,7%†** (model trần: 7,6%†) | 21,8% | 66% / 96% | 177 ms | **đang dùng** |
| pipeline energy VAD | 14,8% | 22,7%; **50,6% ở SNR 10** (8% câu ra rỗng) | 65% / 96%; **35%** ở SNR 10 | 159 ms | chỉ bật khi đặt rõ (D2) |

† Tính trên 197/200 clip FLEURS. 3 clip dài hơn 30 s bị route từ chối đúng thiết kế (UI tự dừng ở 28 s); báo cáo đầy đủ tính 3 clip này là rỗng nên ra 10,4%.

- **Số thread** (pipeline, finance sạch, P95): 1 thread 184 ms, 2 thread 150 ms, 4 thread 175 ms. Mặc định `FINTWIN_STT_THREADS=2` được **giữ**; dùng 4 thread không nhanh hơn với câu ngắn.
- **Bịa chữ khi không có tiếng nói:** cả hai pipeline đều 0%, so với 100% khi chạy model trần.
- **Beam/hotwords chưa bật vì:**
  - Mức cải thiện (khoảng 1,5 điểm WER và 3 điểm đúng số tiền) nằm trong khoảng tin cậy 95%.
  - Dữ liệu là TTS tổng hợp.
  - Hotwords làm giọng sạch tụt một câu.
  - Nên thử lại sau khi có giọng thật (D6). Bật bằng cách đổi `decoding_method` trong `SherpaTransducerRecognizer`. Bench engine `zipformer-vi-int8-beam4` cho biết cách cấu hình.

## D8 — Không thêm cờ "độ tin cậy thấp" cho số tiền (đã đo, không dùng được)

- **Ý tưởng:** STT có thể nghe sai số tiền mà không có cảnh báo gì. Ví dụ khi có người nói chen to bằng giọng chính, "hai mươi lăm triệu" bị nhận thành "mười lăm triệu". sherpa-onnx trả log-prob theo từng token, nên mình thử dùng nó để cảnh báo.
- **Đo:**
  - 104 câu có số tiền × 5 điều kiện (sạch, white noise SNR 5 và 0, babble SNR 5 và 0) = 520 lần nhận dạng. Có 237 lần số tiền ra sai.
  - Mình so log-prob thấp nhất trên các từ chỉ số, và trên cả câu.
- **Kết quả:** không ngưỡng nào phân biệt được câu đúng với câu sai.
  - Ngưỡng -0,7 trên cả câu: bắt được 55% câu sai nhưng báo nhầm 31% câu đúng.
  - Ngưỡng -0,3: bắt 93% câu sai nhưng báo nhầm 89% câu đúng.
  - Log-prob của greedy transducer không được hiệu chỉnh. Một cờ như vậy chỉ tạo cảm giác an toàn giả.
- **Quyết định:** không thêm vào API. Biện pháp vẫn là D4: transcript chỉ điền vào ô nhập, người dùng đọc lại số rồi mới bấm Gửi, và tool tài chính vẫn validate phía server.

## D9 — Tải sẵn model khi khởi động (tuỳ chọn) + lock khi tải

- **Vấn đề đo được:** request voice đầu tiên sau khi khởi động mất 2,3 s, các request sau khoảng 0,1 s. Ngoài ra, 2 request đầu đến cùng lúc thì model bị tải 2 lần.
- **Chọn:**
  - Thêm lock trong `_voice_pipeline()` để model chỉ tải một lần. Test `test_concurrent_first_requests_load_the_model_once` đã được kiểm tra là fail khi bỏ lock.
  - Thêm `FINTWIN_VOICE_PRELOAD=1` để tải model ở thread nền khi app khởi động. Mặc định tắt, nên test và môi trường không có voice không bị ảnh hưởng; `scripts/run-local.ps1` bật nó.
  - Đo lại: request đầu chỉ còn **245 ms**. Thiếu model thì vẫn 503.

## D10 — Cờ `amount_unit_missing`: hỏi lại thay vì đoán "nghìn"

- **Đo:** chữ "k/ca" ở cuối câu bị STT nghe thành "cạn"/"tạ" hoặc nuốt mất, 0/10 lần đúng ở cả 5 câu thử, kể cả khi TTS đọc rõ "ca".
- **Hotword "CA"** (beam search, score 2–4): 5 lên 6/20, và câu đối chứng "làm hai ca" bị nghe thành "làm hai cạn". **Bỏ.**
- **Chọn:** số ≥ 100 mà không có nghìn/triệu/k/đồng theo sau thì bật cờ `amount_unit_missing`, và UI hỏi "nghìn hay triệu?". 100 đồng không phải giá có thật, nên cờ này không chặn trường hợp hợp lệ nào.
  - Không bật cờ cho số đếm hoặc đo lường ("ba trăm người", km, trang), %, năm, hay phần đuôi sau một đơn vị ("hai triệu năm trăm").
- **Đo trên transcript benchmark:**
  - Finance: bắt được 3/3 câu STT làm mất đơn vị, 0 báo nhầm trên câu gốc.
  - FLEURS (tin tức, ngoài phạm vi tài chính): 3/200 báo nhầm.
- Đây là thay đổi API dạng additive; đã cập nhật `docs/api-contract.md`.

## D11 — UI hiện riêng số tiền nghe được

- Thử nghiệm cho thấy khi có người nói chen to, STT ra **số sai mà không có cảnh báo** (25 triệu thành 15 triệu), và D8 cho thấy không có tín hiệu độ tin cậy nào dùng được.
- **Chọn:** dưới ô nhập hiện "Số tiền nghe được: **25.000.000 đ** — đúng chưa?", để người dùng soát con số chứ không chỉ đọc lướt câu. Dòng này ẩn đi khi người dùng sửa câu, vì lúc đó kết quả phân tích của server không còn khớp.

## D12 — Không đưa khoảng lặng dài giữa câu vào STT

- **Đo:** câu có ngắt 1,5 s đúng số tiền 23/30 lần, so với 30/30 khi đọc liền. Nguyên nhân là model **bịa chữ trong khoảng lặng** ("của anh", "pod", "từ hai"), không phải quên đầu câu.
- **Các cách đã thử:**

| Cách | Câu có ngắt | FLEURS sạch | FLEURS 8 kHz | Kết luận |
|---|---|---|---|---|
| Nén khoảng lặng còn 0,4 s | không ổn định | 9,15% | – | bỏ |
| Tách đoạn ở mọi khoảng ≥ 1 s | 117/120 | 7,86% | **14,6%** (từ 11,3%) | bỏ: Silero bỏ sót từ yếu ở audio điện thoại, cắt ở đó làm mất chữ |
| **Tách khi khoảng ≥ 1 s và nhỏ hơn tiếng nói ≥ 30 dB** | 121/135 (cắt liền: 115) | 7,58% | 12,16% (cắt liền: 12,11%) | **chọn** |

- Có test `test_gap_with_missed_weak_speech_is_not_cut`, đã kiểm tra là fail khi tách vô điều kiện.
- Lỗi còn lại, "hai mươi" bị nghe thành "hay mười" ở đầu cụm từ, cũng xảy ra khi không có khoảng ngắt (28/30). Đây là lỗi nhận dạng âm, D11 là lớp bảo vệ cho lỗi này.

## D13 — Báo "nghe chưa chắc" cho số tiền + kiểm thử chống hardcode

**Vấn đề:** STT có thể ra số tiền sai mà không có cảnh báo nào, ví dụ có người nói chen thì 25 triệu thành 15 triệu. D8 đã cho thấy log-prob không dùng được để phát hiện việc này.

**Cách đo, để tránh sửa kiểu "khớp với ví dụ":**
- **Bộ dev:** dùng để thiết kế. Gồm finance_tts, 104 câu có số tiền × 5 điều kiện (sạch, white SNR 5, babble TTS SNR 5 và 0, 8 kHz), tổng 520 lần nhận dạng.
- **Bộ held-out** `holdout.py`: không dùng để chỉnh gì.
  - Câu và số tiền **sinh ngẫu nhiên** bằng `tests/spoken_vnd.py`. Bộ sinh viết theo luật đọc số tiếng Việt, không dùng code parser.
  - Giọng mới: vivos 30/41/52/60, cộng vais1000.
  - Nhiễu mới: người thật FLEURS nói chen ở SNR 5 và 0, pink noise, vang 0,8 s, ngắt 1,2 s ở vị trí ngẫu nhiên, nói nhanh ×1,25.
  - Seed 9000 dùng để chọn, seed 31337 chỉ chạy một lần cuối.
- **Chỉ số chính:** *sai im lặng*, tức số tiền sai mà pipeline không hỏi lại.

**Các cách đã thử:**

| Cách | Dev: đúng số tiền / bắt lỗi / hỏi thừa | Held-out (seed 9000) | Kết luận |
|---|---|---|---|
| Khử nhiễu GTCRN trước STT | babble SNR 0: 28 → 21/104; white SNR 5: 63 → 58 | – | **bỏ**: làm tệ hơn, thêm khoảng 190 ms |
| Khử nhiễu DPDFNet-2 | babble SNR 0: 28 → **10**/104 | – | **bỏ** |
| Bỏ phiếu đa số (greedy, beam, ×0,9, ×1,1) | thay đổi ±1 câu mỗi điều kiện | – | **bỏ**: không tăng độ chính xác |
| Beam search 4 | clean +4, babble −1 | – | giữ greedy (như bảng "Tối ưu đã thử") |
| **Đọc lại bỏ dấu thanh cạnh từ chỉ số** (`tone_slip_amounts`) | bắt 15/225, **hỏi thừa 0/295** | bắt 17/98 (14 lần số thay thế là số đúng), **hỏi thừa 0/142** | **chọn**, không tốn thêm lần giải mã |
| **Giải mã lại ở ×0,9 và ×1,1, so sánh số tiền** (`CHECK_STRETCH`) | bắt 79/225 (35%), hỏi thừa 39/295 (13%) | sai im lặng 36,7% → 32,1%; hỏi thừa 12,7% (vais1000: 3/42); P50 114 → 267 ms | **chọn, bật mặc định**; tắt bằng `FINTWIN_VOICE_AMOUNT_CHECK=0` |

**Ghi chú về các lựa chọn:**
- **Đọc lại bỏ dấu:**
  - Một từ chỉ được đọc thành từ chỉ số khi bỏ dấu thanh đi thì nó trùng đúng **một** từ chỉ số, và đứng **sát** một từ chỉ số khác. Ví dụ: "sáu mươi bà ngàn", "bốn cụ", "sáu trăm cà".
  - Transcript và số chính **không bị sửa**. Cách đọc mới chỉ đưa thêm số vào `amount_alternatives_vnd`, vì "bà cụ", "hai cụ già" là cụm có nghĩa thật.
  - Trên 200 câu người thật FLEURS chỉ kích hoạt 1 lần: "một triều đại" đọc thành 1 triệu.
- **Giải mã lại:**
  - Hai hệ số tốc độ được chọn **trước khi đo** và không được chỉnh sau đó.
  - Chỉ chạy khi câu có số tiền, nên câu hỏi không có số không bị chậm thêm.
  - Hỏi thừa chỉ hiện thành một dòng "⚠ 25.000.000 đ hay 15.000.000 đ?" và không chặn gì. Mình chọn bật mặc định vì trong app tài chính, số sai mà không ai biết nguy hiểm hơn việc hỏi thừa. **Đây là đánh đổi để Owner quyết.**
- **Kiểm thử parser không dựa vào ví dụ viết tay:**
  - `tests/test_voice_text_generated.py` có 3.200 câu sinh ngẫu nhiên với seed cố định.
  - Đã chạy thêm 40.000 câu với seed chưa dùng: 0 sai, 0 hỏi thừa.
  - Lỗi thật tìm được: "2.500.000" viết bằng chữ số mà không kèm "đồng" thì parser bỏ qua. Model hiện tại không bao giờ xuất chữ số, nhưng provider realtime sau này có thể. Đã sửa: nhóm hàng nghìn ngăn bằng dấu chấm được tính là VND, trừ khi theo sau là đơn vị đếm hoặc đo.

**Kết quả cuối, chạy một lần:**
- **Held-out seed mới 31337** (`results/holdout-20261130-171645.md`, 240 câu):

| | Sai im lặng |
|---|---|
| Code trước D13 | 103 câu (42,9%) |
| \+ đọc bỏ dấu | 86 câu (35,8%) |
| \+ giải mã lại | **79 câu (32,9%)** |

  - Hỏi thừa: 0% với đọc bỏ dấu, **9,4%** khi thêm giải mã lại. P50 tăng từ 111 lên 237 ms.
  - **Riêng giọng vais1000** (giọng tốt nhất): giải mã lại không bắt thêm lỗi nào (sai im lặng vẫn 6/41) và hỏi thừa 4/31. Lợi ích của giải mã lại chủ yếu nằm ở giọng kém hoặc nhiễu nặng, nên quyết định cuối cần giọng người thật (D6).
  - Độ chính xác gốc trên held-out thấp (53–59%) chủ yếu vì giọng TTS vivos x_low rất kém: cả từ không phải số cũng bị nhận sai.
- **Scenarios** (`results/scenarios-20261130-171922.md`): **56/56**.
  - Ca "ngắt 1,5 s" đạt nhờ **hỏi lại**: 1/3 lần số chính là 15 triệu, và 25 triệu được hiện kèm.
  - Ca "người nói chen SNR 5" lần này đạt 3/3 do TTS lần này đọc khác chứ không phải nhờ phần sửa. Ở SNR 0 vẫn còn 1/3 lần ra 15 triệu mà không có cờ.
  - Hỏi thừa: 2 trên 99 lần nói có số tiền.
  - WER giọng người thật không đổi: sạch 8,7%, 8 kHz 11,4%, người nói chen 11,6%.

## D14 — Từ "giọng nói thành chữ" sang hội thoại (2026-11-30, tối)

**Vấn đề:** chủ dự án chỉ ra rằng sản phẩm là một **cuộc hội thoại** (docs/release-plan-ai.md A01–A07, architecture §6): người dùng nói, trợ lý hỏi lại, gọi tool tài chính và trả lời bằng giọng nói. Trong khi đó D1–D13 chỉ làm cho STT điền chữ vào ô nhập. `OPENAI_API_KEY` đang trống. Chủ dự án chọn hướng **"local trước, LLM sau"**.

**Đã làm:**
- `POST /agent/turns` (`services/api/fintwin/agent/`):
  - **Hiểu câu bằng luật**, không dùng LLM:
    - nhận ý định theo nhóm từ khoá;
    - đọc số tiền bằng parser D1–D13;
    - đọc kỳ hạn, phí, ngày nói bằng chữ hoặc bằng số;
    - xử lý tự sửa lời ("à không …") và câu gõ không dấu.
  - **Planner** điền dần các thông tin còn thiếu qua nhiều lượt và hỏi lại khi:
    - số tiền mơ hồ ("2,5 hay 25 triệu?");
    - thiếu đơn vị;
    - STT nghe ra số khác nhau giữa các lần giải mã (dùng `heard_alternatives_vnd`);
    - thiếu kỳ hạn, phí hoặc ngày kỳ đầu. Planner không bao giờ tự bịa phí.
  - **Tool router allowlist**:
    - các tool: summary, simulate, compare, optimize-goals, create-draft, list-plans;
    - **không có tool confirm**;
    - mỗi tool chạy đúng request model và logic của route công khai, với session lấy từ bearer;
    - tối đa 3 lời gọi mỗi lượt.
  - **Ngữ cảnh**: lưu theo session, trong RAM, không lưu transcript. Mọi tham chiếu phương án bị bỏ khi snapshot hồ sơ đổi.
  - **Event**: `UiEvent` mang session/turn/snapshot; FE lọc bằng `acceptEvent`, bản port từ `events.py`.
  - **Câu trả lời** có hai bản: `assistant_text` để hiển thị ("25.000.000 đ") và `speech_text` để đọc ("25 triệu đồng").
- **`POST /agent/speak`** đọc câu trả lời của lượt mới nhất (lượt cũ trả 409):
  - giọng Piper `vi_VN-vais1000-medium`, bộ dữ liệu CC-BY-4.0;
  - engine `piper-tts` là **GPL-3.0-or-later**, nên **không** đưa vào dependency. Nó chỉ được thêm lúc chạy local (`uv run --with piper-tts` trong `scripts/run-local.ps1`); không có gói này thì route trả 503 và trình duyệt dùng giọng của nó hoặc chỉ hiện chữ;
  - đã thử và loại:
    - sherpa-onnx 2.0.3: không còn bộ phiên âm espeak cho model VITS/Piper ("no lexicon, and no frontend");
    - espeak-ng: cũng GPL;
    - MMS-TTS-vie: cấm thương mại;
  - máy dev không có giọng tiếng Việt nào của Windows, nên Chrome không tự đọc được tiếng Việt;
  - đo: tải model 0,6 s; tổng hợp 2,5 s audio mất khoảng 0,14 s; một câu trả lời 6,2 s audio mất khoảng 0,5 s qua HTTP. Cho STT nghe lại câu đọc ra thì gần đúng nguyên văn.
- **Web**:
  - câu nói xong là thành một lượt hội thoại, gửi kèm `from_voice` và `heard_alternatives_vnd`;
  - mic tự dừng khi người dùng ngừng nói 0,9 s;
  - sau câu trả lời bằng giọng, mic mở lại để nói tiếp;
  - bấm mic khi trợ lý đang nói thì ngắt lời ngay; câu trả lời cũ đến muộn bị bỏ qua;
  - bản nháp từ trợ lý hiện với nút Xác nhận, không có đường nào khác để lưu;
  - đã bỏ chip gợi ý cố định, các nút demo F04, trang `/__mock` và 5 hồ sơ giả.

**Kiểm thử chống hardcode:**
- `tests/test_agent.py`: 33 test hội thoại và an toàn qua route thật. Riêng nhóm 5 cách diễn đạt prompt injection: không lần nào lưu được.
- `tests/test_agent_generated.py`: câu sinh ngẫu nhiên, 6 seed × 300 câu cho mỗi loại:
  - mua với số tiền từ `spoken_vnd`;
  - chi tiết trả góp nói theo thứ tự xáo trộn;
  - tự sửa lời;
  - hỏi khoảng thời gian.
- Bộ sinh đã bắt được các lỗi thật:
  - "kỳ đầu **trả ngày**" bị đọc thành "trả **ngay**";
  - "**tháng sáu**" thành "tháng **sau**";
  - "một trăm năm mươi hai ngày" chỉ đọc được "hai ngày";
  - phí "không đồng" không được hiểu là 0;
  - ngày "22/4" bị lấy sai vị trí;
  - "bốn tư ngày" (44) không đọc được;
  - gõ không dấu "củ/tỉ/mốt/lẻ/nhăm" chưa khôi phục dấu;
  - "trăm muoi" phải là "mười";
  - lịch trả góp bị đổi dấu thành "-2.166.666 đ".
- **Gõ không dấu** (seed 400, 1.500 câu): đọc đúng 96,8%. Toàn bộ 1,5% đọc sai đều do tên món hàng tận cùng bằng một từ giống chữ số ("vé máy **bay**" + "bay triệu"). Đã thử hỏi lại khi có hai cách đọc nhưng bỏ, vì tỉ lệ đúng tụt xuống 65% (nghi ngờ cả câu chỉ có một cách đọc). Câu trả lời luôn đọc lại số tiền nên lỗi không bị im lặng.

**Đo cả vòng bằng âm thanh** (`../conversation.py`): giọng TTS → `VoiceInputPipeline` → `/agent/turns`, 6 hội thoại, 17 lượt; kết quả ở `results/conversation-20261130-210449.md`.

| Đường vào | Lượt đúng | Sai im lặng | STT P50 | Agent P50 |
|---|---|---|---|---|
| Gõ chữ | 100% | 0 | – | 16 ms |
| vais1000 sạch / người nói chen SNR 10 / vang 0,5 s | 76% / 94% / 82% | 0 / 0 / 2 | ~0,3 s | ~20 ms |
| vivos30 (giọng kém) sạch / chen / vang | 59% / 65% / 59% | 1 / 1 / 0 | ~0,3 s | ~20 ms |

- Khi gõ chữ thì đúng 100%, nên phần hụt gần như hoàn toàn do **nghe sai**: "hai năm triệu" thành "hàng năm triệu", "đã lưu chưa" thành "lá huy chương".
- Lần chạy đầu cho thấy 3 lỗi phía hội thoại; đã sửa theo luật chung:
  1. câu nói không hiểu được thì hỏi "nói lại giúp mình", không đưa đoạn hướng dẫn chung;
  2. một ngày nói trơn trong ngữ cảnh trả góp hoặc hoãn là ngày mà ngữ cảnh đó cần (STT hay nuốt chữ "kỳ");
  3. khi đang chọn giữa "X hay Y" mà nghe ra số thứ ba thì hỏi lại.
- **Giới hạn**:
  - bộ 6 hội thoại đã dùng để tìm 3 lỗi trên nên là **dev**, không phải held-out;
  - mỗi điều kiện chỉ có 17 lượt, giọng TTS khác nhau giữa các lần chạy (dao động ±10 điểm);
  - script không trả lời câu hỏi lại của trợ lý, nên một lần hỏi lại làm hỏng các lượt sau của cùng hội thoại.
- **Chưa đo**: giọng người thật; ngắt lời trên thiết bị thật; độ trễ đầu-cuối trên điện thoại.

**E2E Chrome thật** (`services/web/e2e/voice.spec.mjs`, mic giả phát `F02_vais1000.wav`):
- nghe được "tôi mua điện thoại hai mươi lăm triệu ngay được không";
- trả lời "Nếu trả thẳng 25.000.000 đ ngay: … thấp hơn quỹ dự phòng 13.000.000 đ…";
- `/agent/speak` trả 200.

`layout.spec.mjs` (375 và 1280 px): không tràn ngang, gõ câu hỏi → trả lời, các nút ≥ 44 px.

**Còn mở:**
- planner LLM hoặc realtime provider khi có key (cùng interface `Planner`);
- state hội thoại đang nằm trong RAM một tiến trình, nên deploy nhiều instance thì cần store chung;
- quyết định license cho TTS (GPL `piper-tts` chỉ dùng local/demo, hay đổi sang giọng của provider).

## Thử nghiệm kịch bản qua route thật (`scenarios.py`)

Lệnh: `uv run --frozen --extra dev --extra voice --with piper-tts --with jiwer --with soundfile python evals/asr_bench/scenarios.py`. Report: `results/scenarios-20261130-114338.md`.

Cách chạy:
- Đi qua `POST /voice/transcribe` thật (TestClient): bearer, giới hạn, VAD, STT, parser.
- Mỗi trường hợp TTS được tổng hợp 3 lần (piper không tất định), và **chỉ đạt khi cả 3 lần đều đúng**.

> **Cập nhật mới nhất:** sau D13, `results/scenarios-20261130-171922.md` đạt **56/56** (đọc chi tiết ở D13: một ca đạt nhờ hỏi lại, một ca đạt do TTS lần này đọc khác).
>
> **Cập nhật: code cuối** (`results/scenarios-20261130-131724.md`) **đạt 55/56.**
> - Câu có ngắt 1,5 s và "năm trăm k" (giờ được hỏi lại đơn vị, D10) đều đạt 3/3.
> - Còn trượt: người nói chen SNR 5, 1/3 lần nghe 25 triệu thành 15 triệu. Lớp bảo vệ cho lỗi này là D11.
> - Giọng thật qua điện thoại 8 kHz: 11,4%.
>
> Bảng dưới là lần chạy trước khi có D10/D12.

**Kết quả chấm (lần trước): 53/56 đạt.**

| Nhóm | Đạt | Ghi chú |
|---|---|---|
| A. 12 câu số tiền / ý định mới | 12/12 | 5 triệu–1,2 tỷ, nhiều số trong một câu, "hai năm triệu" được đánh dấu mơ hồ, câu hỏi không có số thì không ra số |
| A2. 10 cách nói khó | 8/10 | trượt: "năm trăm **k**" (STT nghe thành "cạn"/"tạ", 0/3) và "**hai** củ rưỡi" (1 lần nghe thành "hài", 2/3) |
| B. 15 điều kiện âm thanh | 14/15 | đạt: nói nhỏ -40 dB, méo, 8 kHz, stereo 48 kHz, nhanh/chậm, vang, white/babble/nhạc/ù 50 Hz ở SNR 5, câu 11 s có 4 số tiền, 29,5 s. Trượt: **ngắt 1,5 s giữa câu** (2/3; một lần "hai mươi" bị nghe thành "hay mười") |
| C. 7 trường hợp không có tiếng nói | 7/7 | im lặng, hiss, noise to, ù, nhạc, tiếng click, bíp 0,3 s: không lần nào ra chữ |
| D. An toàn | 2/2 | câu prompt injection nói bằng giọng chỉ được trả về dạng văn bản `untrusted`; đếm mọi bảng DB trước/sau: không đổi |
| E. Giao thức | 9/9 | 401 / 415 (webm, file rác, 8-bit) / 422 / 413 (31 s, 7 MB) / 429 (rate limit theo session; session khác vẫn 200) |
| F. 8 request đồng thời | 1/1 | 8/8 OK, kết quả giống nhau |

**Điểm gãy (nhóm S, không chấm):**
- Vẫn đúng ở: white noise SNR 0, nhạc SNR -5, âm lượng -50/-60 dB, nói nhanh x1,8, 8 kHz kèm babble SNR 5.
- **Hỏng ở:**
  - White noise SNR -5.
  - **Babble SNR 0**, tức người khác nói to ngang người dùng. Đây là lỗi nguy hiểm nhất: ra số **sai** (15 triệu thay vì 25 triệu) chứ không ra rỗng.

**Giọng người thật** (FLEURS, 30 câu ≤ 25 s, qua route):

| Điều kiện | WER |
|---|---|
| sạch | 8,7% |
| nhạc SNR 5 | 9,1% |
| vang | 10,8% |
| nhỏ -20 dB | 10,2% |
| méo x8 | 10,9% |
| điện thoại 8 kHz | 11,3% |
| 6 người thật nói chen SNR 5 | 11,6% |

Không câu nào ra rỗng. P95 khoảng 0,7 s cho câu 10–25 s.

**Lỗi do thử nghiệm tìm ra và đã sửa:**
- Parser: "ba mươi triệu **lẻ** năm trăm nghìn" bị tách thành 30 triệu + 500 nghìn; giờ ra đúng 30,5 triệu. Có 5 unit test mới, kể cả trường hợp "hai triệu lẻ năm" để không đoán bừa.
- Mình **không** vá parser cho các lỗi do STT nghe sai ("hay mười", "cạn", "tạ"). Vá như vậy chỉ che lỗi, và "tiền cạn" là cụm có nghĩa thật.

**Smoke qua HTTP thật** (uvicorn):
- Request **đầu tiên** sau khi khởi động mất khoảng 2,3 s vì model chỉ được tải khi có request đầu. Các request sau mất khoảng 0,1 s.
- Log server không chứa transcript.

## Việc còn lại

- **Tải model lúc khởi động:** đã làm (D9) với `FINTWIN_VOICE_PRELOAD=1`, mặc định tắt. Việc bật cho Docker/production để Backend quyết.
- **Giọng thật nói số tiền:** đặc biệt "k", "củ", và câu có ngắt quãng. Đây là các điểm yếu nhất trong kịch bản tổng hợp.

- Thu giọng thật (D6) và chạy lại.
- Bật voice trong Docker (D7).
- Streaming (nhận dạng khi đang nói) — hiện là nói xong mới gửi; với câu ngắn ~2–3 s, độ trễ xử lý ~0,1–0,2 s nên chưa cần.
- Provider realtime (G3) vẫn chưa bắt đầu — việc này không thay thế nó.
