# Các run benchmark (2026-11-30, Ryzen 5 4500U, chỉ CPU)

| Run | Nội dung | Ghi chú |
|---|---|---|
| `20261130-011654` | **Run chính:** 7 engine × (FLEURS 200 + finance TTS 160 + no-speech 4) × (sạch, SNR10), 4 thread | report được tạo lại bằng scorer cuối |
| `20261130-032055` | Round 2: greedy / beam4 / hotwords | 2 dòng pipeline FAILED (clip > 30 s làm crash, đã sửa bench) — bỏ qua 2 dòng đó |
| `20261130-033250` / `033314` / `033335` | Thử số thread 1 / 2 / 4 — pipeline Silero, finance sạch | trước khi sửa VAD gain (không ảnh hưởng finance) |
| `20261130-033441` | Pipeline Silero + energy, **trước** khi sửa VAD gain | lỗi mất đầu câu nói nhỏ |
| `20261130-034333` | Pipeline Silero + energy, **sau** khi sửa VAD gain | số liệu của code đang chạy |
| `scenarios-20261130-114338.md` | Thử nghiệm kịch bản qua route thật (`../scenarios.py`), 3 lần/trường hợp, kèm giọng người thật FLEURS | sau khi sửa parser "lẻ"; 53/56 đạt |
| `scenarios-20261130-131724.md` | Như trên, **code cuối**: tách đoạn ở khoảng lặng thật (D12) + cờ thiếu đơn vị (D10) | **55/56 đạt**; FLEURS 8 kHz 11,4% |
| `holdout-20261130-171139.md` | Held-out (`../holdout.py`) seed 9000: câu/số sinh ngẫu nhiên, giọng mới, nhiễu người thật | dùng để chọn cách ở D13 |
| `holdout-20261130-171645.md` | Held-out seed **31337**, chạy một lần với code cuối | sai im lặng 42,9% → 32,9% |
| `scenarios-20261130-171922.md` | Scenarios với code D13 | **56/56**; 2/99 hỏi thừa |
| `conversation-20261130-210259.md` | Cả vòng hội thoại bằng âm thanh (`../conversation.py`), trước 3 sửa D14 | dùng để tìm lỗi |
| `conversation-20261130-210449.md` | Như trên, sau 3 sửa D14 (bộ dev) | gõ chữ 100%; vais1000 76–94% lượt đúng |

Phân tích và quyết định: `../DECISIONS.md`.
