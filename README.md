# FinTwin Live

FinTwin Live is a local demo with a React chat workspace and a FastAPI finance backend. It includes synthetic ledger fixtures, deterministic simulations, goal optimization, plan drafts with explicit confirmation, and mic-to-text fallback verified in Chromium. Voice provider evaluation and public HTTPS deployment are tracked in [release gates](docs/release-gates.md).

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

- `services/api/fintwin/`: API, integer-VND finance engine, optimizer, data/forecast extensions, event guard.
- `services/web/`: React/Vite chat workspace, typed API client and plan confirmation; mock profile/ledger panels are not part of the product UI.
- `tests/`: deterministic finance, security and transaction tests.
- `evals/`: voice test prompts and results template.
- `docs/`: evidence review, contracts, architecture, release gates, `codemap.md` (behavior → source + shared state).
- `.github/workflows/ci.yml`: repeatable backend gate.
- `scripts/harness/`, `.claude/`, `.codex/`: coding-agent harness (permission rules + a shared hook blocking writes to protected files/destructive git ops) — see `AGENTS.md` ("Enforcement layer").

## Key design choice

See the [system architecture](docs/architecture.md) for deployment, data flow and trust boundaries.

Financial calculations and commit authority are server-owned. The voice model is a replaceable interface. `docs/research-2026-11-27.md` explains the current GPT-Live/Gemini Live spike recommendation and research limits. No contest KPI is claimed as achieved until measured on the deployed build.

## Step 1 → release

Kế hoạch triển khai chi tiết được tách theo ba luồng: [Backend và DB](docs/release-plan-be.md), [Frontend](docs/release-plan-fe.md), [AI và voice](docs/release-plan-ai.md). Mỗi bước ghi cách làm và kết quả kiểm chứng; trạng thái đã đạt vẫn theo [release gates](docs/release-gates.md).

Giai đoạn mở rộng (semantic layer, forecasting, personalization, ingestion, tối ưu sâu hơn), xây trên nền B05/B06 đã có: [kiến trúc bảy tầng](docs/architecture-intelligence-layers.md) rồi [kế hoạch triển khai](docs/release-plan-intelligence.md).

Quy trình tạo và xem dữ liệu demo tổng hợp (4 hồ sơ, 12 tháng ledger, không cần CSV/dữ liệu thật): [mock data](docs/mock-data.md).

## Docker demo slice

Docker Compose builds PostgreSQL 16, an Alembic `migrate` step, the FastAPI API and the React web workspace. Open `http://127.0.0.1:8080/`; the web container proxies `/api` to the API container. Set `FINTWIN_DEV_DB_PASSWORD` first (shell or the git-ignored `.env`). Postgres is published on `127.0.0.1:5433` (user/db `fintwin`) for local DB tools. Live voice and public deployment remain release work.

```powershell
$env:FINTWIN_DEV_DB_PASSWORD = "<local password>"   # or put it in .env
docker compose up --build -d
docker compose ps
docker compose --profile test run --rm --build api-tests
docker compose down
```

Demo data lives in the `fintwin_pg_data` volume; seed it with `POST /api/demo/session` (optionally `profile_id`, `ledger_variant`). Schema `dwh` holds a star schema (`fact_transaction` + date/category/type/dataset/account dimensions) for analytics; rebuild it after seeding with `docker compose exec db psql -U fintwin -d fintwin -c "SELECT dwh.refresh();"`. Earlier SQLite demo data stays in the unreferenced `fintwin_data_v2` volume and is not copied over. `compose.pgtest.yaml` also publishes `5433`, so stop one stack before starting the other. `docker compose down` keeps the volume. Do not use `down -v` unless you intentionally want to discard the current demo data.
