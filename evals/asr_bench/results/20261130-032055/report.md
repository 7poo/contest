# Vietnamese ASR benchmark — 20261130-032055

Machine: AMD64 Family 23 Model 96 Stepping 1, AuthenticAMD · Windows-11-10.0.26300-SP0 · 6 logical CPUs · 4 threads per engine · CPU only.
Sets (N utterances): {'finance_tts': 160, 'fleurs_vi': 200, 'no_speech': 4}. Conditions: clean, snr10.
Versions: {'sherpa-onnx': '2.0.3', 'faster-whisper': '1.2.1', 'ctranslate2': '4.9.1', 'onnxruntime': '1.32.0', 'jiwer': '4.0.0'}.

## Overview

| Engine | WER FLEURS clean | WER FLEURS SNR10 | WER finance | Money exact | Money exact (vais1000) | Hallucination (no speech) | RTF | P95 latency | Peak RAM | Disk |
|---|---|---|---|---|---|---|---|---|---|---|
| zipformer-vi-int8 | 7.7% | 8.5% | 21.8% | 66% | 96% | 100% | 0.028 | 187 ms (short cmd) | 1010 MB | 74 MB |
| zipformer-vi-int8-beam4 | 7.8% | 8.4% | 20.5% | 69% | 96% | 100% | 0.034 | 193 ms (short cmd) | 1009 MB | 74 MB |
| zipformer-vi-int8-hotwords | 7.9% | 8.4% | 20.2% | 69% | 93% | 100% | 0.034 | 195 ms (short cmd) | 1013 MB | 74 MB |
| fintwin-pipeline-silero | FAILED — see console output | | | | | | | | | |
| fintwin-pipeline-energy | FAILED — see console output | | | | | | | | | |

Lower is better except Money exact. RTF = processing time / audio length (0.1 = 10x faster than real time). Peak RAM is the whole worker process. finance = synthetic TTS speech; the per-voice rows below show that the low-quality voices dominate its errors, so `vais1000` is the cleaner signal.

## Detail per set and condition

| Engine | Set | Cond | N | WER (95% CI) | CER | Empty out | Money exact | Spurious amount | RTF | P50 | P95 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| zipformer-vi-int8 | finance_tts | clean | 160 | 21.8% (18.7%–25.3%) | 11.1% | 0% | 66% of 108 | 0% | 0.045 | 121 ms | 187 ms |
| zipformer-vi-int8 | finance_tts | snr10 | 160 | 24.3% (20.9%–27.9%) | 14.5% | 0% | 60% of 108 | 0% | 0.042 | 114 ms | 162 ms |
| zipformer-vi-int8 | finance_tts/25hours | clean | 40 | 28.4% (21.4%–35.0%) | 15.2% | 0% | 41% of 27 | 0% | 0.039 | 118 ms | 148 ms |
| zipformer-vi-int8 | finance_tts/25hours | snr10 | 40 | 28.2% (22.4%–34.4%) | 18.2% | 0% | 41% of 27 | 0% | 0.039 | 113 ms | 161 ms |
| zipformer-vi-int8 | finance_tts/vais1000 | clean | 40 | 5.9% (3.1%–8.8%) | 2.3% | 0% | 96% of 27 | 0% | 0.049 | 113 ms | 188 ms |
| zipformer-vi-int8 | finance_tts/vais1000 | snr10 | 40 | 8.2% (4.4%–12.2%) | 4.2% | 0% | 89% of 27 | 0% | 0.047 | 119 ms | 147 ms |
| zipformer-vi-int8 | finance_tts/vivos-s17 | clean | 40 | 27.9% (21.1%–34.6%) | 13.9% | 0% | 59% of 27 | 0% | 0.045 | 121 ms | 190 ms |
| zipformer-vi-int8 | finance_tts/vivos-s17 | snr10 | 40 | 29.9% (23.3%–36.2%) | 15.6% | 0% | 56% of 27 | 0% | 0.041 | 116 ms | 166 ms |
| zipformer-vi-int8 | finance_tts/vivos-s3 | clean | 40 | 25.2% (19.6%–31.4%) | 13.2% | 0% | 67% of 27 | 0% | 0.049 | 136 ms | 183 ms |
| zipformer-vi-int8 | finance_tts/vivos-s3 | snr10 | 40 | 30.8% (24.9%–37.8%) | 20.1% | 0% | 56% of 27 | 0% | 0.041 | 109 ms | 163 ms |
| zipformer-vi-int8 | fleurs_vi | clean | 200 | 7.7% (6.7%–8.9%) | 5.3% | 0% | - | - | 0.028 | 344 ms | 605 ms |
| zipformer-vi-int8 | fleurs_vi | snr10 | 200 | 8.5% (7.4%–9.7%) | 6.1% | 0% | - | - | 0.027 | 325 ms | 600 ms |
| zipformer-vi-int8-beam4 | finance_tts | clean | 160 | 20.5% (17.5%–23.7%) | 10.1% | 0% | 69% of 108 | 0% | 0.047 | 120 ms | 193 ms |
| zipformer-vi-int8-beam4 | finance_tts | snr10 | 160 | 23.7% (20.4%–27.1%) | 13.3% | 0% | 61% of 108 | 0% | 0.045 | 120 ms | 190 ms |
| zipformer-vi-int8-beam4 | finance_tts/25hours | clean | 40 | 25.8% (19.9%–32.4%) | 13.1% | 0% | 48% of 27 | 0% | 0.046 | 134 ms | 200 ms |
| zipformer-vi-int8-beam4 | finance_tts/25hours | snr10 | 40 | 27.9% (22.4%–34.1%) | 17.5% | 0% | 41% of 27 | 0% | 0.045 | 130 ms | 197 ms |
| zipformer-vi-int8-beam4 | finance_tts/vais1000 | clean | 40 | 5.6% (2.8%–8.5%) | 2.3% | 0% | 96% of 27 | 0% | 0.053 | 124 ms | 174 ms |
| zipformer-vi-int8-beam4 | finance_tts/vais1000 | snr10 | 40 | 7.6% (4.2%–11.3%) | 3.4% | 0% | 89% of 27 | 0% | 0.045 | 106 ms | 167 ms |
| zipformer-vi-int8-beam4 | finance_tts/vivos-s17 | clean | 40 | 27.0% (20.3%–33.4%) | 13.2% | 0% | 63% of 27 | 0% | 0.045 | 115 ms | 210 ms |
| zipformer-vi-int8-beam4 | finance_tts/vivos-s17 | snr10 | 40 | 30.2% (23.2%–36.7%) | 15.5% | 0% | 56% of 27 | 0% | 0.044 | 117 ms | 217 ms |
| zipformer-vi-int8-beam4 | finance_tts/vivos-s3 | clean | 40 | 23.8% (18.4%–28.9%) | 11.7% | 0% | 70% of 27 | 0% | 0.045 | 118 ms | 173 ms |
| zipformer-vi-int8-beam4 | finance_tts/vivos-s3 | snr10 | 40 | 29.0% (22.7%–34.9%) | 16.8% | 0% | 59% of 27 | 0% | 0.045 | 126 ms | 190 ms |
| zipformer-vi-int8-beam4 | fleurs_vi | clean | 200 | 7.8% (6.8%–9.1%) | 5.1% | 0% | - | - | 0.034 | 421 ms | 723 ms |
| zipformer-vi-int8-beam4 | fleurs_vi | snr10 | 200 | 8.4% (7.2%–9.6%) | 6.0% | 0% | - | - | 0.033 | 410 ms | 741 ms |
| zipformer-vi-int8-hotwords | finance_tts | clean | 160 | 20.2% (17.2%–23.4%) | 10.0% | 0% | 69% of 108 | 0% | 0.048 | 124 ms | 195 ms |
| zipformer-vi-int8-hotwords | finance_tts | snr10 | 160 | 22.4% (19.2%–25.9%) | 12.4% | 0% | 66% of 108 | 0% | 0.045 | 120 ms | 192 ms |
| zipformer-vi-int8-hotwords | finance_tts/25hours | clean | 40 | 24.3% (18.7%–30.8%) | 12.7% | 0% | 52% of 27 | 0% | 0.049 | 143 ms | 200 ms |
| zipformer-vi-int8-hotwords | finance_tts/25hours | snr10 | 40 | 25.8% (19.9%–32.7%) | 15.3% | 0% | 48% of 27 | 0% | 0.043 | 123 ms | 189 ms |
| zipformer-vi-int8-hotwords | finance_tts/vais1000 | clean | 40 | 5.3% (2.8%–7.8%) | 2.1% | 0% | 93% of 27 | 0% | 0.051 | 115 ms | 186 ms |
| zipformer-vi-int8-hotwords | finance_tts/vais1000 | snr10 | 40 | 7.3% (4.2%–10.9%) | 3.0% | 0% | 93% of 27 | 0% | 0.050 | 113 ms | 170 ms |
| zipformer-vi-int8-hotwords | finance_tts/vivos-s17 | clean | 40 | 27.3% (20.4%–34.1%) | 13.5% | 0% | 63% of 27 | 0% | 0.045 | 117 ms | 187 ms |
| zipformer-vi-int8-hotwords | finance_tts/vivos-s17 | snr10 | 40 | 28.7% (21.7%–35.0%) | 14.9% | 0% | 59% of 27 | 0% | 0.045 | 125 ms | 179 ms |
| zipformer-vi-int8-hotwords | finance_tts/vivos-s3 | clean | 40 | 24.0% (18.5%–29.3%) | 11.9% | 0% | 70% of 27 | 0% | 0.047 | 123 ms | 187 ms |
| zipformer-vi-int8-hotwords | finance_tts/vivos-s3 | snr10 | 40 | 27.9% (21.3%–33.7%) | 16.3% | 0% | 63% of 27 | 0% | 0.045 | 120 ms | 201 ms |
| zipformer-vi-int8-hotwords | fleurs_vi | clean | 200 | 7.9% (6.8%–9.1%) | 5.2% | 0% | - | - | 0.034 | 405 ms | 752 ms |
| zipformer-vi-int8-hotwords | fleurs_vi | snr10 | 200 | 8.4% (7.2%–9.5%) | 6.0% | 0% | - | - | 0.033 | 410 ms | 751 ms |

## No-speech inputs (hallucination)

- **zipformer-vi-int8**: 100% of 4 clips produced text. Examples: “Ừ”; “Ừ”
- **zipformer-vi-int8-beam4**: 100% of 4 clips produced text. Examples: “Ừ”; “ỪM”
- **zipformer-vi-int8-hotwords**: 100% of 4 clips produced text. Examples: “Ừ”; “ỪM”

## Money failures (finance set, clean)

- **zipformer-vi-int8** (finance_tts): F29_vais1000 → “BÀ CỤ CÓ MUA ĐƯỢC KHÔNG” parsed []; F02_25hours → “TÔI MUA ĐIỆN THOẠI HAI NGƯỜI LĂM TRIỆU NGÀY ĐƯỢC KHÔNG” parsed []; F03_25hours → “NẾU TRẢ GẤP MƯỜI HAI THÁNG TĂNG PHÍ HAI CHIỀU VÀO THÌ ĐẦU NGÀY MỘT THÁNG MƯỜI HAI THÌ SAO” parsed []; F05_25hours → “TÔI MUA MÁY HAI NĂM CHỪNG ĐƯỢC KHÔNG” parsed []; F09_25hours → “TÔI MUỐN GIỮ ĐỦ NGƯỜI LÀM CHỨNG DỰ PHÒNG” parsed []; F11_25hours → “TÔI ĐANG ÂM BÀ TRỪ” parsed []
- **zipformer-vi-int8** (finance_tts/25hours): 
- **zipformer-vi-int8** (finance_tts/vais1000): 
- **zipformer-vi-int8** (finance_tts/vivos-s17): 
- **zipformer-vi-int8** (finance_tts/vivos-s3): 
- **zipformer-vi-int8-beam4** (finance_tts): F29_vais1000 → “BÀ CỤ CÓ MUA ĐƯỢC KHÔNG” parsed []; F03_25hours → “NẾU TRẢ GẤP MƯỜI HAI THÁNG TĂNG PHÍ HAI CHIỀU VÀO THÌ ĐẦU NGÀY MỘT THÁNG MƯỜI HAI THÌ SAO” parsed []; F05_25hours → “TÔI MUA MÁY HAI NĂM CHỪNG ĐƯỢC KHÔNG” parsed []; F09_25hours → “TÔI MUỐN GIỮ ĐỦ NGƯỜI LÀM CHỨNG DỰ PHÒNG” parsed []; F11_25hours → “TÔI ĐANG ÂM BÀ TRỪ” parsed []; F12_25hours → “KHÔNG PHÍ MỘT TRIỆU CHIÊN MƯỜI HAI TỶ” parsed [1000000, 12000000000]
- **zipformer-vi-int8-beam4** (finance_tts/25hours): 
- **zipformer-vi-int8-beam4** (finance_tts/vais1000): 
- **zipformer-vi-int8-beam4** (finance_tts/vivos-s17): 
- **zipformer-vi-int8-beam4** (finance_tts/vivos-s3): 
- **zipformer-vi-int8-hotwords** (finance_tts): F05_vais1000 → “TÔI MUA MÁY HAI LĂM TRIỆU ĐƯỢC KHÔNG” parsed [25000000]; F29_vais1000 → “BÀ CỤ CÓ MUA ĐƯỢC KHÔNG” parsed []; F03_25hours → “NẾU TRẢ GÓP MƯỜI HAI THÁNG TĂNG PHÍ HAI CHIỀU VÀO THÌ ĐẦU NGÀY MỘT THÁNG MƯỜI HAI THÌ SAO” parsed []; F05_25hours → “TÔI MUA MÁY HAI NĂM CHỪNG ĐƯỢC KHÔNG” parsed []; F09_25hours → “TÔI MUỐN GIỮ ĐỦ NGƯỜI LÀM CHỨNG DỰ PHÒNG” parsed []; F11_25hours → “TÔI ĐANG ÂM BÀ TRỪ” parsed []
- **zipformer-vi-int8-hotwords** (finance_tts/25hours): 
- **zipformer-vi-int8-hotwords** (finance_tts/vais1000): 
- **zipformer-vi-int8-hotwords** (finance_tts/vivos-s17): 
- **zipformer-vi-int8-hotwords** (finance_tts/vivos-s3): 

## Engines

| Engine | Source | Notes | License | Load |
|---|---|---|---|---|
| zipformer-vi-int8 | sherpa-onnx release asr-models/sherpa-onnx-zipformer-vi-int8-2025-04-20 | Zipformer RNNT, ~70k h pseudo-label (zzasdf/viet_iter3_pseudo_label), int8 | Apache-2.0 | 2.2 s |
| zipformer-vi-int8-beam4 | sherpa-onnx release asr-models/sherpa-onnx-zipformer-vi-int8-2025-04-20 | zipformer-vi-int8 with modified_beam_search (4 paths) | Apache-2.0 | 2.0 s |
| zipformer-vi-int8-hotwords | sherpa-onnx release asr-models/sherpa-onnx-zipformer-vi-int8-2025-04-20 | beam 4 + finance hotwords (TRIỆU, NGHÌN, TRĂM, ...) score 1.5 | Apache-2.0 | 2.0 s |

Limitations: N is small; FLEURS is read news-style speech, not app commands; finance_tts is synthetic TTS speech; noise is synthetic white noise; one CPU; offline (non-streaming) decoding. Re-run on the target device before deciding.
