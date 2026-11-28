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

## Directory map

- `services/api/fintwin/`: API, integer-VND finance engine, event guard.
- `tests/`: deterministic finance, security and transaction tests.
- `evals/`: voice test prompts and results template.
- `docs/`: evidence review, contracts, architecture, release gates, `codemap.md` (behavior → source + shared state).
- `.github/workflows/ci.yml`: repeatable backend gate.
- `scripts/harness/`, `.claude/`, `.codex/`: coding-agent harness (permission rules + a shared hook blocking writes to protected files/destructive git ops) — see `AGENTS.md` ("Enforcement layer").

## Key design choice

Financial calculations and commit authority are server-owned. The voice model is a replaceable interface. `docs/research-2026-11-27.md` explains the current GPT-Live/Gemini Live spike recommendation and research limits. No contest KPI is claimed as achieved until measured on the deployed build.

## Step 1 → release

Kế hoạch triển khai chi tiết được tách theo ba luồng: [Backend và DB](docs/release-plan-be.md), [Frontend](docs/release-plan-fe.md), [AI và voice](docs/release-plan-ai.md). Mỗi bước ghi cách làm và kết quả kiểm chứng; trạng thái đã đạt vẫn theo [release gates](docs/release-gates.md).

Giai đoạn mở rộng (semantic layer, forecasting, personalization, ingestion, tối ưu sâu hơn), xây trên nền B05/B06 đã có: [kiến trúc bảy tầng](docs/architecture-intelligence-layers.md) rồi [kế hoạch triển khai](docs/release-plan-intelligence.md).

## Docker demo slice

Docker Compose currently builds the FastAPI API and a React web shell. Open `http://127.0.0.1:8080/`; the web container proxies `/api` to the API container. This first slice uses an isolated SQLite database in a named Docker volume. PostgreSQL, migrations, voice, and plan confirmation UI are still release work.

```powershell
docker compose up --build -d
docker compose ps
docker compose --profile test run --rm --build api-tests
docker compose down
```

`docker compose down` keeps the demo data volume. Do not use `down -v` unless you intentionally want to discard that data.
