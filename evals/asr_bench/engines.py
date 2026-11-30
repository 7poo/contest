"""ASR engines under test. Each one: download(), load(threads) -> transcribe(float32 16 kHz) -> str.

All engines run on CPU, greedy decoding, Vietnamese forced where the engine supports a language
flag, so latency and accuracy are compared on the same footing.
"""

from __future__ import annotations

import tarfile
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
MODELS = HERE / "models"
SR = 16000
SHERPA_URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{}.tar.bz2"
VOICE_VAD = HERE.parents[1] / "models" / "voice" / "silero_vad.onnx"


@dataclass
class Engine:
    name: str
    kind: str  # sherpa-transducer | sherpa-moonshine | faster-whisper | fintwin-pipeline
    source: str  # sherpa archive name or Hugging Face repo id
    note: str = ""
    license: str = ""
    options: dict = field(default_factory=dict)
    default: bool = True

    @property
    def path(self) -> Path:
        return MODELS / self.source.replace("/", "__")

    # ------------------------------------------------------------ download
    def download(self) -> str:
        """Fetch the model if missing; return a revision string for the report."""
        if self.kind == "fintwin-pipeline":
            Engine("tmp", "sherpa-transducer", self.source).download()
            if not VOICE_VAD.is_file():
                raise FileNotFoundError(f"{VOICE_VAD} missing: run python -m fintwin.voice.fetch_models")
            return f"fintwin.voice pipeline + sherpa-onnx asr-models/{self.source}"
        if self.kind.startswith("sherpa"):
            if not self.path.exists():
                MODELS.mkdir(parents=True, exist_ok=True)
                archive = MODELS / f"{self.source}.tar.bz2"
                print(f"  downloading {self.source} ...", flush=True)
                urllib.request.urlretrieve(SHERPA_URL.format(self.source), archive)
                with tarfile.open(archive, "r:bz2") as tar:
                    tar.extractall(MODELS, filter="data")
                archive.unlink()
                extracted = MODELS / self.source
                if extracted != self.path:
                    extracted.rename(self.path)
            return f"sherpa-onnx release asr-models/{self.source}"
        from huggingface_hub import HfApi, snapshot_download

        sha = HfApi().model_info(self.source).sha
        snapshot_download(self.source, revision=sha, local_dir=self.path)
        return f"hf:{self.source}@{sha[:10]}"

    def disk_mb(self) -> float:
        files = [p for p in self.path.rglob("*") if p.is_file() and ".cache" not in p.parts]
        used = [p for p in files if self._used_file(p)]
        return round(sum(p.stat().st_size for p in used) / 2**20, 1)

    def _used_file(self, p: Path) -> bool:
        if self.kind == "faster-whisper":
            return True
        if self.kind == "fintwin-pipeline":
            return Engine("tmp", "sherpa-transducer", self.source)._used_file(p)
        if p.suffix not in (".onnx", ".ort"):
            return p.name == "tokens.txt"
        return p in self._onnx_files().values()

    def _onnx_files(self) -> dict[str, Path]:
        onnx = sorted([*self.path.rglob("*.onnx"), *self.path.rglob("*.ort")])
        int8 = self.options.get("int8", True)

        def pick(prefix: str) -> Path:
            cands = [p for p in onnx if p.name.startswith(prefix)]
            pref = [p for p in cands if (".int8." in p.name) == int8]
            chosen = (pref or cands)
            if not chosen:
                raise FileNotFoundError(f"{prefix}*.onnx not found in {self.path}")
            return chosen[0]

        if self.kind == "sherpa-transducer":
            return {k: pick(k) for k in ("encoder", "decoder", "joiner")}
        if self.kind == "sherpa-moonshine":
            merged = [p for p in onnx if "merged" in p.name]
            if merged:  # Moonshine v2 layout: encoder_model.ort + decoder_model_merged.ort
                return {"encoder": pick("encoder"), "merged_decoder": merged[0]}
            keys = ("preprocess", "encode", "uncached_decode", "cached_decode")
            return {k: pick(k) for k in keys}
        return {}

    # ------------------------------------------------------------ load
    def load(self, threads: int):
        if self.kind == "faster-whisper":
            return _FasterWhisper(self.path, threads, self.options)
        if self.kind == "fintwin-pipeline":
            return _ProductionPipeline(self.path, threads, self.options)
        return _Sherpa(self, threads)


class _Sherpa:
    def __init__(self, eng: Engine, threads: int):
        import sherpa_onnx

        f = eng._onnx_files()
        tokens = str(next(eng.path.rglob("tokens.txt")))
        decoding = eng.options.get("decoding", "greedy_search")
        common = {"tokens": tokens, "num_threads": threads, "decoding_method": decoding}
        extra = {}
        if eng.options.get("hotwords"):
            extra = _hotword_args(eng.path, eng.options["hotwords"], eng.options.get("hw_score", 1.5))
            common["decoding_method"] = "modified_beam_search"
        if eng.kind == "sherpa-transducer":
            self.rec = sherpa_onnx.OfflineRecognizer.from_transducer(**extra,
                encoder=str(f["encoder"]), decoder=str(f["decoder"]), joiner=str(f["joiner"]),
                sample_rate=SR, feature_dim=80, max_active_paths=eng.options.get("beam", 4),
                **common,
            )
        elif "merged_decoder" in f:
            self.rec = sherpa_onnx.OfflineRecognizer.from_moonshine_v2(
                encoder=str(f["encoder"]), decoder=str(f["merged_decoder"]), **common,
            )
        else:
            self.rec = sherpa_onnx.OfflineRecognizer.from_moonshine(
                preprocessor=str(f["preprocess"]), encoder=str(f["encode"]),
                uncached_decoder=str(f["uncached_decode"]),
                cached_decoder=str(f["cached_decode"]), **common,
            )

    def transcribe(self, audio: np.ndarray) -> str:
        s = self.rec.create_stream()
        s.accept_waveform(SR, audio)
        self.rec.decode_stream(s)
        # Some BPE vocabularies leak the SentencePiece word marker; it is not a real character.
        return s.result.text.replace("▁", " ").strip()


def _hotword_args(model_dir: Path, words: list[str], score: float) -> dict:
    """sherpa-onnx contextual biasing needs the BPE vocab exported from bpe.model."""
    import sentencepiece as spm

    vocab = model_dir / "bpe.vocab"
    if not vocab.exists():
        sp = spm.SentencePieceProcessor(model_file=str(model_dir / "bpe.model"))
        lines = [f"{sp.id_to_piece(i)}\t{sp.get_score(i)}" for i in range(sp.get_piece_size())]
        vocab.write_text("\n".join(lines) + "\n", encoding="utf-8")
    hw = model_dir / "hotwords.txt"
    hw.write_text("\n".join(words) + "\n", encoding="utf-8")
    return {"hotwords_file": str(hw), "hotwords_score": score, "modeling_unit": "bpe",
            "bpe_vocab": str(vocab)}


FINANCE_HOTWORDS = ["TRIỆU", "NGHÌN", "TRĂM", "TỶ", "MƯƠI", "LĂM", "RƯỠI", "PHẨY", "CỦ",
                    "TRẢ GÓP", "DỰ PHÒNG", "KỲ LƯƠNG", "TIẾT KIỆM"]


class _ProductionPipeline:
    """The exact code path POST /voice/transcribe runs (decode -> VAD crop -> STT)."""

    def __init__(self, path: Path, threads: int, options: dict):
        import sys

        sys.path.insert(0, str(HERE.parents[1] / "services" / "api"))
        from fintwin.voice import audio
        from fintwin.voice.pipeline import VoiceInputPipeline
        from fintwin.voice.stt import EnergyDetector, SherpaTransducerRecognizer, SileroDetector

        self._audio = audio
        detector = (SileroDetector(VOICE_VAD) if options.get("vad", "silero") == "silero"
                    else EnergyDetector())
        self.pipeline = VoiceInputPipeline(SherpaTransducerRecognizer(path, threads), detector)

    def transcribe(self, samples: np.ndarray) -> str:
        try:
            return self.pipeline.process(self._audio.encode_wav(samples)).transcript
        except self._audio.AudioRejected:
            # The route refuses >30 s (3/200 FLEURS clips); count it as empty output, honestly.
            return ""


class _FasterWhisper:
    def __init__(self, path: Path, threads: int, options: dict):
        from faster_whisper import WhisperModel

        self.opts = dict(options)
        compute = self.opts.pop("compute_type", "int8")
        self.model = WhisperModel(str(path), device="cpu", compute_type=compute,
                                  cpu_threads=threads)

    def transcribe(self, audio: np.ndarray) -> str:
        segs, _ = self.model.transcribe(
            audio, language="vi", task="transcribe", beam_size=1, best_of=1,
            condition_on_previous_text=False, without_timestamps=True,
            vad_filter=self.opts.get("vad_filter", False),
        )
        return " ".join(s.text.strip() for s in segs).strip()


ENGINES: dict[str, Engine] = {e.name: e for e in [
    Engine("zipformer-vi-30m-int8", "sherpa-transducer",
           "sherpa-onnx-zipformer-vi-30M-int8-2026-02-09",
           note="Zipformer RNNT 30M, 6000 h (hynt/Zipformer-30M-RNNT-6000h), int8",
           license="CC-BY-NC-ND-4.0 (non-commercial)"),
    Engine("zipformer-vi-int8", "sherpa-transducer", "sherpa-onnx-zipformer-vi-int8-2025-04-20",
           note="Zipformer RNNT, ~70k h pseudo-label (zzasdf/viet_iter3_pseudo_label), int8",
           license="Apache-2.0"),
    Engine("moonshine-base-vi-q", "sherpa-moonshine",
           "sherpa-onnx-moonshine-base-vi-quantized-2026-02-27",
           note="Moonshine v2 base, Vietnamese, quantized",
           license="Moonshine Community License (non-commercial)"),
    Engine("phowhisper-base-int8", "faster-whisper", "diepho/PhoWhisper-base-ct2",
           note="PhoWhisper-base, third-party CT2 conversion, int8", license="BSD-3 (PhoWhisper)",
           options={"compute_type": "int8"}),
    Engine("phowhisper-small-int8", "faster-whisper", "mad1999/pho-whisper-small-ct2",
           note="PhoWhisper-small, third-party CT2 conversion, int8", license="BSD-3 (PhoWhisper)",
           options={"compute_type": "int8"}),
    Engine("phowhisper-small-int8-vad", "faster-whisper", "mad1999/pho-whisper-small-ct2",
           note="same + Silero VAD filter (faster-whisper built-in)", license="BSD-3 + MIT",
           options={"compute_type": "int8", "vad_filter": True}),
    Engine("zipformer-vi-int8-beam4", "sherpa-transducer",
           "sherpa-onnx-zipformer-vi-int8-2025-04-20",
           note="zipformer-vi-int8 with modified_beam_search (4 paths)", license="Apache-2.0",
           options={"decoding": "modified_beam_search", "beam": 4}, default=False),
    Engine("zipformer-vi-int8-hotwords", "sherpa-transducer",
           "sherpa-onnx-zipformer-vi-int8-2025-04-20",
           note="beam 4 + finance hotwords (TRIỆU, NGHÌN, TRĂM, ...) score 1.5", license="Apache-2.0",
           options={"beam": 4, "hotwords": FINANCE_HOTWORDS}, default=False),
    Engine("fintwin-pipeline-silero", "fintwin-pipeline", "sherpa-onnx-zipformer-vi-int8-2025-04-20",
           note="shipped path: fintwin.voice Silero VAD crop + zipformer-vi-int8 greedy",
           license="Apache-2.0 + MIT", options={"vad": "silero"}, default=False),
    Engine("fintwin-pipeline-energy", "fintwin-pipeline", "sherpa-onnx-zipformer-vi-int8-2025-04-20",
           note="shipped path with the dependency-free energy VAD fallback",
           license="Apache-2.0", options={"vad": "energy"}, default=False),
    Engine("whisper-small-int8", "faster-whisper", "Systran/faster-whisper-small",
           note="baseline: original multilingual Whisper small", license="MIT",
           options={"compute_type": "int8"}),
]}
