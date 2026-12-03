# Vietnamese ASR benchmark — 20261130-033335

Machine: AMD64 Family 23 Model 96 Stepping 1, AuthenticAMD · Windows-11-10.0.26300-SP0 · 6 logical CPUs · 4 threads per engine · CPU only.
Sets (N utterances): {'finance_tts': 160}. Conditions: clean.
Versions: {'sherpa-onnx': '2.0.3', 'faster-whisper': '1.2.1', 'ctranslate2': '4.9.1', 'onnxruntime': '1.32.0', 'jiwer': '4.0.0'}.

## Overview

| Engine | WER FLEURS clean | WER FLEURS SNR10 | WER finance | Money exact | Money exact (vais1000) | Hallucination (no speech) | RTF | P95 latency | Peak RAM | Disk |
|---|---|---|---|---|---|---|---|---|---|---|
| fintwin-pipeline-silero | - | - | 21.6% | 66% | 96% | - | 0.045 | 175 ms (short cmd) | 323 MB | 74 MB |

Lower is better except Money exact. RTF = processing time / audio length (0.1 = 10x faster than real time). Peak RAM is the whole worker process. finance = synthetic TTS speech; the per-voice rows below show that the low-quality voices dominate its errors, so `vais1000` is the cleaner signal.

## Detail per set and condition

| Engine | Set | Cond | N | WER (95% CI) | CER | Empty out | Money exact | Spurious amount | RTF | P50 | P95 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| fintwin-pipeline-silero | finance_tts | clean | 160 | 21.6% (18.4%–25.1%) | 11.1% | 0% | 66% of 108 | 0% | 0.045 | 124 ms | 175 ms |
| fintwin-pipeline-silero | finance_tts/25hours | clean | 40 | 27.3% (20.1%–33.9%) | 14.6% | 0% | 44% of 27 | 0% | 0.045 | 137 ms | 176 ms |
| fintwin-pipeline-silero | finance_tts/vais1000 | clean | 40 | 5.3% (2.5%–8.1%) | 2.2% | 0% | 96% of 27 | 0% | 0.050 | 120 ms | 159 ms |
| fintwin-pipeline-silero | finance_tts/vivos-s17 | clean | 40 | 29.0% (22.1%–35.6%) | 14.8% | 0% | 56% of 27 | 0% | 0.044 | 126 ms | 185 ms |
| fintwin-pipeline-silero | finance_tts/vivos-s3 | clean | 40 | 24.9% (19.0%–30.5%) | 12.7% | 0% | 67% of 27 | 0% | 0.043 | 120 ms | 141 ms |

## No-speech inputs (hallucination)


## Money failures (finance set, clean)

- **fintwin-pipeline-silero** (finance_tts): F29_vais1000 → “bà cụ có mua được không” parsed []; F02_25hours → “tôi mua điện thoại hai người lăm triệu ngày được không” parsed []; F03_25hours → “nếu trả gấp mười hai tháng tâm phí hai chiều vào thì đầu ngày một tháng mười hai thì sao” parsed []; F05_25hours → “tôi mua máy hai năm chừng được không” parsed []; F09_25hours → “tôi muốn giữ đủ người làm chứng dự phòng” parsed []; F11_25hours → “tôi đang âm bà trừ” parsed []
- **fintwin-pipeline-silero** (finance_tts/25hours): 
- **fintwin-pipeline-silero** (finance_tts/vais1000): 
- **fintwin-pipeline-silero** (finance_tts/vivos-s17): 
- **fintwin-pipeline-silero** (finance_tts/vivos-s3): 

## Engines

| Engine | Source | Notes | License | Load |
|---|---|---|---|---|
| fintwin-pipeline-silero | fintwin.voice pipeline + sherpa-onnx asr-models/sherpa-onnx-zipformer-vi-int8-2025-04-20 | shipped path: fintwin.voice Silero VAD crop + zipformer-vi-int8 greedy | Apache-2.0 + MIT | 3.3 s |

Limitations: N is small; FLEURS is read news-style speech, not app commands; finance_tts is synthetic TTS speech; noise is synthetic white noise; one CPU; offline (non-streaming) decoding. Re-run on the target device before deciding.
