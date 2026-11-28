# Handoff log

Newest entry on top. See `AGENTS.md` ("Handoff log") for what belongs here. Each entry: what changed, the exact test/lint command run and its result, what's left or blocked.

## 2026-11-28 — F01.2-F01.4 + F02 (all): FE structure, typed API client, design tokens, chat workspace shell (FE)

Changed (scope: `docs/release-plan-fe.md` F01.2-F01.4 and all of F02 only; did not touch `services/api/`, any `Dockerfile*`, `compose.yaml`, or the BE/AI release plans):

- F01.2 directory structure: `src/api/` (client.ts, types.ts, session.ts, profile.ts, tools.ts, plans.ts, realtime.ts, index.ts), `src/components/` (+ `workspace/`), `src/state/` (session.ts, chat.ts, dates.ts), `src/voice/` (types.ts, useMicDemo.ts), `src/styles/` (tokens.css, app.css), `e2e/` (layout.spec.mjs, migrated from `services/web/scripts/check-layout.mjs`, which no longer exists). Deleted the old flat `src/api.ts`/`src/api.test.ts`/`src/style.css` (superseded).
- F01.3 typed client: `src/api/client.ts` centralizes `VITE_API_BASE_URL` (defaults `/api`; `.env.example` added, documents "never a provider key in `VITE_*`"), bearer attachment, a client-side timeout (AbortController, 15s default), and maps 401/404/409/422/429/5xx to a stable `ApiErrorCode` plus a Vietnamese message; a registered `onUnauthorized` hook lets `state/session.ts` clear the stored bearer from exactly one place. `src/api/types.ts` + the endpoint modules type the full contract: v0.1 routes match what `services/api/fintwin/app.py` actually implements today (read directly from source, not assumed from the contract doc); v0.2 routes (`/profile/drafts`, `/tools/financial-summary`, `/tools/compare-options`, `/tools/optimize-goals`, `/plans/{plan_id}/restore-drafts`, `/realtime/session`, `/agent/turns`, confirm with `Idempotency-Key`) are typed per the locked "Wire shape v0.2" table in `docs/api-contract.md` and clearly doc-commented as **not implemented by the backend yet** (will 404) — added so F03+ doesn't re-derive the contract or let FE/BE shapes drift.
- F01.4 CI: added a `frontend` job to `.github/workflows/ci.yml` (existing `backend` job untouched) running `npm ci`, `npm run typecheck`, `npm test`, `npm run build` on a clean checkout — skeleton gate only, no e2e/Docker in CI.
- F02.1 tokens: `src/styles/tokens.css` rewritten with colors sampled via a Pillow pixel-read script (not eyeballed) against the native 869x1883px `docs/design-ref/*.jpg` files — e.g. the solid chat-bubble fill scanned at a dozen points converges on `#e063a7`; sample coordinates/colors are in this entry's "Verified" section below. Radius/spacing values are explicitly marked **estimated** in the CSS comments: the screenshots carry no DPR metadata, so a corner-radius pixel count can't be converted to CSS px with confidence — flagged rather than presented as measured, per the task's instruction. No MoMo logo/wordmark anywhere; mascot is an original abstract gradient orb, tone/color reference only.
- F02.2 components: `Header`, `Mascot` (gradient orb, mood-based animation), `SplashScreen` (connecting/error state is driven by the real `POST /demo/session` + `GET /profile` fetch lifecycle in `state/session.ts` — no `setTimeout` stand-in for session creation), `GreetingScreen` (suggestion chips), `ChatBubble`/`TranscriptView`, `components/workspace/{WorkspaceArea,SummaryCard}` (renders only server-returned `safe-to-spend` numbers via `Intl.NumberFormat('vi-VN')` + "đ", never recomputed), `ActionPanel` (disabled scaffold for the future draft→confirm flow — explicitly does not write anything; explained in visible text, not color alone).
- F02.3 `InputBar`: text field + send button, a mute toggle, and a mic button backed by `voice/useMicDemo.ts`. The mic button performs a **real** `getUserMedia` permission request (genuine prompt/denial, not mocked) and reflects granted/denied/unavailable; "processing"/"speaking" states are tied to the real in-flight `safe-to-spend` call in `state/chat.ts`, not an arbitrary timer standing in for backend work. A persistent "Dữ liệu demo" badge marks that there's no live scenario/draft backend behind this bar yet (voice recognition itself is F07, blocked on the AI/BE realtime adapter).
- F02.4 mobile-first single column (`.app` max-width 720px), fixed input bar respecting `env(safe-area-inset-*)`, global `button { min-height/min-width: 44px }`, `:focus-visible` outlines, `aria-label`/`aria-pressed`/`role="status"`/`role="alert"` throughout, and the reserve-shortfall warning is prefixed with a `⚠` glyph plus text (not color alone).
- Demo chat flow (`state/chat.ts`): three fixed suggestion prompts each call the real `POST /tools/safe-to-spend` with a deterministic horizon (`as_of + 30/90/365` days); free text either uses a literal `YYYY-MM-DD` the user typed or falls back to `+30` days — always a real tool call, never a fabricated number. Added `index.html`'s `<link rel="icon" href="data:,">` to stop the browser's automatic `/favicon.ico` 404 from showing up as a console error.

Verified (commands run in `services/web/` unless noted):
- `npm ci` — 127 packages, 0 vulnerabilities.
- `npm run typecheck` — exit 0 (tsc --noEmit), no errors.
- `npm test` (vitest) — **5 passed**, 0 failed (`src/api/client.test.ts`: bearer never leaks into a thrown error, 409/422/429/5xx map to distinct codes, the registered 401 handler fires once; `src/App.test.tsx`: profile-fetch failure shows the Splash retry affordance then the greeting, and picking a suggestion calls the real `/tools/safe-to-spend` and renders the server's VND-formatted amount).
- `npm run build` — `tsc --noEmit && vite build` exit 0; `dist/` is 0.59 kB HTML + 6.82 kB CSS + 239.12 kB JS (gzip 75.33 kB); grepped `dist/assets/*.js` for `sk-...`/`api_key`/`provider...key` patterns — no matches.
- Started the real backend (`uv run --frozen uvicorn fintwin.app:app --app-dir services/api --host 127.0.0.1 --port 8000`) and the FE dev server (`npm run dev`) together, then ran `WEB_URL=http://127.0.0.1:5173/ node e2e/layout.spec.mjs` — **both 375px and 1280px passed**: no horizontal overflow before/after answering, Tab reaches the primary button and Enter activates it, the full greeting→suggestion→server-answer flow renders, and all 5 action buttons on the page measured ≥44×44px at both widths. Then ran a one-off Playwright script (since deleted) that drove the same flow and asserted zero `console.error`/`pageerror`/`requestfailed` events — **0 console errors** after adding the favicon stub — and saved screenshots confirming single-column mobile layout and a sane desktop layout, both stopped afterward (ports 5173/8000 killed).
- Pixel-sample coordinates used for F02.1 colors (script used Pillow, run from repo root): `docs/design-ref/moni-chat-bubble.jpg` rows y=440-460 across x=330-780 converge on `#e063a7`/`#e064aa` (chat bubble fill — adopted as `--color-primary`); `(43,56)` and `(434,150)` on the same file and `(43,56)` on `moni-greeting-suggestions.jpg` read `#f5f4f9` (app background); `(434,885)` on `moni-greeting-suggestions.jpg` reads `#83abe8` (active topic-card tint — `--color-accent-blue`); `(434,1180-1195)` on `moni-splash.jpg` reads `#f6d6eb` (soft pink panel — `--color-surface-tint`); suggestion-chip and input-pill fills on `moni-greeting-suggestions.jpg`/`moni-chat-bubble.jpg` read solid `#ffffff`.

Left/blocked:
- F03-F09 are explicitly out of this slice (depend on backend draft/confirm, `/profile/drafts`, scenario/compare/optimize endpoints, and the realtime/text-agent routes — none exist in `services/api/fintwin/app.py` yet; see `docs/codemap.md`/`docs/release-gates.md` G2 PARTIAL). The typed v0.2 client functions exist for F03+ to use once BE ships them but will 404 against today's API.
- `ActionPanel` is a disabled scaffold only — there is no draft/confirm flow wired to it yet (F06); it never performs a write.
- Radius/spacing design tokens are visual-proportion estimates, not pixel-measured (no DPR metadata in the screenshots) — flagged in `src/styles/tokens.css` comments rather than asserted as measured.
- `--color-border`/`--color-heading`/`--color-body` are estimated neutrals (not saturated enough to distinguish from JPEG anti-aliasing noise in a pixel sample) — noted in the same CSS comments.
- Did not edit `docs/release-gates.md` — handing the measured evidence above to the coordinating session to aggregate, per instruction.
- Per the coordinating session's instruction (another agent is working in parallel in this same shared working tree), did not run `git add`/`git commit` — all changes above are unstaged in the working directory for central review.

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
