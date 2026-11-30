# FinTwin Live

Local-first development setup for the MoMo Tech Contest 2026 proposal: a deterministic finance/API backend that a future voice model will call. It is not yet a completed voice product; the agent orchestration layer, web workspace, realtime provider, goal optimizer, and cloud deployment remain release work tracked in `docs/release-gates.md`.

## Run locally

Requires Python 3.12+ and `uv` for the locked setup. A `pip install -e '.[dev]'` fallback is also available.

```powershell
uv sync --python 3.12 --frozen --extra dev
uv run --frozen uvicorn fintwin.app:app --reload
```

Open `http://127.0.0.1:8000/docs`. Start with `POST /demo/session`; use the returned token as `Authorization: Bearer <token>` for the other endpoints. The local SQLite DB is `fintwin.db` and is ignored by Git. For a clean run, set `FINTWIN_DB_PATH` to a fresh file.

```powershell
uv run --frozen --extra dev python -m pytest -q
uv run --frozen --extra dev ruff check .
powershell -ExecutionPolicy Bypass -File scripts/check.ps1
```

## Voice input (server-side Vietnamese STT)

`POST /voice/transcribe` turns one spoken Vietnamese sentence into an untrusted transcript plus VND amount candidates; the web mic button records, sends WAV, and pre-fills the text box for the user to check and send. It is optional — without the extra or the models the route answers 503 and everything else works.

```powershell
uv sync --frozen --extra dev --extra voice
uv run --frozen --extra voice python -m fintwin.voice.fetch_models   # ~75 MB into models/voice (git-ignored)
uv run --frozen --extra dev --extra voice python -m pytest -q tests/test_voice_engine.py
```

Set `FINTWIN_VOICE_PRELOAD=1` to load the model at startup. Without it, the first request pays about 2.3 s of model load; with it, the first request takes about 0.25 s. When a sentence holds an amount, the server re-reads it two cheap ways: words next to a number with a slipped tone ("bà ngàn"), and a re-decode at 0.9×/1.1× speed. If either hears a different amount, the response sets `amount_uncertain` and lists `amount_alternatives_vnd`; the assistant then asks "X hay Y?". The re-decode adds about 120 ms; turn it off with `FINTWIN_VOICE_AMOUNT_CHECK=0`. Held-out check on generated sentences and voices nobody tuned on: `evals/asr_bench/holdout.py`. Engine choice (Zipformer-vi int8 + Silero VAD, Apache-2.0/MIT, CPU) and the measurements behind it: `evals/asr_bench/DECISIONS.md`. Re-run the benchmark with `evals/asr_bench/README.md`.

### Spoken conversation

The product is a conversation, not dictation. Each spoken or typed sentence is one turn to `POST /agent/turns`. A rule-based Vietnamese planner (no LLM, no API key) handles the turn. It asks back when the amount is unclear, the unit is missing, or installment terms, fees or the first due date are missing; it never invents fees. It calls only allowlisted finance tools (there is no confirm tool) and answers from their results. The web app ends a spoken turn after a 0.9 s pause, speaks the reply, then listens again. Tap the mic while it speaks to interrupt. A plan is only saved by the confirm tap.

Spoken replies come from `POST /agent/speak` (Piper voice `vi_VN-vais1000-medium`). Its engine, `piper-tts`, is GPL-3.0, so it is not a project dependency: `scripts/run-local.ps1` adds it at run time. Fetch the voice with `uv run --frozen --extra voice python -m fintwin.voice.fetch_models --tts`. Without it, the browser's Vietnamese voice is used, or text only. Design and measurements: D14 in `evals/asr_bench/DECISIONS.md` and the quick report `docs/voice-report.md`. To check the whole loop with audio, run `evals/asr_bench/conversation.py`.

## Local run for manual testing

Starts the API and the web dev server on an empty DB in the git-ignored `.local/` folder (never `fintwin.db`). There is no seeded or synthetic data: the only data is what the app's own "Tạo phiên demo" button (`POST /demo/session`) creates.

```powershell
powershell -ExecutionPolicy Bypass -File scripts/run-local.ps1 [-Reset] [-NoVoice] [-NoTts]   # API :8000 + web :5173
```

Open `http://127.0.0.1:5173`, click "Tạo phiên demo", then use the mic. The script sets `FINTWIN_VOICE_PRELOAD=1`. `-Reset` starts from an empty DB again.

## Directory map

- `services/api/fintwin/`: API, integer-VND finance engine, event guard.
- `tests/`: deterministic finance, security and transaction tests.
- `services/api/fintwin/voice/`: voice input pipeline (WAV bounds, VAD, Vietnamese STT, amount parsing).
- `evals/`: voice test prompts and results template; `evals/asr_bench/` Vietnamese ASR benchmark + decision log.
- `docs/`: evidence review, contracts, architecture, release gates, `codemap.md` (behavior → source + shared state).
- `.github/workflows/ci.yml`: repeatable backend gate.
- `scripts/harness/`, `.claude/`, `.codex/`: coding-agent harness (permission rules + a shared hook blocking writes to protected files/destructive git ops) — see `AGENTS.md` ("Enforcement layer").

## Key design choice

Financial calculations and commit authority are server-owned. The voice model is a replaceable interface. `docs/research-2026-11-27.md` explains the current GPT-Live/Gemini Live spike recommendation and research limits. No contest KPI is claimed as achieved until measured on the deployed build.

## Step 1 → release

Kế hoạch triển khai chi tiết được tách theo ba luồng: [Backend và DB](docs/release-plan-be.md), [Frontend](docs/release-plan-fe.md), [AI và voice](docs/release-plan-ai.md). Mỗi bước ghi cách làm và kết quả kiểm chứng; trạng thái đã đạt vẫn theo [release gates](docs/release-gates.md).

## Docker demo slice

Docker Compose currently builds the FastAPI API and a React web shell. Open `http://127.0.0.1:8080/`; the web container proxies `/api` to the API container. This first slice uses an isolated SQLite database in a named Docker volume. PostgreSQL, migrations, voice, and plan confirmation UI are still release work.

```powershell
docker compose up --build -d
docker compose ps
docker compose --profile test run --rm --build api-tests
docker compose down
```

`docker compose down` keeps the demo data volume. Do not use `down -v` unless you intentionally want to discard that data.
