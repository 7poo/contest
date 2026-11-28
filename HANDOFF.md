# Handoff log

Newest entry on top. See `AGENTS.md` ("Handoff log") for what belongs here. Each entry: what changed, the exact test/lint command run and its result, what's left or blocked.

## 2026-11-28 — B03 PostgreSQL persistence: schema fix, repository, seed (BE)

Changed (scope: `docs/release-plan-be.md` B03.1-B03.4 only, nothing in B04+):
- B03.1 bug fix in `services/api/fintwin/db_schema.py` and the matching `db/migrations/versions/0001_initial.py`: dropped the redundant plain `ForeignKey(...)` on `scenarios.snapshot_id`, `drafts.base_snapshot_id`, `plans.draft_id`, `plans.previous_plan_id`, and `idempotency.draft_id` — each of those columns is already covered by a composite `ForeignKeyConstraint` targeting the same table/column (e.g. `fk_scenarios_snapshot_owner`). Kept `plans.draft_id`'s `unique=True` (the real one-plan-per-draft invariant) and every composite FK/`UniqueConstraint`/`CheckConstraint` untouched. Edited revision `0001_initial` in place rather than adding `0002` because it had never been applied to any real/shared database yet.
- B03.3 new `services/api/fintwin/repository.py`: `confirm_plan()` preserves the exact atomicity invariant the SQLite `confirm_plan` in `app.py` already has — insert `plans` + flip `drafts.status` + record `idempotency` receipt + write `audit_events`, all inside one transaction the caller opens with `engine.begin()`. Raises typed exceptions (`DraftNotFound`, `DraftNotPending`, `StaleSnapshot`, `IdempotencyKeyConflict`) instead of silently succeeding; also added `list_plans()`.
- B03.4 new `services/api/fintwin/seed.py`: `seed_demo_session()` inserts one synthetic (non-real) demo session/snapshot/cashflow_items/goals matching the frozen 35M/15M/8M/12M fixture; idempotent per `session_id` (second call is a no-op, verified by test). Module docstring records the TTL/cleanup policy for demo sessions and drafts (24h session TTL, short draft pending window, never delete rows a committed plan references) — policy only, no sweeper implemented yet.
- New `tests/test_db.py` (skipped without `FINTWIN_POSTGRES_URL`, same pattern as the existing `tests/test_postgres_schema.py`): atomic commit writes exactly one plan+draft-status+idempotency+audit row; replay of the same idempotency key does not insert a second plan; the same key reused for a different draft is rejected and writes nothing; a stale `base_version` is rejected and writes nothing; a draft from another session is rejected; the demo seed is idempotent and matches the frozen fixture numbers.
- Updated `docs/codemap.md`'s PostgreSQL schema section and shared-state table to point at the new line numbers after the FK fix, and to list `repository.py`/`seed.py` as writers of the Postgres store (still **not** called by `app.py`).
- Did **not** touch `app.py`, `compose.yaml`, or any Dockerfile — wiring the live API routes to this store is B04, and the public Compose Postgres service is B02.3; both are explicitly out of this slice's scope and are now unblocked by this migration/schema existing.

Verified (real evidence, not assumed):
- Docker/Postgres reality check: Docker Desktop 29.3.0 + Compose v5.1.0 **are** usable in this environment (unlike the 2026-11-27 entry where the engine pipe was unavailable). Used the already-present, isolated `compose.pgtest.yaml` (not `compose.yaml`) to run everything below against a real PostgreSQL 16 container, per B03.3's own instruction not to treat SQLite as equivalent proof of transaction/locking behavior.
- `uv run --frozen --extra dev python -m pytest -q` (host, SQLite/no Postgres) — 12 passed, 7 skipped (the new Postgres-only tests skip cleanly), 1 pre-existing warning.
- `uv run --frozen --extra dev ruff check .` (host) — all checks passed.
- `docker compose -f compose.pgtest.yaml up -d db` then `docker compose -f compose.pgtest.yaml run --rm migrate` — exit 0, fresh DB; `psql \dt` showed all 9 target tables + `alembic_version`. Ran `migrate` a second time — exit 0, no-op (idempotent).
- `docker compose -f compose.pgtest.yaml run --rm --build api-tests` (Dockerfile.api `test` stage, includes `tests/test_db.py` and `tests/test_postgres_schema.py`) — **19 passed**, 1 pre-existing warning, against the real Postgres container.
- Seeded a demo session via `seed_demo_session()`, ran `docker compose -f compose.pgtest.yaml restart db`, waited for healthy, then `psql` read back `financial_snapshots` for that id — `balance_vnd=35000000`, `reserve_vnd=15000000` survived the restart.
- Tore down the isolated test stack with `docker compose -f compose.pgtest.yaml down -v` afterward (its own throwaway volume, not the demo `compose.yaml` SQLite volume) and re-ran host pytest/ruff clean.

Left/blocked:
- `app.py` still runs entirely on SQLite; B04 must switch session/profile/plan routes to `repository.py`/`seed.py` before G2 evidence can move past PARTIAL.
- `compose.yaml`'s own Postgres service + migrate job (B02.3) is still not built — it was explicitly deferred until this migration existed, and is out of this slice's file scope (`compose.yaml` is not touched here). The release plan's own B03 check ("docker compose up -d; thử restart db/api và đọc lại plan" through the live compose stack) can only be run once B02.3/B04 land; what's verified above is the isolated `compose.pgtest.yaml` equivalent.
- No `audit_events` reader/query surface exists yet (B07.4 is where audit read/report work belongs); `repository.py` only writes it today.
- Per the coordinating session's instruction, did not run `git add`/`git commit` — all changes above are unstaged in the working tree for central review.

## 2026-11-28 — BE/FE Docker demo slice (parallel agents, root review)

Changed: two coding agents implemented `Dockerfile.api`, `.dockerignore`, `services/web/`, `Dockerfile.web`; root added `compose.yaml`, Docker instructions to `README.md`, checked boxes for verified B02/F01/F08 subtasks in the three-role plans, and added measured evidence to `docs/release-gates.md`. Root reviewed Dockerfiles, FE API client and Nginx config and ran integrated smoke. Compose intentionally uses a named SQLite volume for this first slice, not the planned PostgreSQL store. No existing user research/architecture edits were overwritten.

Verified: `docker compose config --quiet` — exit 0; `docker compose up --build -d` — API/web images built, API healthy, web running; `docker compose --profile test run --rm --build api-tests` — 11 passed, 1 warning; through `http://127.0.0.1:8080/`, web HTTP 200 and authenticated `/api/tools/safe-to-spend` returned 12,000,000 VND with matching snapshot; `npm test` — 1 passed; `npm run typecheck` — pass; `npm run build` — pass; `uv run --frozen --extra dev python -m pytest -q` — 11 passed, 1 warning; `uv run --frozen --extra dev ruff check .` — pass; `git diff --check` — exit 0 (line-ending warnings only).

Left/blocked: B01 contract finalization, PostgreSQL/Alembic migration, profile draft/confirm, finance recurrence/optimizer, FE workspace/voice/confirmation, AI adapter/evals, CI web/Docker gate, HTTPS public release. B02/F01/F08 are partial despite checked subtasks. Docker Compose stack remains running locally for review.

## 2026-11-28 — Chi tiết release plan theo BE/Finance, FE, AI và Docker

Changed: rewrote `docs/release-plan-be.md`, `docs/release-plan-fe.md`, `docs/release-plan-ai.md` into major steps with numbered subtasks, dependencies, planned files, verification commands, pass criteria and cross-role handoffs. Chose Docker multi-stage API/web images, Compose PostgreSQL + migration job + API + web + test profile, and Docker build as a release gate. Added proposed `/readyz` and plan draft shape to `docs/api-contract.md`. No Dockerfile/Compose or application behavior was implemented in this documentation slice; previous uncommitted files were preserved.

Verified: `uv run --frozen --extra dev python -m pytest -q` — 11 passed, 1 Starlette/httpx warning; `uv run --frozen --extra dev ruff check .` — all checks passed; local Markdown link check across README, contract and three plans — 0 broken links. `docker compose version` — v5.1.0; `docker version --format '{{.Client.Version}}'` — client 29.3.0 but command exited 1 because Docker Desktop Linux Engine pipe was unavailable. No image build was run.

Left/blocked: implementation of B01–B10, F01–F09 and A01–A07, including Dockerfiles and Compose. Start Docker Engine before the first real build; provider credentials and HTTPS host are also needed for live voice/public gates. Do not mark G3–G6 PASS before measured evidence.

## 2026-11-28 — Công nghệ chờ người dùng chốt

Changed: marked all three `docs/release-plan-{be,fe,ai}.md` files as provisional proposals, because the user requested technology recommendations before locking the role plans. Reviewed current official documentation for GPT-Live/WebRTC, Vite, SQLAlchemy/Alembic, SciPy, Playwright and hosting options; no implementation or release gate changed.

Verified: `uv run --frozen --extra dev python -m pytest -q` — 11 passed, 1 Starlette/httpx deprecation warning; `uv run --frozen --extra dev ruff check .` — all checks passed.

Left/blocked: wait for the user's stack choices, budget/provider access and intended deployment constraints before converting proposed BE/FE/AI steps into committed role assignments and milestones.

## 2026-11-28 — Release planning (BE/DB, FE, AI)

Changed: created `docs/release-plan-be.md`, `docs/release-plan-fe.md`, `docs/release-plan-ai.md` with chosen stack, current/target DB contents, granular implementation steps, instructions and verifiable outcomes; added proposed v0.2 routes to `docs/api-contract.md`; linked plans from `README.md` and marked `docs/demo-plan.md` as an earlier demo reference. The three plan files and contract are docs only; no endpoint, migration or UI was implemented. Existing uncommitted architecture/research/release-gate edits were left in place.

Verified: `uv run --frozen --extra dev python -m pytest -q` — 11 passed, 1 existing Starlette/httpx deprecation warning; `uv run --frozen --extra dev ruff check .` — all checks passed; `git diff --check` — no whitespace errors (Git emitted line-ending conversion warnings).

Left/blocked: B01 contract schemas/test, PostgreSQL migration, profile draft confirmation, optimizer, web app, provider adapter and public HTTPS deployment remain release work. `docs/release-gates.md` was not changed because no new gate was measured.

<!-- Example:
## 2026-11-27 — Backend/data
Changed: wired safe_to_spend into /plan endpoint.
Verified: `uv run --frozen --extra dev python -m pytest -q` — 16 passed.
Left/blocked: rate limiting (G2) not started.
-->
