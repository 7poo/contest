# Benchmark nhận dạng giọng nói tiếng Việt (ASR)

Đo các engine speech-to-text chạy **CPU, offline** theo ba tiêu chí của dự án: **xử lý tiếng Việt tốt, nhẹ, ổn định**. Kết quả và lý do chọn engine nằm trong [DECISIONS.md](DECISIONS.md); báo cáo từng lần chạy nằm ở `results/<thời-điểm>/report.md`.

Bộ chấm điểm (chuẩn hoá WER, parser số tiền) là chính module production [`services/api/fintwin/voice/vi_text.py`](../../services/api/fintwin/voice/vi_text.py), nên benchmark đo đúng thứ được ship. Engine `fintwin-pipeline-*` chạy nguyên đường xử lý của `POST /voice/transcribe` (giải mã → VAD → cắt đoạn → STT).

## Chạy

Cần `uv`. Script tự khai báo dependency (PEP 723) nên không đụng tới `pyproject.toml`/`uv.lock` của repo.

```powershell
cd evals/asr_bench
uv run --script bench.py models                 # tải các engine mặc định (~1.3 GB)
uv run --script bench.py fleurs --n 200         # 200 câu FLEURS vi_vn test (CC-BY-4.0), tải ~660 MB một lần rồi xoá
uv run --script bench.py tts                    # 40 câu tài chính x 4 giọng TTS piper (dữ liệu TỔNG HỢP)
uv run --script bench.py record --speaker a     # thu âm giọng thật 40 câu tài chính (khuyến nghị)
uv run --script bench.py run                    # mọi engine x mọi bộ dữ liệu x {clean, snr10}
uv run --script bench.py run --engines fintwin-pipeline-silero zipformer-vi-int8 --sets finance --conditions clean
uv run --script bench.py report                 # dựng lại report.md + summary.csv cho lần chạy gần nhất
```

Engine `fintwin-pipeline-*` cần file VAD: từ gốc repo chạy `uv run --frozen --extra voice python -m fintwin.voice.fetch_models`.

### Thử nghiệm kịch bản (route thật)

`scenarios.py` không so sánh engine. Nó bắn khoảng 60 trường hợp khó vào đúng `POST /voice/transcribe`, chia thành các nhóm:
- cách nói số tiền;
- nhiễu (babble, nhạc, ù), méo, 8 kHz, stereo, ngắt quãng;
- không có tiếng nói;
- prompt injection bằng giọng nói;
- mã lỗi HTTP và rate limit;
- tải đồng thời;
- điểm gãy;
- giọng người thật (FLEURS) dưới 7 điều kiện.

Mỗi trường hợp TTS chạy 3 lần và chỉ đạt khi cả 3 lần đúng. Chạy từ gốc repo, sau khi đã chạy `bench.py tts` và `bench.py fleurs`:

```powershell
uv sync --frozen --extra dev --extra voice
uv run --frozen --extra dev --extra voice --with piper-tts --with jiwer --with soundfile python evals/asr_bench/scenarios.py
```

Kết quả nằm ở `results/scenarios-<thời-điểm>.md` / `.csv`. Tóm tắt kết quả: mục "Thử nghiệm kịch bản" trong DECISIONS.md.

## Dữ liệu

| Bộ | Nội dung | Ghi chú |
| --- | --- | --- |
| `fleurs_vi` | Câu đọc kiểu tin tức, nhiều người đọc | Tiếng Việt tổng quát; không phải câu lệnh app |
| `finance_tts` | [`finance_prompts.csv`](finance_prompts.csv) đọc bằng 4 giọng TTS, tốc độ 0.9–1.15 | **Giọng tổng hợp** — tốt để bắt lỗi parser số tiền, không thay giọng người |
| `finance_<speaker>` | Cùng 40 câu, bạn tự thu bằng `record` | Bằng chứng thật cho lựa chọn cuối; nên thu ≥3 người, có giọng Bắc/Trung/Nam |
| `no_speech` | 4 clip im lặng / nhiễu / ù 50 Hz | Mọi chữ engine trả ra ở đây là "bịa" (hallucination) |

`finance_prompts.csv` viết **đúng chữ cần đọc** (không dùng chữ số) để WER không phạt người đọc; cột `expected_vnd` là số tiền đúng (`AMBIG` = câu cố tình mơ hồ "hai năm triệu", app phải hỏi lại). Câu `V*` gắn với case trong [`../voice-cases.csv`](../voice-cases.csv).

Âm thanh, model và kết quả thô (`*.jsonl`) bị `.gitignore` — AGENTS.md cấm lưu audio thô; chỉ `report.md`/`summary.csv` được commit.

## Chỉ số

| Chỉ số | Ý nghĩa | Tiêu chí |
| --- | --- | --- |
| WER / CER | Lỗi từ / ký tự sau chuẩn hoá (NFC, chữ thường, một kiểu bỏ dấu, chữ số → chữ, "lăm"="năm"...). Có khoảng tin cậy 95% bootstrap | Tiếng Việt tốt |
| Money exact | % câu có tiền mà **danh sách số tiền** parse từ transcript khớp tuyệt đối `expected_vnd` | Tiếng Việt tốt (quan trọng nhất cho app tài chính) |
| Spurious amount | % câu không có tiền mà transcript lại sinh ra số tiền | Ổn định |
| Hallucination | % clip không có tiếng nói mà engine vẫn ra chữ | Ổn định |
| SNR10 | Cùng bộ câu cộng nhiễu trắng 10 dB (cùng nhiễu cho mọi engine) | Ổn định |
| RTF, P50/P95 | Thời gian xử lý / độ dài audio; độ trễ mỗi câu | Nhẹ |
| Peak RAM, Disk, Load | Bộ nhớ đỉnh của tiến trình (mỗi engine một tiến trình), dung lượng file model, thời gian nạp | Nhẹ |

Giới hạn: N nhỏ; FLEURS là văn đọc; TTS không phải giọng thật; nhiễu là nhiễu trắng tổng hợp; một máy CPU; giải mã offline (không streaming). Chạy lại trên thiết bị đích trước khi chốt.
