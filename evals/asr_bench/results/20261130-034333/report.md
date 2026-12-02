# Vietnamese ASR benchmark — 20261130-034333

Machine: AMD64 Family 23 Model 96 Stepping 1, AuthenticAMD · Windows-11-10.0.26300-SP0 · 6 logical CPUs · 4 threads per engine · CPU only.
Sets (N utterances): {'finance_tts': 160, 'fleurs_vi': 200, 'no_speech': 4}. Conditions: clean, snr10.
Versions: {'sherpa-onnx': '2.0.3', 'faster-whisper': '1.2.1', 'ctranslate2': '4.9.1', 'onnxruntime': '1.32.0', 'jiwer': '4.0.0'}.

## Overview

| Engine | WER FLEURS clean | WER FLEURS SNR10 | WER finance | Money exact | Money exact (vais1000) | Hallucination (no speech) | RTF | P95 latency | Peak RAM | Disk |
|---|---|---|---|---|---|---|---|---|---|---|
| fintwin-pipeline-silero | 10.4% | 11.2% | 21.8% | 66% | 96% | 0% | 0.031 | 177 ms (short cmd) | 561 MB | 74 MB |
| fintwin-pipeline-energy | 14.8% | 22.6% | 22.7% | 65% | 96% | 0% | 0.024 | 159 ms (short cmd) | 538 MB | 74 MB |

Lower is better except Money exact. RTF = processing time / audio length (0.1 = 10x faster than real time). Peak RAM is the whole worker process. finance = synthetic TTS speech; the per-voice rows below show that the low-quality voices dominate its errors, so `vais1000` is the cleaner signal.

## Detail per set and condition

| Engine | Set | Cond | N | WER (95% CI) | CER | Empty out | Money exact | Spurious amount | RTF | P50 | P95 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| fintwin-pipeline-silero | finance_tts | clean | 160 | 21.8% (18.6%–25.2%) | 11.2% | 0% | 66% of 108 | 0% | 0.047 | 130 ms | 177 ms |
| fintwin-pipeline-silero | finance_tts | snr10 | 160 | 24.1% (20.5%–27.9%) | 14.5% | 0% | 63% of 108 | 0% | 0.047 | 126 ms | 185 ms |
| fintwin-pipeline-silero | finance_tts/25hours | clean | 40 | 27.0% (20.9%–33.7%) | 14.0% | 0% | 44% of 27 | 0% | 0.045 | 133 ms | 168 ms |
| fintwin-pipeline-silero | finance_tts/25hours | snr10 | 40 | 27.3% (21.0%–34.0%) | 17.8% | 0% | 44% of 27 | 0% | 0.044 | 132 ms | 185 ms |
| fintwin-pipeline-silero | finance_tts/vais1000 | clean | 40 | 5.3% (2.5%–8.1%) | 2.2% | 0% | 96% of 27 | 0% | 0.053 | 124 ms | 174 ms |
| fintwin-pipeline-silero | finance_tts/vais1000 | snr10 | 40 | 8.2% (4.7%–11.5%) | 4.0% | 0% | 93% of 27 | 0% | 0.053 | 120 ms | 193 ms |
| fintwin-pipeline-silero | finance_tts/vivos-s17 | clean | 40 | 29.3% (22.2%–36.1%) | 15.0% | 0% | 56% of 27 | 0% | 0.047 | 134 ms | 182 ms |
| fintwin-pipeline-silero | finance_tts/vivos-s17 | snr10 | 40 | 30.5% (23.5%–37.8%) | 17.1% | 0% | 59% of 27 | 0% | 0.046 | 129 ms | 176 ms |
| fintwin-pipeline-silero | finance_tts/vivos-s3 | clean | 40 | 25.8% (19.4%–31.5%) | 13.5% | 0% | 67% of 27 | 0% | 0.045 | 125 ms | 169 ms |
| fintwin-pipeline-silero | finance_tts/vivos-s3 | snr10 | 40 | 30.5% (24.0%–36.8%) | 19.2% | 0% | 56% of 27 | 0% | 0.044 | 118 ms | 178 ms |
| fintwin-pipeline-silero | fleurs_vi | clean | 200 | 10.4% (7.5%–14.0%) | 8.2% | 2% | - | - | 0.031 | 385 ms | 724 ms |
| fintwin-pipeline-silero | fleurs_vi | snr10 | 200 | 11.2% (8.4%–14.9%) | 9.2% | 2% | - | - | 0.031 | 386 ms | 708 ms |
| fintwin-pipeline-energy | finance_tts | clean | 160 | 22.7% (19.4%–26.2%) | 11.8% | 0% | 65% of 108 | 0% | 0.039 | 107 ms | 159 ms |
| fintwin-pipeline-energy | finance_tts | snr10 | 160 | 50.6% (46.1%–55.1%) | 43.3% | 8% | 35% of 108 | 2% | 0.028 | 78 ms | 129 ms |
| fintwin-pipeline-energy | finance_tts/25hours | clean | 40 | 29.0% (22.2%–35.2%) | 16.0% | 0% | 41% of 27 | 0% | 0.036 | 109 ms | 150 ms |
| fintwin-pipeline-energy | finance_tts/25hours | snr10 | 40 | 50.1% (41.4%–57.1%) | 40.9% | 5% | 26% of 27 | 0% | 0.027 | 77 ms | 127 ms |
| fintwin-pipeline-energy | finance_tts/vais1000 | clean | 40 | 6.2% (3.3%–9.2%) | 2.3% | 0% | 96% of 27 | 0% | 0.040 | 101 ms | 132 ms |
| fintwin-pipeline-energy | finance_tts/vais1000 | snr10 | 40 | 29.0% (21.9%–36.6%) | 24.6% | 2% | 56% of 27 | 8% | 0.035 | 81 ms | 142 ms |
| fintwin-pipeline-energy | finance_tts/vivos-s17 | clean | 40 | 29.9% (22.3%–36.8%) | 15.5% | 0% | 56% of 27 | 0% | 0.039 | 115 ms | 168 ms |
| fintwin-pipeline-energy | finance_tts/vivos-s17 | snr10 | 40 | 61.3% (51.2%–70.1%) | 52.2% | 8% | 30% of 27 | 0% | 0.026 | 77 ms | 124 ms |
| fintwin-pipeline-energy | finance_tts/vivos-s3 | clean | 40 | 25.8% (19.7%–31.5%) | 13.5% | 0% | 67% of 27 | 0% | 0.040 | 108 ms | 148 ms |
| fintwin-pipeline-energy | finance_tts/vivos-s3 | snr10 | 40 | 61.9% (52.3%–71.2%) | 55.5% | 15% | 30% of 27 | 0% | 0.024 | 77 ms | 129 ms |
| fintwin-pipeline-energy | fleurs_vi | clean | 200 | 14.8% (11.4%–19.0%) | 13.0% | 2% | - | - | 0.024 | 299 ms | 540 ms |
| fintwin-pipeline-energy | fleurs_vi | snr10 | 200 | 22.6% (18.5%–27.4%) | 20.8% | 2% | - | - | 0.021 | 264 ms | 526 ms |

## No-speech inputs (hallucination)

- **fintwin-pipeline-silero**: 0% of 4 clips produced text. Examples: —
- **fintwin-pipeline-energy**: 0% of 4 clips produced text. Examples: —

## Money failures (finance set, clean)

- **fintwin-pipeline-silero** (finance_tts): F29_vais1000 → “bà cụ có mua được không” parsed []; F02_25hours → “tôi mua điện thoại hai người lăm triệu ngày được không” parsed []; F03_25hours → “nếu trả gấp mười hai tháng tâm phí hai chiều vào thì đầu ngày một tháng mười hai thì sao” parsed []; F05_25hours → “tôi mua máy hai năm chừng được không” parsed []; F09_25hours → “tôi muốn giữ đủ người làm chứng dự phòng” parsed []; F11_25hours → “tôi đang âm bà trừ” parsed []
- **fintwin-pipeline-silero** (finance_tts/25hours): 
- **fintwin-pipeline-silero** (finance_tts/vais1000): 
- **fintwin-pipeline-silero** (finance_tts/vivos-s17): 
- **fintwin-pipeline-silero** (finance_tts/vivos-s3): 
- **fintwin-pipeline-energy** (finance_tts): F29_vais1000 → “bà cụ có mua được không” parsed []; F02_25hours → “tôi mua điện thoại hai người lăm triệu một ngày được không” parsed []; F03_25hours → “nếu trả gấp mười hai tháng tăng phí hai chiều vào thì đầu ngày một tháng mười hai thì sao” parsed []; F05_25hours → “tôi mua máy hai năm chiều được không” parsed []; F09_25hours → “tôi muốn giữ đủ người làm chứng dự phòng” parsed []; F11_25hours → “tôi đang âm bà” parsed []
- **fintwin-pipeline-energy** (finance_tts/25hours): 
- **fintwin-pipeline-energy** (finance_tts/vais1000): 
- **fintwin-pipeline-energy** (finance_tts/vivos-s17): 
- **fintwin-pipeline-energy** (finance_tts/vivos-s3): 

## Engines

| Engine | Source | Notes | License | Load |
|---|---|---|---|---|
| fintwin-pipeline-silero | fintwin.voice pipeline + sherpa-onnx asr-models/sherpa-onnx-zipformer-vi-int8-2025-04-20 | shipped path: fintwin.voice Silero VAD crop + zipformer-vi-int8 greedy | Apache-2.0 + MIT | 3.7 s |
| fintwin-pipeline-energy | fintwin.voice pipeline + sherpa-onnx asr-models/sherpa-onnx-zipformer-vi-int8-2025-04-20 | shipped path with the dependency-free energy VAD fallback | Apache-2.0 | 3.7 s |

Limitations: N is small; FLEURS is read news-style speech, not app commands; finance_tts is synthetic TTS speech; noise is synthetic white noise; one CPU; offline (non-streaming) decoding. Re-run on the target device before deciding.
