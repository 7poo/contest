# Vietnamese ASR benchmark — 20261130-011654

Machine: AMD64 Family 23 Model 96 Stepping 1, AuthenticAMD · Windows-11-10.0.26300-SP0 · 6 logical CPUs · 4 threads per engine · CPU only.
Sets (N utterances): {'finance_tts': 160, 'fleurs_vi': 200, 'no_speech': 4}. Conditions: clean, snr10.
Versions: {'sherpa-onnx': '2.0.3', 'faster-whisper': '1.2.1', 'ctranslate2': '4.9.1', 'onnxruntime': '1.32.0', 'jiwer': '4.0.0'}.

## Overview

| Engine | WER FLEURS clean | WER FLEURS SNR10 | WER finance | Money exact | Money exact (vais1000) | Hallucination (no speech) | RTF | P95 latency | Peak RAM | Disk |
|---|---|---|---|---|---|---|---|---|---|---|
| zipformer-vi-30m-int8 | 6.9% | 7.8% | 26.2% | 56% | 96% | 0% | 0.026 | 146 ms (short cmd) | 956 MB | 32 MB |
| zipformer-vi-int8 | 7.7% | 8.5% | 21.8% | 66% | 96% | 100% | 0.031 | 167 ms (short cmd) | 1009 MB | 74 MB |
| moonshine-base-vi-q | 9.0% | 14.7% | 29.8% | 50% | 81% | 75% | 0.095 | 278 ms (short cmd) | 574 MB | 135 MB |
| phowhisper-small-int8-vad | 9.5% | 13.7% | 30.6% | 54% | 89% | 0% | 0.227 | 2538 ms (short cmd) | 699 MB | 464 MB |
| phowhisper-small-int8 | 10.0% | 14.0% | 31.2% | 52% | 85% | 100% | 0.228 | 2490 ms (short cmd) | 699 MB | 464 MB |
| phowhisper-base-int8 | 14.4% | 20.1% | 34.4% | 44% | 85% | 100% | 0.086 | 975 ms (short cmd) | 354 MB | 278 MB |
| whisper-small-int8 | 22.5% | 31.2% | 35.3% | 40% | 48% | 75% | 0.220 | 2376 ms (short cmd) | 699 MB | 464 MB |

Lower is better except Money exact. RTF = processing time / audio length (0.1 = 10x faster than real time). Peak RAM is the whole worker process. finance = synthetic TTS speech; the per-voice rows below show that the low-quality voices dominate its errors, so `vais1000` is the cleaner signal.

## Detail per set and condition

| Engine | Set | Cond | N | WER (95% CI) | CER | Empty out | Money exact | Spurious amount | RTF | P50 | P95 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| zipformer-vi-30m-int8 | finance_tts | clean | 160 | 26.2% (22.9%–29.8%) | 12.9% | 0% | 56% of 108 | 2% | 0.032 | 84 ms | 146 ms |
| zipformer-vi-30m-int8 | finance_tts | snr10 | 160 | 26.3% (23.0%–29.5%) | 13.4% | 0% | 56% of 108 | 0% | 0.035 | 92 ms | 148 ms |
| zipformer-vi-30m-int8 | finance_tts/25hours | clean | 40 | 30.8% (24.6%–36.6%) | 16.7% | 0% | 33% of 27 | 0% | 0.033 | 97 ms | 153 ms |
| zipformer-vi-30m-int8 | finance_tts/25hours | snr10 | 40 | 32.0% (25.7%–38.0%) | 18.6% | 0% | 33% of 27 | 0% | 0.033 | 98 ms | 136 ms |
| zipformer-vi-30m-int8 | finance_tts/vais1000 | clean | 40 | 7.3% (4.0%–10.8%) | 4.3% | 0% | 96% of 27 | 0% | 0.036 | 80 ms | 143 ms |
| zipformer-vi-30m-int8 | finance_tts/vais1000 | snr10 | 40 | 7.9% (4.3%–11.4%) | 4.1% | 0% | 93% of 27 | 0% | 0.035 | 80 ms | 118 ms |
| zipformer-vi-30m-int8 | finance_tts/vivos-s17 | clean | 40 | 34.9% (27.9%–42.1%) | 15.5% | 0% | 52% of 27 | 8% | 0.028 | 81 ms | 128 ms |
| zipformer-vi-30m-int8 | finance_tts/vivos-s17 | snr10 | 40 | 34.0% (27.2%–41.1%) | 15.6% | 0% | 48% of 27 | 0% | 0.040 | 108 ms | 167 ms |
| zipformer-vi-30m-int8 | finance_tts/vivos-s3 | clean | 40 | 31.7% (24.9%–37.9%) | 15.2% | 0% | 44% of 27 | 0% | 0.031 | 81 ms | 150 ms |
| zipformer-vi-30m-int8 | finance_tts/vivos-s3 | snr10 | 40 | 31.4% (24.4%–38.8%) | 15.2% | 0% | 52% of 27 | 0% | 0.031 | 85 ms | 125 ms |
| zipformer-vi-30m-int8 | fleurs_vi | clean | 200 | 6.9% (5.9%–7.9%) | 4.1% | 0% | - | - | 0.026 | 309 ms | 595 ms |
| zipformer-vi-30m-int8 | fleurs_vi | snr10 | 200 | 7.8% (6.8%–8.7%) | 4.7% | 0% | - | - | 0.026 | 310 ms | 570 ms |
| zipformer-vi-int8 | finance_tts | clean | 160 | 21.8% (18.7%–25.3%) | 11.1% | 0% | 66% of 108 | 0% | 0.042 | 115 ms | 167 ms |
| zipformer-vi-int8 | finance_tts | snr10 | 160 | 24.3% (20.9%–27.9%) | 14.5% | 0% | 60% of 108 | 0% | 0.040 | 107 ms | 179 ms |
| zipformer-vi-int8 | finance_tts/25hours | clean | 40 | 28.4% (21.4%–35.0%) | 15.2% | 0% | 41% of 27 | 0% | 0.042 | 125 ms | 179 ms |
| zipformer-vi-int8 | finance_tts/25hours | snr10 | 40 | 28.2% (22.4%–34.4%) | 18.2% | 0% | 41% of 27 | 0% | 0.039 | 114 ms | 158 ms |
| zipformer-vi-int8 | finance_tts/vais1000 | clean | 40 | 5.9% (3.1%–8.8%) | 2.3% | 0% | 96% of 27 | 0% | 0.046 | 112 ms | 147 ms |
| zipformer-vi-int8 | finance_tts/vais1000 | snr10 | 40 | 8.2% (4.4%–12.2%) | 4.2% | 0% | 89% of 27 | 0% | 0.044 | 102 ms | 183 ms |
| zipformer-vi-int8 | finance_tts/vivos-s17 | clean | 40 | 27.9% (21.1%–34.6%) | 13.9% | 0% | 59% of 27 | 0% | 0.040 | 113 ms | 166 ms |
| zipformer-vi-int8 | finance_tts/vivos-s17 | snr10 | 40 | 29.9% (23.3%–36.2%) | 15.6% | 0% | 56% of 27 | 0% | 0.037 | 104 ms | 157 ms |
| zipformer-vi-int8 | finance_tts/vivos-s3 | clean | 40 | 25.2% (19.6%–31.4%) | 13.2% | 0% | 67% of 27 | 0% | 0.042 | 113 ms | 165 ms |
| zipformer-vi-int8 | finance_tts/vivos-s3 | snr10 | 40 | 30.8% (24.9%–37.8%) | 20.1% | 0% | 56% of 27 | 0% | 0.040 | 105 ms | 182 ms |
| zipformer-vi-int8 | fleurs_vi | clean | 200 | 7.7% (6.7%–8.9%) | 5.3% | 0% | - | - | 0.031 | 379 ms | 709 ms |
| zipformer-vi-int8 | fleurs_vi | snr10 | 200 | 8.5% (7.4%–9.7%) | 6.1% | 0% | - | - | 0.032 | 384 ms | 745 ms |
| moonshine-base-vi-q | finance_tts | clean | 160 | 29.8% (26.0%–33.8%) | 14.2% | 0% | 50% of 108 | 0% | 0.068 | 179 ms | 278 ms |
| moonshine-base-vi-q | finance_tts | snr10 | 160 | 32.1% (28.8%–35.6%) | 16.5% | 0% | 46% of 108 | 2% | 0.069 | 173 ms | 305 ms |
| moonshine-base-vi-q | finance_tts/25hours | clean | 40 | 40.5% (32.0%–49.2%) | 20.5% | 0% | 19% of 27 | 0% | 0.063 | 180 ms | 267 ms |
| moonshine-base-vi-q | finance_tts/25hours | snr10 | 40 | 40.5% (32.5%–47.5%) | 23.7% | 0% | 22% of 27 | 0% | 0.066 | 195 ms | 286 ms |
| moonshine-base-vi-q | finance_tts/vais1000 | clean | 40 | 9.4% (5.4%–13.6%) | 3.8% | 0% | 81% of 27 | 0% | 0.078 | 173 ms | 318 ms |
| moonshine-base-vi-q | finance_tts/vais1000 | snr10 | 40 | 20.2% (13.2%–26.3%) | 10.2% | 0% | 70% of 27 | 0% | 0.076 | 169 ms | 273 ms |
| moonshine-base-vi-q | finance_tts/vivos-s17 | clean | 40 | 33.1% (26.5%–40.1%) | 14.1% | 0% | 48% of 27 | 0% | 0.066 | 183 ms | 264 ms |
| moonshine-base-vi-q | finance_tts/vivos-s17 | snr10 | 40 | 33.4% (27.5%–39.3%) | 15.9% | 0% | 41% of 27 | 8% | 0.066 | 173 ms | 311 ms |
| moonshine-base-vi-q | finance_tts/vivos-s3 | clean | 40 | 36.4% (28.8%–46.5%) | 18.2% | 0% | 52% of 27 | 0% | 0.068 | 180 ms | 278 ms |
| moonshine-base-vi-q | finance_tts/vivos-s3 | snr10 | 40 | 34.3% (28.6%–40.1%) | 16.0% | 0% | 52% of 27 | 0% | 0.068 | 178 ms | 328 ms |
| moonshine-base-vi-q | fleurs_vi | clean | 200 | 9.0% (8.0%–10.1%) | 4.3% | 0% | - | - | 0.095 | 1081 ms | 2833 ms |
| moonshine-base-vi-q | fleurs_vi | snr10 | 200 | 14.7% (12.8%–16.8%) | 8.3% | 0% | - | - | 0.088 | 1006 ms | 2458 ms |
| phowhisper-base-int8 | finance_tts | clean | 160 | 34.4% (30.7%–38.3%) | 15.9% | 0% | 44% of 108 | 0% | 0.295 | 794 ms | 975 ms |
| phowhisper-base-int8 | finance_tts | snr10 | 160 | 38.6% (34.7%–42.6%) | 19.6% | 0% | 42% of 108 | 2% | 0.311 | 789 ms | 1004 ms |
| phowhisper-base-int8 | finance_tts/25hours | clean | 40 | 44.3% (37.4%–51.7%) | 22.3% | 0% | 26% of 27 | 0% | 0.270 | 789 ms | 975 ms |
| phowhisper-base-int8 | finance_tts/25hours | snr10 | 40 | 49.0% (42.3%–56.8%) | 26.8% | 0% | 19% of 27 | 0% | 0.333 | 777 ms | 1877 ms |
| phowhisper-base-int8 | finance_tts/vais1000 | clean | 40 | 11.1% (6.9%–15.8%) | 5.0% | 0% | 85% of 27 | 0% | 0.358 | 790 ms | 1047 ms |
| phowhisper-base-int8 | finance_tts/vais1000 | snr10 | 40 | 19.6% (13.7%–25.5%) | 9.5% | 0% | 78% of 27 | 0% | 0.340 | 798 ms | 907 ms |
| phowhisper-base-int8 | finance_tts/vivos-s17 | clean | 40 | 40.5% (34.4%–46.7%) | 18.0% | 0% | 33% of 27 | 0% | 0.282 | 800 ms | 926 ms |
| phowhisper-base-int8 | finance_tts/vivos-s17 | snr10 | 40 | 43.4% (36.3%–50.2%) | 20.8% | 0% | 33% of 27 | 8% | 0.282 | 797 ms | 999 ms |
| phowhisper-base-int8 | finance_tts/vivos-s3 | clean | 40 | 41.6% (35.7%–48.3%) | 18.5% | 0% | 33% of 27 | 0% | 0.283 | 792 ms | 907 ms |
| phowhisper-base-int8 | finance_tts/vivos-s3 | snr10 | 40 | 42.5% (36.5%–48.9%) | 21.4% | 0% | 37% of 27 | 0% | 0.292 | 781 ms | 998 ms |
| phowhisper-base-int8 | fleurs_vi | clean | 200 | 14.4% (12.3%–16.7%) | 8.2% | 0% | - | - | 0.086 | 1078 ms | 1495 ms |
| phowhisper-base-int8 | fleurs_vi | snr10 | 200 | 20.1% (18.1%–22.1%) | 11.7% | 0% | - | - | 0.079 | 994 ms | 1239 ms |
| phowhisper-small-int8 | finance_tts | clean | 160 | 31.2% (27.2%–35.5%) | 14.9% | 0% | 52% of 108 | 0% | 0.836 | 2302 ms | 2490 ms |
| phowhisper-small-int8 | finance_tts | snr10 | 160 | 32.7% (28.8%–36.7%) | 17.0% | 0% | 46% of 108 | 0% | 0.836 | 2304 ms | 2485 ms |
| phowhisper-small-int8 | finance_tts/25hours | clean | 40 | 41.1% (32.9%–48.7%) | 20.5% | 0% | 26% of 27 | 0% | 0.768 | 2293 ms | 2432 ms |
| phowhisper-small-int8 | finance_tts/25hours | snr10 | 40 | 42.2% (34.9%–49.5%) | 23.5% | 0% | 19% of 27 | 0% | 0.769 | 2304 ms | 2461 ms |
| phowhisper-small-int8 | finance_tts/vais1000 | clean | 40 | 8.2% (4.5%–12.5%) | 3.8% | 0% | 85% of 27 | 0% | 0.976 | 2296 ms | 2481 ms |
| phowhisper-small-int8 | finance_tts/vais1000 | snr10 | 40 | 11.4% (7.1%–15.7%) | 6.1% | 0% | 78% of 27 | 0% | 0.974 | 2291 ms | 2506 ms |
| phowhisper-small-int8 | finance_tts/vivos-s17 | clean | 40 | 39.0% (31.7%–46.4%) | 17.1% | 0% | 52% of 27 | 0% | 0.806 | 2314 ms | 2525 ms |
| phowhisper-small-int8 | finance_tts/vivos-s17 | snr10 | 40 | 40.5% (32.6%–48.0%) | 19.4% | 0% | 41% of 27 | 0% | 0.803 | 2301 ms | 2483 ms |
| phowhisper-small-int8 | finance_tts/vivos-s3 | clean | 40 | 36.4% (31.6%–41.5%) | 18.0% | 0% | 44% of 27 | 0% | 0.822 | 2304 ms | 2459 ms |
| phowhisper-small-int8 | finance_tts/vivos-s3 | snr10 | 40 | 36.7% (30.6%–43.0%) | 19.0% | 0% | 48% of 27 | 0% | 0.824 | 2319 ms | 2487 ms |
| phowhisper-small-int8 | fleurs_vi | clean | 200 | 10.0% (8.7%–11.3%) | 5.6% | 0% | - | - | 0.228 | 2891 ms | 3556 ms |
| phowhisper-small-int8 | fleurs_vi | snr10 | 200 | 14.0% (12.4%–15.7%) | 8.4% | 0% | - | - | 0.227 | 2869 ms | 3512 ms |
| phowhisper-small-int8-vad | finance_tts | clean | 160 | 30.6% (26.7%–34.7%) | 14.6% | 0% | 54% of 108 | 0% | 0.838 | 2305 ms | 2538 ms |
| phowhisper-small-int8-vad | finance_tts | snr10 | 160 | 33.1% (29.2%–37.3%) | 17.6% | 0% | 46% of 108 | 0% | 0.833 | 2286 ms | 2474 ms |
| phowhisper-small-int8-vad | finance_tts/25hours | clean | 40 | 38.1% (29.8%–45.4%) | 18.9% | 0% | 30% of 27 | 0% | 0.772 | 2299 ms | 2450 ms |
| phowhisper-small-int8-vad | finance_tts/25hours | snr10 | 40 | 42.5% (34.9%–50.0%) | 25.1% | 0% | 15% of 27 | 0% | 0.765 | 2276 ms | 2413 ms |
| phowhisper-small-int8-vad | finance_tts/vais1000 | clean | 40 | 8.2% (4.5%–12.5%) | 3.6% | 0% | 89% of 27 | 0% | 0.979 | 2302 ms | 2504 ms |
| phowhisper-small-int8-vad | finance_tts/vais1000 | snr10 | 40 | 11.4% (6.9%–15.9%) | 6.1% | 0% | 78% of 27 | 0% | 0.974 | 2289 ms | 2488 ms |
| phowhisper-small-int8-vad | finance_tts/vivos-s17 | clean | 40 | 39.0% (31.5%–46.8%) | 17.2% | 0% | 52% of 27 | 0% | 0.805 | 2299 ms | 2586 ms |
| phowhisper-small-int8-vad | finance_tts/vivos-s17 | snr10 | 40 | 41.3% (33.6%–48.7%) | 20.0% | 0% | 41% of 27 | 0% | 0.801 | 2289 ms | 2471 ms |
| phowhisper-small-int8-vad | finance_tts/vivos-s3 | clean | 40 | 37.0% (32.2%–42.6%) | 18.6% | 0% | 44% of 27 | 0% | 0.824 | 2319 ms | 2494 ms |
| phowhisper-small-int8-vad | finance_tts/vivos-s3 | snr10 | 40 | 37.0% (30.4%–43.9%) | 19.1% | 0% | 52% of 27 | 0% | 0.821 | 2301 ms | 2429 ms |
| phowhisper-small-int8-vad | fleurs_vi | clean | 200 | 9.5% (8.3%–10.8%) | 5.2% | 0% | - | - | 0.227 | 2899 ms | 3529 ms |
| phowhisper-small-int8-vad | fleurs_vi | snr10 | 200 | 13.7% (12.4%–15.2%) | 7.9% | 0% | - | - | 0.229 | 2915 ms | 3653 ms |
| whisper-small-int8 | finance_tts | clean | 160 | 35.3% (32.5%–38.6%) | 17.6% | 0% | 40% of 108 | 0% | 0.820 | 2226 ms | 2376 ms |
| whisper-small-int8 | finance_tts | snr10 | 160 | 44.1% (40.9%–47.6%) | 24.8% | 0% | 31% of 108 | 0% | 0.857 | 2238 ms | 2897 ms |
| whisper-small-int8 | finance_tts/25hours | clean | 40 | 44.9% (37.8%–50.9%) | 23.3% | 0% | 15% of 27 | 0% | 0.789 | 2239 ms | 3410 ms |
| whisper-small-int8 | finance_tts/25hours | snr10 | 40 | 53.7% (46.8%–59.5%) | 33.0% | 0% | 4% of 27 | 0% | 0.844 | 2250 ms | 4108 ms |
| whisper-small-int8 | finance_tts/vais1000 | clean | 40 | 18.5% (14.0%–22.7%) | 9.0% | 0% | 48% of 27 | 0% | 0.941 | 2218 ms | 2335 ms |
| whisper-small-int8 | finance_tts/vais1000 | snr10 | 40 | 34.3% (28.5%–40.5%) | 18.5% | 0% | 56% of 27 | 0% | 0.993 | 2236 ms | 2997 ms |
| whisper-small-int8 | finance_tts/vivos-s17 | clean | 40 | 38.1% (33.6%–42.4%) | 18.6% | 0% | 52% of 27 | 0% | 0.774 | 2221 ms | 2316 ms |
| whisper-small-int8 | finance_tts/vivos-s17 | snr10 | 40 | 39.3% (34.7%–44.5%) | 20.7% | 0% | 41% of 27 | 0% | 0.791 | 2237 ms | 2442 ms |
| whisper-small-int8 | finance_tts/vivos-s3 | clean | 40 | 39.6% (34.9%–44.0%) | 19.4% | 0% | 44% of 27 | 0% | 0.798 | 2210 ms | 2366 ms |
| whisper-small-int8 | finance_tts/vivos-s3 | snr10 | 40 | 49.0% (42.9%–56.4%) | 27.1% | 0% | 22% of 27 | 0% | 0.825 | 2237 ms | 2749 ms |
| whisper-small-int8 | fleurs_vi | clean | 200 | 22.5% (20.8%–24.4%) | 11.4% | 0% | - | - | 0.220 | 2768 ms | 3292 ms |
| whisper-small-int8 | fleurs_vi | snr10 | 200 | 31.2% (29.5%–33.1%) | 16.3% | 0% | - | - | 0.220 | 2781 ms | 3302 ms |

## No-speech inputs (hallucination)

- **zipformer-vi-30m-int8**: 0% of 4 clips produced text. Examples: “<”; “<”
- **zipformer-vi-int8**: 100% of 4 clips produced text. Examples: “Ừ”; “Ừ”
- **moonshine-base-vi-q**: 75% of 4 clips produced text. Examples: “Hẹn gặp lại các bạn trong những video tiếp theo.”; “Hẹn gặp lại các bạn trong những video tiếp theo.”
- **phowhisper-base-int8**: 100% of 4 clips produced text. Examples: “tôi không biết bây giờ có thể thực hiện được những sự kiện r”; “tuy nhiên đó là một trong những thứ rất khó khăn và thích th”
- **phowhisper-small-int8**: 100% of 4 clips produced text. Examples: “một ngày qua tôi đang tham gia một buổi làm việc với ban đầu”; “tuy nhiên không phải ai cũng có thể thực hiện điều này.”
- **phowhisper-small-int8-vad**: 0% of 4 clips produced text. Examples: —
- **whisper-small-int8**: 75% of 4 clips produced text. Examples: “Hãy subscribe cho kênh Ghiền Mì Gõ Để không bỏ lỡ những vide”; “Hãy subscribe cho kênh Ghiền Mì Gõ Để không bỏ lỡ những vide”

## Money failures (finance set, clean)

- **zipformer-vi-30m-int8** (finance_tts): F29_vais1000 → “BÀ CỤ CÓ MUA ĐƯỢC KHÔNG” parsed []; F02_25hours → “TÔI MUA ĐIỆN THOẠI HAI MƯƠI LĂM TRỪ NGÀY ĐƯỢC KHÔNG” parsed []; F03_25hours → “NẾU TRẢ GỐC HAI THÁNG TÂM PHÍ HAI CHIỀU VÀO THÌ ĐẦU NGÀY MỘT THÁNG MƯỜI HAI THÌ SAO” parsed []; F05_25hours → “TÔI MUA MÁI HAI NĂM CHỜ ĐƯỢC KHÔNG” parsed []; F09_25hours → “THÔI MUỐN GIỮ ĐỦ MƯỜI LÀM CHỨNG GIỮ PHÒNG” parsed []; F11_25hours → “TÔI ĐANG ÂM BÀ TRIỀU” parsed []
- **zipformer-vi-30m-int8** (finance_tts/25hours): 
- **zipformer-vi-30m-int8** (finance_tts/vais1000): 
- **zipformer-vi-30m-int8** (finance_tts/vivos-s17): 
- **zipformer-vi-30m-int8** (finance_tts/vivos-s3): 
- **zipformer-vi-int8** (finance_tts): F29_vais1000 → “BÀ CỤ CÓ MUA ĐƯỢC KHÔNG” parsed []; F02_25hours → “TÔI MUA ĐIỆN THOẠI HAI NGƯỜI LĂM TRIỆU NGÀY ĐƯỢC KHÔNG” parsed []; F03_25hours → “NẾU TRẢ GẤP MƯỜI HAI THÁNG TĂNG PHÍ HAI CHIỀU VÀO THÌ ĐẦU NGÀY MỘT THÁNG MƯỜI HAI THÌ SAO” parsed []; F05_25hours → “TÔI MUA MÁY HAI NĂM CHỪNG ĐƯỢC KHÔNG” parsed []; F09_25hours → “TÔI MUỐN GIỮ ĐỦ NGƯỜI LÀM CHỨNG DỰ PHÒNG” parsed []; F11_25hours → “TÔI ĐANG ÂM BÀ TRỪ” parsed []
- **zipformer-vi-int8** (finance_tts/25hours): 
- **zipformer-vi-int8** (finance_tts/vais1000): 
- **zipformer-vi-int8** (finance_tts/vivos-s17): 
- **zipformer-vi-int8** (finance_tts/vivos-s3): 
- **moonshine-base-vi-q** (finance_tts): F18_vais1000 → “mua xe máy bốn người một triệu” parsed [1000000]; F22_vais1000 → “Phí thường điên 999.000.” parsed []; F24_vais1000 → “tôi còn hài trượng tư trong phí” parsed []; F28_vais1000 → “tôi mua tay nghe một trăm lính đăm đìn” parsed []; F29_vais1000 → “ba cụ có mua được không” parsed []; F02_25hours → “tôi mua điện thoại hai người lắm trường ngày được không” parsed []
- **moonshine-base-vi-q** (finance_tts/25hours): 
- **moonshine-base-vi-q** (finance_tts/vais1000): 
- **moonshine-base-vi-q** (finance_tts/vivos-s17): 
- **moonshine-base-vi-q** (finance_tts/vivos-s3): 
- **phowhisper-base-int8** (finance_tts): F11_vais1000 → “tôi đang ở bà triệu.” parsed []; F17_vais1000 → “tôi chuyển năm trăm cà chào mẹ.” parsed []; F24_vais1000 → “tôi còn hạ triệu từ trong phí.” parsed []; F28_vais1000 → “tôi mù tai nghe một trăm linh đăm đìn.” parsed []; F02_25hours → “tôi mua điện thoại hai người lắm chứ ngày được không.” parsed []; F05_25hours → “tôi mua mãi hai năm trường được không.” parsed []
- **phowhisper-base-int8** (finance_tts/25hours): 
- **phowhisper-base-int8** (finance_tts/vais1000): 
- **phowhisper-base-int8** (finance_tts/vivos-s17): 
- **phowhisper-base-int8** (finance_tts/vivos-s3): 
- **phowhisper-small-int8** (finance_tts): F11_vais1000 → “tôi đang ở bà triệu.” parsed []; F24_vais1000 → “tôi còn hàng triệu tư trong phí.” parsed []; F28_vais1000 → “tôi mua tai nghe một trăm linh đằm đìn.” parsed []; F29_vais1000 → “ba cụ có mua được không.” parsed []; F02_25hours → “tôi mua điện thoại hại người lắm kiểu ngày được không tổ chức.” parsed []; F05_25hours → “tôi mua máy hai năm chiều được không đẹp.” parsed []
- **phowhisper-small-int8** (finance_tts/25hours): 
- **phowhisper-small-int8** (finance_tts/vais1000): 
- **phowhisper-small-int8** (finance_tts/vivos-s17): 
- **phowhisper-small-int8** (finance_tts/vivos-s3): 
- **phowhisper-small-int8-vad** (finance_tts): F11_vais1000 → “tôi đang ở bà triệu.” parsed []; F28_vais1000 → “tôi mua tai nghe một trăm linh đằm đìn.” parsed []; F29_vais1000 → “ba cụ có mua được không.” parsed []; F02_25hours → “tôi mua điện thoại hai người lắm chiếc ngàn đục không.” parsed []; F05_25hours → “tôi mua máy hai năm chiều được không.” parsed []; F08_25hours → “mùa hè mười rằm triệu ạ không hai phây năm triệu.” parsed [5000000]
- **phowhisper-small-int8-vad** (finance_tts/25hours): 
- **phowhisper-small-int8-vad** (finance_tts/vais1000): 
- **phowhisper-small-int8-vad** (finance_tts/vivos-s17): 
- **phowhisper-small-int8-vad** (finance_tts/vivos-s3): 
- **whisper-small-int8** (finance_tts): F05_vais1000 → “Tôi mua máy 2 năm triệu được không?” parsed [5000000]; F08_vais1000 → “Mũ 25 triệu à 0.2.5 triệu” parsed [25000000, 25000000]; F14_vais1000 → “tiền nhà tháng này 4 triệu dưỡi.” parsed [4000000]; F15_vais1000 → “Lương tôi 18 triệu 1 thắng.” parsed [18100000]; F16_vais1000 → “Chi tiêu ăn uống khoảng 300.000 một ngày.” parsed []; F18_vais1000 → “Mua xe máy 40 mút chiều.” parsed []
- **whisper-small-int8** (finance_tts/25hours): 
- **whisper-small-int8** (finance_tts/vais1000): 
- **whisper-small-int8** (finance_tts/vivos-s17): 
- **whisper-small-int8** (finance_tts/vivos-s3): 

## Engines

| Engine | Source | Notes | License | Load |
|---|---|---|---|---|
| zipformer-vi-30m-int8 | sherpa-onnx release asr-models/sherpa-onnx-zipformer-vi-30M-int8-2026-02-09 | Zipformer RNNT 30M, 6000 h (hynt/Zipformer-30M-RNNT-6000h), int8 | CC-BY-NC-ND-4.0 (non-commercial) | 1.5 s |
| zipformer-vi-int8 | sherpa-onnx release asr-models/sherpa-onnx-zipformer-vi-int8-2025-04-20 | Zipformer RNNT, ~70k h pseudo-label (zzasdf/viet_iter3_pseudo_label), int8 | Apache-2.0 | 2.1 s |
| moonshine-base-vi-q | sherpa-onnx release asr-models/sherpa-onnx-moonshine-base-vi-quantized-2026-02-27 | Moonshine v2 base, Vietnamese, quantized | Moonshine Community License (non-commercial) | 1.3 s |
| phowhisper-base-int8 | hf:diepho/PhoWhisper-base-ct2@1b2bbb10f8 | PhoWhisper-base, third-party CT2 conversion, int8 | BSD-3 (PhoWhisper) | 2.3 s |
| phowhisper-small-int8 | hf:mad1999/pho-whisper-small-ct2@9b086d1fca | PhoWhisper-small, third-party CT2 conversion, int8 | BSD-3 (PhoWhisper) | 2.1 s |
| phowhisper-small-int8-vad | hf:mad1999/pho-whisper-small-ct2@9b086d1fca | same + Silero VAD filter (faster-whisper built-in) | BSD-3 + MIT | 1.4 s |
| whisper-small-int8 | hf:Systran/faster-whisper-small@536b066274 | baseline: original multilingual Whisper small | MIT | 1.8 s |

Limitations: N is small; FLEURS is read news-style speech, not app commands; finance_tts is synthetic TTS speech; noise is synthetic white noise; one CPU; offline (non-streaming) decoding. Re-run on the target device before deciding.
