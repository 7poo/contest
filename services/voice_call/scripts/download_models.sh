#!/usr/bin/env bash
# Tải model STT/VAD (không commit vào git: thư mục models/ đã bị .gitignore gốc bỏ qua).
# VieNeu-TTS tự tải từ Hugging Face ở lần chạy đầu.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p models && cd models
base=https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models
if [ ! -d sherpa-onnx-zipformer-vi-int8-2025-04-20 ]; then
  curl -fSL -O "$base/sherpa-onnx-zipformer-vi-int8-2025-04-20.tar.bz2"   # Apache-2.0, ~60 MB
  tar xjf sherpa-onnx-zipformer-vi-int8-2025-04-20.tar.bz2 && rm sherpa-onnx-zipformer-vi-int8-2025-04-20.tar.bz2
fi
[ -f silero_vad.onnx ] || curl -fSL -O "$base/silero_vad.onnx"
ls -la
