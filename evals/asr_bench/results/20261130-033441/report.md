# Vietnamese ASR benchmark — 20261130-033441

Machine: AMD64 Family 23 Model 96 Stepping 1, AuthenticAMD · Windows-11-10.0.26300-SP0 · 6 logical CPUs · 4 threads per engine · CPU only.
Sets (N utterances): {'finance_tts': 160, 'fleurs_vi': 200, 'no_speech': 4}. Conditions: clean, snr10.
Versions: {'sherpa-onnx': '2.0.3', 'faster-whisper': '1.2.1', 'ctranslate2': '4.9.1', 'onnxruntime': '1.32.0', 'jiwer': '4.0.0'}.

## Overview

| Engine | WER FLEURS clean | WER FLEURS SNR10 | WER finance | Money exact | Money exact (vais1000) | Hallucination (no speech) | RTF | P95 latency | Peak RAM | Disk |
|---|---|---|---|---|---|---|---|---|---|---|
| fintwin-pipeline-silero | 10.9% | 11.9% | 21.6% | 66% | 96% | 0% | 0.032 | 210 ms (short cmd) | 550 MB | 74 MB |
| fintwin-pipeline-energy | 35.6% | 40.8% | 22.7% | 66% | 96% | 0% | 0.018 | 153 ms (short cmd) | 555 MB | 74 MB |

Lower is better except Money exact. RTF = processing time / audio length (0.1 = 10x faster than real time). Peak RAM is the whole worker process. finance = synthetic TTS speech; the per-voice rows below show that the low-quality voices dominate its errors, so `vais1000` is the cleaner signal.

## Detail per set and condition

| Engine | Set | Cond | N | WER (95% CI) | CER | Empty out | Money exact | Spurious amount | RTF | P50 | P95 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| fintwin-pipeline-silero | finance_tts | clean | 160 | 21.6% (18.4%–25.1%) | 11.1% | 0% | 66% of 108 | 0% | 0.053 | 140 ms | 210 ms |
| fintwin-pipeline-silero | finance_tts | snr10 | 160 | 23.8% (20.2%–27.4%) | 14.2% | 0% | 63% of 108 | 0% | 0.049 | 133 ms | 194 ms |
| fintwin-pipeline-silero | finance_tts/25hours | clean | 40 | 27.3% (20.1%–33.9%) | 14.6% | 0% | 44% of 27 | 0% | 0.052 | 152 ms | 199 ms |
| fintwin-pipeline-silero | finance_tts/25hours | snr10 | 40 | 27.3% (21.0%–33.6%) | 17.6% | 0% | 44% of 27 | 0% | 0.047 | 134 ms | 190 ms |
| fintwin-pipeline-silero | finance_tts/vais1000 | clean | 40 | 5.3% (2.5%–8.1%) | 2.2% | 0% | 96% of 27 | 0% | 0.063 | 143 ms | 195 ms |
| fintwin-pipeline-silero | finance_tts/vais1000 | snr10 | 40 | 8.2% (4.7%–11.5%) | 4.0% | 0% | 93% of 27 | 0% | 0.055 | 128 ms | 185 ms |
| fintwin-pipeline-silero | finance_tts/vivos-s17 | clean | 40 | 29.0% (22.1%–35.6%) | 14.8% | 0% | 56% of 27 | 0% | 0.048 | 135 ms | 216 ms |
| fintwin-pipeline-silero | finance_tts/vivos-s17 | snr10 | 40 | 29.0% (22.2%–35.8%) | 15.3% | 0% | 59% of 27 | 0% | 0.049 | 141 ms | 181 ms |
| fintwin-pipeline-silero | finance_tts/vivos-s3 | clean | 40 | 24.9% (19.0%–30.5%) | 12.7% | 0% | 67% of 27 | 0% | 0.050 | 136 ms | 198 ms |
| fintwin-pipeline-silero | finance_tts/vivos-s3 | snr10 | 40 | 30.8% (24.3%–37.3%) | 19.7% | 0% | 56% of 27 | 0% | 0.048 | 131 ms | 195 ms |
| fintwin-pipeline-silero | fleurs_vi | clean | 200 | 10.9% (7.8%–14.6%) | 8.7% | 2% | - | - | 0.032 | 399 ms | 709 ms |
| fintwin-pipeline-silero | fleurs_vi | snr10 | 200 | 11.9% (9.0%–15.6%) | 10.0% | 2% | - | - | 0.032 | 384 ms | 732 ms |
| fintwin-pipeline-energy | finance_tts | clean | 160 | 22.7% (19.4%–26.1%) | 11.6% | 0% | 66% of 108 | 0% | 0.039 | 106 ms | 153 ms |
| fintwin-pipeline-energy | finance_tts | snr10 | 160 | 50.6% (46.1%–55.1%) | 43.3% | 8% | 35% of 108 | 2% | 0.027 | 76 ms | 128 ms |
| fintwin-pipeline-energy | finance_tts/25hours | clean | 40 | 29.0% (22.7%–35.2%) | 15.4% | 0% | 41% of 27 | 0% | 0.040 | 115 ms | 167 ms |
| fintwin-pipeline-energy | finance_tts/25hours | snr10 | 40 | 50.1% (41.4%–57.1%) | 40.9% | 5% | 26% of 27 | 0% | 0.028 | 81 ms | 128 ms |
| fintwin-pipeline-energy | finance_tts/vais1000 | clean | 40 | 6.2% (3.3%–9.2%) | 2.5% | 0% | 96% of 27 | 0% | 0.042 | 100 ms | 133 ms |
| fintwin-pipeline-energy | finance_tts/vais1000 | snr10 | 40 | 29.0% (21.9%–36.6%) | 24.6% | 2% | 56% of 27 | 8% | 0.032 | 76 ms | 133 ms |
| fintwin-pipeline-energy | finance_tts/vivos-s17 | clean | 40 | 29.3% (21.9%–36.4%) | 14.9% | 0% | 59% of 27 | 0% | 0.037 | 105 ms | 152 ms |
| fintwin-pipeline-energy | finance_tts/vivos-s17 | snr10 | 40 | 61.3% (51.2%–70.1%) | 52.2% | 8% | 30% of 27 | 0% | 0.026 | 73 ms | 124 ms |
| fintwin-pipeline-energy | finance_tts/vivos-s3 | clean | 40 | 26.1% (19.7%–31.8%) | 13.9% | 0% | 67% of 27 | 0% | 0.037 | 102 ms | 131 ms |
| fintwin-pipeline-energy | finance_tts/vivos-s3 | snr10 | 40 | 61.9% (52.3%–71.2%) | 55.5% | 15% | 30% of 27 | 0% | 0.023 | 71 ms | 126 ms |
| fintwin-pipeline-energy | fleurs_vi | clean | 200 | 35.6% (30.0%–42.0%) | 34.3% | 18% | - | - | 0.018 | 244 ms | 482 ms |
| fintwin-pipeline-energy | fleurs_vi | snr10 | 200 | 40.8% (35.6%–46.5%) | 39.6% | 19% | - | - | 0.016 | 225 ms | 442 ms |

## No-speech inputs (hallucination)

- **fintwin-pipeline-silero**: 0% of 4 clips produced text. Examples: —
- **fintwin-pipeline-energy**: 0% of 4 clips produced text. Examples: —

## Money failures (finance set, clean)

- **fintwin-pipeline-silero** (finance_tts): F29_vais1000 → “bà cụ có mua được không” parsed []; F02_25hours → “tôi mua điện thoại hai người lăm triệu ngày được không” parsed []; F03_25hours → “nếu trả gấp mười hai tháng tâm phí hai chiều vào thì đầu ngày một tháng mười hai thì sao” parsed []; F05_25hours → “tôi mua máy hai năm chừng được không” parsed []; F09_25hours → “tôi muốn giữ đủ người làm chứng dự phòng” parsed []; F11_25hours → “tôi đang âm bà trừ” parsed []
- **fintwin-pipeline-silero** (finance_tts/25hours): 
- **fintwin-pipeline-silero** (finance_tts/vais1000): 
- **fintwin-pipeline-silero** (finance_tts/vivos-s17): 
- **fintwin-pipeline-silero** (finance_tts/vivos-s3): 
- **fintwin-pipeline-energy** (finance_tts): F29_vais1000 → “bà cụ có mua được không” parsed []; F02_25hours → “tôi mua điện thoại hai người lăm trường này được không” parsed []; F03_25hours → “nếu trả gấp mười hai tháng tăng phí hai chiều vào thì đầu ngày một tháng mười hai thì sao” parsed []; F05_25hours → “tôi mua máy hai năm chiều được không” parsed []; F09_25hours → “tôi muốn giữ đủ người làm chứng dự phòng” parsed []; F11_25hours → “tôi đang âm bà trừ” parsed []
- **fintwin-pipeline-energy** (finance_tts/25hours): 
- **fintwin-pipeline-energy** (finance_tts/vais1000): 
- **fintwin-pipeline-energy** (finance_tts/vivos-s17): 
- **fintwin-pipeline-energy** (finance_tts/vivos-s3): 

## Engines

| Engine | Source | Notes | License | Load |
|---|---|---|---|---|
| fintwin-pipeline-silero | fintwin.voice pipeline + sherpa-onnx asr-models/sherpa-onnx-zipformer-vi-int8-2025-04-20 | shipped path: fintwin.voice Silero VAD crop + zipformer-vi-int8 greedy | Apache-2.0 + MIT | 3.4 s |
| fintwin-pipeline-energy | fintwin.voice pipeline + sherpa-onnx asr-models/sherpa-onnx-zipformer-vi-int8-2025-04-20 | shipped path with the dependency-free energy VAD fallback | Apache-2.0 | 3.7 s |

Limitations: N is small; FLEURS is read news-style speech, not app commands; finance_tts is synthetic TTS speech; noise is synthetic white noise; one CPU; offline (non-streaming) decoding. Re-run on the target device before deciding.
