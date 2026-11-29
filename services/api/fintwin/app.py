"""API spine wired to the PostgreSQL release schema via repository.py/db_schema.py/seed.py (B04).

Every write still follows draft -> explicit UI confirmation -> idempotent DB
transaction -> receipt (AGENTS.md). The old direct-write `PATCH /profile`
route is gone; profile edits go through `POST /profile/drafts` +
`POST /profile/drafts/{id}/confirm`, exactly like plan drafts.

Storage: this module talks to the SQLAlchemy Core tables in `db_schema.py`
through a single `Engine`. In production/integration that engine points at
PostgreSQL via `FINTWIN_POSTGRES_URL` (or `FINTWIN_DATABASE_URL`). For local,
zero-config dev and for this module's own fast tests, no Postgres is
required: the same table definitions also work against a SQLite file
(`FINTWIN_DB_PATH`, default `./fintwin.db`), which is how `tests/test_api.py`
proves routing/validation/ownership behavior without Docker. SQLite is never
treated as proof of PostgreSQL locking/transaction semantics -- that proof is
`tests/test_db.py` and `tests/test_postgres_schema.py` against a real
PostgreSQL container (see `compose.pgtest.yaml`).

Known migration note: a `fintwin.db` file created by the *old* raw-sqlite3
schema (pre-B04) is not compatible with the SQLAlchemy tables below (same
table names, different columns). Point `FINTWIN_DB_PATH` at a fresh file
rather than hand-editing or deleting the old one from the shell (protected
by `scripts/harness/block-protected-writes.sh`; see AGENTS.md).
"""

import hashlib
import os
import time
from collections import defaultdict, deque
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any, Literal
from uuid import uuid4

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import Engine, create_engine, select
from sqlalchemy.engine import Connection, Row

from .db_schema import cashflow_items, drafts, financial_snapshots, goals, metadata, plans, sessions
from .finance import CashItem, Snapshot, safe_to_spend, simulate_purchase
from .forecasting import forecast_cashflow
from .optimizer import GoalSpec, optimize_goals
from .personalization import compute_priority_hint, fetch_draft_history
from .repository import (
    DraftNotFound,
    DraftNotPending,
    IdempotencyKeyConflict,
    ScenarioMismatch,
    ScenarioNotFound,
    StaleSnapshot,
    confirm_plan,
    confirm_profile_draft,
    create_scenario,
    get_scenario,
    get_scenarios_for_comparison,
    list_plans,
    write_audit_event,
)
from .seed import seed_demo_session
from .semantic.registry import SemanticLayerError, query_metric

PROFILE_DRAFT_TTL = timedelta(minutes=30)
PLAN_DRAFT_TTL = timedelta(minutes=30)
MAX_VND = 100_000_000_000  # bounded ceiling so a bad/untrusted amount can't silently pass through
MAX_HORIZON = timedelta(days=365 * 10)
MAX_ITEMS = 200
MAX_GOALS = 50


class SafeSpendRequest(BaseModel):
    horizon_date: date


class FinancialSummaryRequest(BaseModel):
    horizon_date: date


class OptimizeGoalsRequest(BaseModel):
    horizon_date: date


class QueryMetricRequest(BaseModel):
    """v0.3 contract shape (IL01 wiring): forwarded almost verbatim into
    `semantic.registry.query_metric()`, which owns every domain-specific
    validation (metric membership, per-metric filter allowlist, category
    enum, period/compare syntax) -- this model only gates the raw shape,
    the same division of labor `query_metric()`'s own internal
    `_MetricRequestShape` already uses.
    """

    metric: str
    filters: dict[str, str] = Field(default_factory=dict)
    period: str
    compare: str | None = None


class ForecastCashflowRequest(BaseModel):
    horizon_date: date


class CompareOptionsRequest(BaseModel):
    scenario_ids: list[str] = Field(min_length=2, max_length=5)
    horizon_date: date

    @model_validator(mode="after")
    def _distinct_scenarios(self) -> "CompareOptionsRequest":
        if len(set(self.scenario_ids)) != len(self.scenario_ids):
            raise ValueError("scenario_ids must be distinct")
        return self


class PurchaseRequest(BaseModel):
    # strict=True on every VND field: untrusted callers (voice transcript,
    # uploaded CSV, OCR, model output) must send a real JSON integer, never a
    # numeric string -- Pydantic's default lax mode would silently coerce
    # "25000000" to 25000000, which is exactly the kind of untrusted-input
    # laxness AGENTS.md's server-boundary-validation invariant forbids.
    amount_vnd: int = Field(gt=0, le=MAX_VND, strict=True)
    payment_type: str
    purchase_date: date
    horizon_date: date
    term_months: int | None = Field(default=None, ge=1, le=60, strict=True)
    total_fees_vnd: int | None = Field(default=None, ge=0, le=MAX_VND, strict=True)
    first_due_date: date | None = None


class PlanDraftRequest(BaseModel):
    """v0.2 contract shape (B07.1): a plan draft is built from an already
    computed-and-stored `scenario_id` (from `/tools/simulate-purchase` or
    `/tools/optimize-goals`), never from money fields the client re-sends.
    This is a deliberate hard cutover from the old flat `PurchaseRequest`+
    `note` body `POST /plans/drafts` used to accept -- see HANDOFF.md for
    why (no FE call site depended on the old shape yet; same precedent as
    B04 removing `PATCH /profile` outright instead of keeping two paths).
    """

    scenario_id: str = Field(min_length=1, max_length=36)
    note: str = Field(default="", max_length=500)
    base_snapshot_id: str = Field(min_length=1, max_length=36)
    base_version: int = Field(ge=1, strict=True)


class CashflowItemInput(BaseModel):
    kind: Literal["income", "expense"]
    amount_vnd: int = Field(gt=0, le=MAX_VND, strict=True)
    due_date: date
    label: str = Field(min_length=1, max_length=100)
    recurrence: Literal["none", "monthly"] = "none"
    essential: bool = False


class GoalInput(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    target_vnd: int = Field(gt=0, le=MAX_VND, strict=True)
    funded_vnd: int = Field(ge=0, le=MAX_VND, strict=True)
    deadline: date
    priority: int = Field(ge=1, le=5, strict=True)
    hard_deadline: bool = False

    @model_validator(mode="after")
    def _funded_within_target(self) -> "GoalInput":
        if self.funded_vnd > self.target_vnd:
            raise ValueError("funded_vnd must not exceed target_vnd")
        return self


class ProfileDraftRequest(BaseModel):
    """Whole-profile replacement, not a patch: client re-sends the full edited
    profile it built from a fetched snapshot (contract v0.2 "ProfileDraftRequest").
    """

    balance_vnd: int = Field(ge=0, le=MAX_VND, strict=True)
    reserve_vnd: int = Field(ge=0, le=MAX_VND, strict=True)
    as_of: date
    items: list[CashflowItemInput] = Field(default_factory=list, max_length=MAX_ITEMS)
    goals: list[GoalInput] = Field(default_factory=list, max_length=MAX_GOALS)
    base_snapshot_id: str = Field(min_length=1, max_length=36)
    base_version: int = Field(ge=1, strict=True)

    @model_validator(mode="after")
    def _bounded_calendar(self) -> "ProfileDraftRequest":
        horizon_limit = self.as_of + MAX_HORIZON
        for item in self.items:
            if item.due_date < self.as_of:
                raise ValueError("cashflow item due_date cannot precede as_of")
            if item.due_date > horizon_limit:
                raise ValueError("cashflow item due_date exceeds bounded horizon")
        for goal in self.goals:
            if goal.deadline > horizon_limit:
                raise ValueError("goal deadline exceeds bounded horizon")
        return self


class _RateLimiter:
    """Process-local sliding-window limiter (B04.1).

    Single-instance only -- adequate for the demo deployment target today,
    not a distributed rate limit. Documented as a known limitation rather
    than implied to be production-grade.
    """

    def __init__(self, *, limit: int, window_seconds: float) -> None:
        self._limit = max(1, limit)
        self._window = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        hits = self._hits[key]
        while hits and now - hits[0] > self._window:
            hits.popleft()
        if len(hits) >= self._limit:
            return False
        hits.append(now)
        return True


def _aware(value: datetime) -> datetime:
    """SQLite round-trips DateTime(timezone=True) as a naive datetime; treat
    a naive value as UTC (the only timezone this app ever writes) instead of
    letting a naive/aware comparison raise."""
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _database_url(explicit: str | None) -> str:
    resolved = (
        explicit
        or os.environ.get("FINTWIN_DATABASE_URL")
        or os.environ.get("FINTWIN_POSTGRES_URL")
    )
    if resolved:
        return resolved
    db_path = os.environ.get("FINTWIN_DB_PATH", "./fintwin.db")
    return f"sqlite+pysqlite:///{db_path}"


def create_app(database_url: str | None = None) -> FastAPI:
    engine: Engine = create_engine(_database_url(database_url), future=True)
    metadata.create_all(engine, checkfirst=True)

    app = FastAPI(title="FinTwin Live API", version="0.2.0")

    # Real gap found during the F04 workspace slice (see HANDOFF.md): this
    # app had no CORS handling at all, which only worked in dev/Docker
    # because a same-origin proxy (Vite's dev proxy, or Nginx in Compose)
    # sat in front. A direct cross-origin FE deploy would fail without this.
    # Origin is env-configurable (never a wildcard with credentialed
    # requests) so a public deploy can set it to its real FE origin.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[os.environ.get("FINTWIN_WEB_ORIGIN", "http://localhost:5173")],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    rate_limiter = _RateLimiter(
        limit=int(os.environ.get("FINTWIN_DEMO_SESSION_RATE_LIMIT", "20")),
        window_seconds=float(os.environ.get("FINTWIN_DEMO_SESSION_RATE_WINDOW_S", "60")),
    )

    @contextmanager
    def db():
        connection = engine.connect()
        try:
            yield connection
        finally:
            connection.close()

    def _record_audit(
        event_type: str,
        session_id: str,
        *,
        object_id: str | None = None,
        metadata: dict[str, object] | None = None,
    ) -> None:
        """Write one `audit_events` row in its own, already-committed
        transaction (B07.4). Used from an `except` block *after* a main
        transaction (e.g. `confirm_plan`) has already raised and rolled
        back -- writing the audit row inside that same transaction would
        undo it along with everything else, so a conflict/not-found
        rejection is always audited here instead, separately.
        """
        with engine.begin() as connection:
            write_audit_event(
                connection,
                session_id=session_id,
                event_type=event_type,
                request_id=str(uuid4()),
                object_id=object_id,
                metadata=metadata,
            )

    def current_session(authorization: str | None = Header(default=None)) -> Row:
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(status_code=401, detail="bearer token required")
        token = authorization.removeprefix("Bearer ")
        digest = hashlib.sha256(token.encode()).hexdigest()
        with db() as connection:
            row = connection.execute(
                select(sessions).where(sessions.c.token_hash == digest)
            ).first()
        if row is None:
            raise HTTPException(status_code=401, detail="invalid session")
        if row.status != "active" or _aware(row.expires_at) <= datetime.now(UTC):
            raise HTTPException(status_code=401, detail="session expired")
        return row

    def _load_profile(connection: Connection, session_id: str) -> dict[str, Any]:
        session_row = connection.execute(
            select(sessions.c.version, sessions.c.current_snapshot_id).where(
                sessions.c.id == session_id
            )
        ).one()
        snapshot_row = connection.execute(
            select(financial_snapshots).where(
                financial_snapshots.c.id == session_row.current_snapshot_id
            )
        ).one()
        item_rows = connection.execute(
            select(cashflow_items).where(cashflow_items.c.snapshot_id == snapshot_row.id)
        ).all()
        goal_rows = connection.execute(
            select(goals).where(goals.c.snapshot_id == snapshot_row.id)
        ).all()
        return {
            "snapshot_id": snapshot_row.id,
            "version": session_row.version,
            "as_of": snapshot_row.as_of_date.isoformat(),
            "balance_vnd": snapshot_row.balance_vnd,
            "reserve_vnd": snapshot_row.reserve_vnd,
            "items": [
                {
                    "kind": r.kind,
                    "amount_vnd": r.amount_vnd,
                    "due_date": r.due_date.isoformat(),
                    "recurrence": r.recurrence,
                    "essential": r.essential,
                    "label": r.label,
                }
                for r in item_rows
            ],
            "goals": [
                {
                    # B06: a stable id a goal-optimizer result can key its
                    # per-goal `allocation`/`unmet_goals` entries on. Additive
                    # only -- `GoalInput` (the profile-draft request shape)
                    # still never accepts an `id` field, since goal ids are
                    # always server-generated on confirm, never client-chosen.
                    "id": g.id,
                    "name": g.name,
                    "target_vnd": g.target_vnd,
                    "funded_vnd": g.funded_vnd,
                    "deadline": g.deadline.isoformat(),
                    "priority": g.priority,
                    "hard_deadline": g.hard_deadline,
                }
                for g in goal_rows
            ],
        }

    def _finance_snapshot(profile: dict[str, Any]) -> Snapshot:
        # B05.1 fix: carry `recurrence` through into the engine's CashItem so
        # a stored "monthly" row actually repeats every month up to whatever
        # horizon a caller asks for, instead of firing only once on its own
        # due_date (the documented gap -- see HANDOFF.md's B04 entry and
        # docs/release-plan-be.md B05.1). Expansion itself happens once, in
        # `finance.cashflow()`/`_occurrences()`, not duplicated here.
        items = tuple(
            CashItem(
                date.fromisoformat(it["due_date"]),
                it["amount_vnd"] if it["kind"] == "income" else -it["amount_vnd"],
                it["label"],
                it.get("recurrence", "none"),
            )
            for it in profile["items"]
        )
        return Snapshot(
            profile["snapshot_id"],
            date.fromisoformat(profile["as_of"]),
            profile["balance_vnd"],
            profile["reserve_vnd"],
            items,
        )

    def _simulate(snapshot: Snapshot, request: PurchaseRequest) -> dict:
        try:
            return simulate_purchase(snapshot, **request.model_dump(exclude={"note"}))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.post("/demo/session")
    def create_demo_session(request: Request):
        client_key = request.client.host if request.client else "unknown"
        if not rate_limiter.allow(client_key):
            raise HTTPException(status_code=429, detail="too many session requests; slow down")
        session_id, snapshot_id = str(uuid4()), str(uuid4())
        with engine.begin() as connection:
            result = seed_demo_session(connection, session_id=session_id, snapshot_id=snapshot_id)
        return {
            "session_id": result.session_id,
            "token": result.token,
            "snapshot_id": result.snapshot_id,
            "version": result.version,
        }

    @app.get("/profile")
    def get_profile(session: Annotated[Row, Depends(current_session)]):
        with db() as connection:
            return _load_profile(connection, session.id)

    @app.post("/tools/safe-to-spend")
    def safe_spend(request: SafeSpendRequest, session: Annotated[Row, Depends(current_session)]):
        with db() as connection:
            profile = _load_profile(connection, session.id)
        try:
            return safe_to_spend(_finance_snapshot(profile), request.horizon_date)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/tools/financial-summary")
    def financial_summary(
        request: FinancialSummaryRequest, session: Annotated[Row, Depends(current_session)]
    ):
        with db() as connection:
            profile = _load_profile(connection, session.id)
        try:
            result = safe_to_spend(_finance_snapshot(profile), request.horizon_date)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {
            "snapshot_id": result["snapshot_id"],
            "as_of": profile["as_of"],
            "balance_vnd": profile["balance_vnd"],
            "reserve_vnd": result["reserve_vnd"],
            "available_vnd": result["available_vnd"],
            "shortfall_vnd": result["shortfall_vnd"],
            "minimum_balance_vnd": result["minimum_balance_vnd"],
            "series": result["series"],
        }

    @app.post("/tools/simulate-purchase")
    def simulate(request: PurchaseRequest, session: Annotated[Row, Depends(current_session)]):
        with db() as connection:
            profile = _load_profile(connection, session.id)
        result = _simulate(_finance_snapshot(profile), request)
        # B05.3: persist every simulation as a `scenarios` row so a later turn
        # can reference "that scenario" by id (e.g. via /tools/compare-options)
        # instead of re-sending every parameter. Only ever reached after
        # `_simulate` has validated the request -- an invalid request (e.g. a
        # missing installment fee) 422s above and nothing is stored.
        assumptions = request.model_dump(mode="json")
        with engine.begin() as connection:
            scenario = create_scenario(
                connection,
                session_id=session.id,
                snapshot_id=profile["snapshot_id"],
                kind="purchase",
                assumptions=assumptions,
                result=result,
            )
        return {
            "scenario_id": scenario.scenario_id,
            "snapshot_id": scenario.snapshot_id,
            "assumptions": scenario.assumptions,
            "result": scenario.result,
            "created_at": scenario.created_at,
        }

    @app.post("/tools/compare-options")
    def compare_options(
        request: CompareOptionsRequest, session: Annotated[Row, Depends(current_session)]
    ):
        try:
            with db() as connection:
                records = get_scenarios_for_comparison(
                    connection,
                    session_id=session.id,
                    scenario_ids=request.scenario_ids,
                    horizon_date=request.horizon_date.isoformat(),
                )
        except ScenarioNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ScenarioMismatch as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {
            "snapshot_id": records[0].snapshot_id,
            "horizon_date": request.horizon_date.isoformat(),
            "options": [
                {
                    "scenario_id": record.scenario_id,
                    "assumptions": record.assumptions,
                    "result": record.result,
                    "created_at": record.created_at,
                }
                for record in records
            ],
            "assumptions_note": (
                "Compares scenarios already simulated and stored for this "
                "session, snapshot and horizon; no compound interest, "
                "prepayment, or loan-contract modeling (see "
                "docs/api-contract.md)."
            ),
        }

    @app.post("/tools/optimize-goals")
    def optimize_goals_route(
        request: OptimizeGoalsRequest, session: Annotated[Row, Depends(current_session)]
    ):
        with db() as connection:
            profile = _load_profile(connection, session.id)
            # IL04: read-only personalization signal from this session's own
            # draft history (committed/cancelled profile/plan/restore
            # drafts) -- reuses the same open connection `_load_profile`
            # just used, no extra round trip. `compute_priority_hint([])`
            # is `{}`, which `optimizer._apply_priority_hint` treats
            # identically to `None` (`not {}` is `True`, same branch), so a
            # session with no optimize-style draft history yet gets exactly
            # today's behavior -- see HANDOFF.md/this slice's report.
            history = fetch_draft_history(connection, session_id=session.id)
        snapshot = _finance_snapshot(profile)
        priority_hint = compute_priority_hint(history)
        goal_specs = [
            GoalSpec(
                goal_id=g["id"],
                name=g["name"],
                target_vnd=g["target_vnd"],
                funded_vnd=g["funded_vnd"],
                deadline=date.fromisoformat(g["deadline"]),
                priority=g["priority"],
                hard_deadline=g["hard_deadline"],
            )
            for g in profile["goals"]
        ]
        try:
            result = optimize_goals(snapshot, goal_specs, request.horizon_date, priority_hint)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        # B06.3: persisted as a `kind='optimization'` scenario (the
        # `scenarios` table's CHECK constraint already allows this kind,
        # see db_schema.py) using the *same* assumptions key name
        # (`horizon_date`) /tools/simulate-purchase stores, so
        # `/tools/compare-options`'s existing same-session/snapshot/horizon
        # matching needs no changes to compare an optimization against a
        # purchase scenario.
        assumptions = {
            "horizon_date": request.horizon_date.isoformat(),
            "goal_ids": [g.goal_id for g in goal_specs],
        }
        with engine.begin() as connection:
            scenario = create_scenario(
                connection,
                session_id=session.id,
                snapshot_id=profile["snapshot_id"],
                kind="optimization",
                assumptions=assumptions,
                result=result,
            )
        return {
            "scenario_id": scenario.scenario_id,
            "snapshot_id": scenario.snapshot_id,
            "assumptions": scenario.assumptions,
            "result": scenario.result,
            "created_at": scenario.created_at,
        }

    @app.post("/tools/query-metric")
    def query_metric_route(
        request: QueryMetricRequest, session: Annotated[Row, Depends(current_session)]
    ):
        """IL01 wiring (v0.3). Read-only -- `db()`/`engine.connect()` only,
        never `engine.begin()`, never a `repository.py` write function.
        `metric`/`filters`/`period`/`compare` are forwarded as-is to
        `semantic.registry.query_metric()`, which owns every domain
        validation (unknown metric, filter not allowed for this metric,
        unknown category, malformed period/compare) and raises a
        `SemanticLayerError` (a `ValueError` subclass) for any of them --
        mapped to 422 here exactly like every other tool route maps a
        `ValueError` from `finance.py`/`optimizer.py`. `session_id` comes
        only from the authenticated session, never the request body. This
        is not a tool-confirm route: the result is display/explanation
        input only and is never committed anywhere.
        """
        try:
            with db() as connection:
                result = query_metric(
                    connection,
                    session.id,
                    request.metric,
                    request.filters,
                    request.period,
                    request.compare,
                )
        except SemanticLayerError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {
            "session_id": result.session_id,
            "snapshot_id": result.snapshot_id,
            "metric": result.metric,
            "value": result.value,
            "unit": result.unit,
            "period": result.period,
            "period_start": result.period_start,
            "period_end": result.period_end,
            "filters": result.filters,
            "compare_period": result.compare_period,
            "compare_value": result.compare_value,
            "delta": result.delta,
        }

    @app.post("/tools/forecast-cashflow")
    def forecast_cashflow_route(
        request: ForecastCashflowRequest, session: Annotated[Row, Depends(current_session)]
    ):
        """IL02 wiring (v0.3). Read-only -- `db()`/`engine.connect()` only,
        no scenario/plan row written. Unlike `/tools/simulate-purchase`,
        this result is not persisted for later reference by id: neither
        IL02's own file list nor the v0.3 contract propose a stored
        reference for a forecast, so none is added here. `session_id`
        comes only from the authenticated session. Not a tool-confirm
        route: display/explanation input only, never committed.
        """
        with db() as connection:
            profile = _load_profile(connection, session.id)
        try:
            result = forecast_cashflow(_finance_snapshot(profile), request.horizon_date)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {
            "snapshot_id": result.snapshot_id,
            "as_of": result.as_of.isoformat(),
            "horizon_date": result.horizon_date.isoformat(),
            "basis": result.basis,
            "series": [
                {
                    "date": point.date.isoformat(),
                    "median_vnd": point.median_vnd,
                    "p10_vnd": point.p10_vnd,
                    "p90_vnd": point.p90_vnd,
                }
                for point in result.series
            ],
        }

    @app.post("/profile/drafts")
    def create_profile_draft(
        request: ProfileDraftRequest, session: Annotated[Row, Depends(current_session)]
    ):
        with db() as connection:
            profile = _load_profile(connection, session.id)
        if (
            request.base_snapshot_id != profile["snapshot_id"]
            or request.base_version != profile["version"]
        ):
            raise HTTPException(
                status_code=409,
                detail="base snapshot/version is stale; refetch GET /profile and retry",
            )
        preview = {
            "as_of": request.as_of.isoformat(),
            "balance_vnd": request.balance_vnd,
            "reserve_vnd": request.reserve_vnd,
            "items": [item.model_dump(mode="json") for item in request.items],
            "goals": [goal.model_dump(mode="json") for goal in request.goals],
        }
        draft_id = str(uuid4())
        now = datetime.now(UTC)
        with engine.begin() as connection:
            connection.execute(
                drafts.insert().values(
                    id=draft_id,
                    session_id=session.id,
                    base_snapshot_id=request.base_snapshot_id,
                    base_version=request.base_version,
                    kind="profile",
                    result_json=preview,
                    status="pending",
                    created_at=now,
                    expires_at=now + PROFILE_DRAFT_TTL,
                )
            )
        return {
            "draft_id": draft_id,
            "status": "pending",
            "base_snapshot_id": request.base_snapshot_id,
            "base_version": request.base_version,
            "preview": preview,
        }

    @app.post("/profile/drafts/{draft_id}/confirm")
    def confirm_profile_draft_route(
        draft_id: str,
        session: Annotated[Row, Depends(current_session)],
        idempotency_key: str | None = Header(default=None),
    ):
        if not idempotency_key or len(idempotency_key) > 128:
            raise HTTPException(status_code=400, detail="Idempotency-Key required (max 128 chars)")
        try:
            with engine.begin() as connection:
                receipt = confirm_profile_draft(
                    connection,
                    session_id=session.id,
                    draft_id=draft_id,
                    idempotency_key=idempotency_key,
                    request_id=str(uuid4()),
                )
        except DraftNotFound as exc:
            _record_audit(
                "profile.confirm_rejected",
                session.id,
                object_id=draft_id,
                metadata={"reason": "draft_not_found"},
            )
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except DraftNotPending as exc:
            _record_audit(
                "profile.confirm_rejected",
                session.id,
                object_id=draft_id,
                metadata={"reason": "draft_not_pending"},
            )
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except StaleSnapshot as exc:
            _record_audit(
                "profile.confirm_rejected",
                session.id,
                object_id=draft_id,
                metadata={"reason": "stale_snapshot"},
            )
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except IdempotencyKeyConflict as exc:
            _record_audit(
                "profile.confirm_rejected",
                session.id,
                object_id=draft_id,
                metadata={"reason": "idempotency_key_conflict"},
            )
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {
            "draft_id": receipt.draft_id,
            "status": receipt.status,
            "version": receipt.version,
            "profile_snapshot_id": receipt.profile_snapshot_id,
            "committed_at": receipt.committed_at,
        }

    @app.post("/plans/drafts")
    def create_plan_draft(
        request: PlanDraftRequest, session: Annotated[Row, Depends(current_session)]
    ):
        """B07.1: recompute from the *current* snapshot/scenario, pin
        `base_version`, store as pending, return a preview. The request
        never carries a money field -- only `scenario_id` (an already
        validated/stored `/tools/simulate-purchase` or
        `/tools/optimize-goals` result) plus `base_snapshot_id`/
        `base_version` -- so there is nothing here for an untrusted caller
        to tamper with; the preview is always re-derived server-side from
        the stored scenario, never from client-resent amounts. This route
        only ever creates a draft -- confirming one is a separate route
        that requires an explicit `Idempotency-Key` from an explicit UI
        confirm tap, never reachable from a model tool call alone.
        """
        with db() as connection:
            profile = _load_profile(connection, session.id)
        if (
            request.base_snapshot_id != profile["snapshot_id"]
            or request.base_version != profile["version"]
        ):
            _record_audit(
                "plan.draft_rejected", session.id, metadata={"reason": "stale_snapshot"}
            )
            raise HTTPException(
                status_code=409,
                detail="base snapshot/version is stale; refetch GET /profile and retry",
            )
        try:
            with db() as connection:
                scenario = get_scenario(
                    connection, session_id=session.id, scenario_id=request.scenario_id
                )
        except ScenarioNotFound as exc:
            _record_audit(
                "plan.draft_rejected",
                session.id,
                object_id=request.scenario_id,
                metadata={"reason": "scenario_not_found"},
            )
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if scenario.snapshot_id != profile["snapshot_id"]:
            _record_audit(
                "plan.draft_rejected",
                session.id,
                object_id=scenario.scenario_id,
                metadata={"reason": "scenario_snapshot_mismatch"},
            )
            raise HTTPException(
                status_code=409,
                detail="scenario was computed against a different snapshot; recreate it",
            )

        preview = {
            "scenario_id": scenario.scenario_id,
            "scenario_kind": scenario.kind,
            "assumptions": scenario.assumptions,
            "result": scenario.result,
            "note": request.note,
        }
        draft_id = str(uuid4())
        now = datetime.now(UTC)
        with engine.begin() as connection:
            connection.execute(
                drafts.insert().values(
                    id=draft_id,
                    session_id=session.id,
                    base_snapshot_id=request.base_snapshot_id,
                    base_version=request.base_version,
                    kind="plan",
                    result_json=scenario.result,
                    status="pending",
                    created_at=now,
                    expires_at=now + PLAN_DRAFT_TTL,
                )
            )
            write_audit_event(
                connection,
                session_id=session.id,
                event_type="plan.draft_created",
                request_id=str(uuid4()),
                object_id=draft_id,
                metadata={"scenario_id": scenario.scenario_id, "scenario_kind": scenario.kind},
            )
        return {
            "draft_id": draft_id,
            "status": "pending",
            "base_snapshot_id": request.base_snapshot_id,
            "base_version": request.base_version,
            "preview": preview,
        }

    @app.post("/plans/{plan_id}/restore-drafts")
    def restore_plan_draft(plan_id: str, session: Annotated[Row, Depends(current_session)]):
        """B07.3: create a new *pending* draft from an existing committed
        plan belonging to the caller's session -- never someone else's
        (404, not revealing existence). The restored draft is pinned to the
        *current* snapshot/version (not the old plan's), so it still has to
        pass the normal stale-snapshot check and an explicit confirm tap
        (with a fresh Idempotency-Key) to actually become a new plan
        version. The old plan row is never mutated: `confirm_plan` inserts
        a brand-new `plans` row with `previous_plan_id` pointing back at it
        (plans are append-only, per `docs/codemap.md`).
        """
        with db() as connection:
            profile = _load_profile(connection, session.id)
            plan_row = connection.execute(
                select(plans.c.id, plans.c.result_json).where(
                    plans.c.id == plan_id, plans.c.session_id == session.id
                )
            ).first()
        if plan_row is None:
            _record_audit(
                "plan.restore_rejected",
                session.id,
                object_id=plan_id,
                metadata={"reason": "plan_not_found"},
            )
            raise HTTPException(status_code=404, detail="plan not found")

        draft_id = str(uuid4())
        now = datetime.now(UTC)
        with engine.begin() as connection:
            connection.execute(
                drafts.insert().values(
                    id=draft_id,
                    session_id=session.id,
                    base_snapshot_id=profile["snapshot_id"],
                    base_version=profile["version"],
                    kind="restore",
                    result_json={"result": plan_row.result_json, "previous_plan_id": plan_row.id},
                    status="pending",
                    created_at=now,
                    expires_at=now + PLAN_DRAFT_TTL,
                )
            )
            write_audit_event(
                connection,
                session_id=session.id,
                event_type="plan.restore_draft_created",
                request_id=str(uuid4()),
                object_id=draft_id,
                metadata={"previous_plan_id": plan_row.id},
            )
        return {
            "draft_id": draft_id,
            "status": "pending",
            "base_snapshot_id": profile["snapshot_id"],
            "base_version": profile["version"],
            "preview": plan_row.result_json,
        }

    @app.post("/plans/{draft_id}/confirm")
    def confirm_plan_route(
        draft_id: str,
        session: Annotated[Row, Depends(current_session)],
        idempotency_key: str | None = Header(default=None),
    ):
        if not idempotency_key or len(idempotency_key) > 128:
            raise HTTPException(status_code=400, detail="Idempotency-Key required (max 128 chars)")
        try:
            with engine.begin() as connection:
                receipt = confirm_plan(
                    connection,
                    session_id=session.id,
                    draft_id=draft_id,
                    idempotency_key=idempotency_key,
                    request_id=str(uuid4()),
                )
        except DraftNotFound as exc:
            _record_audit(
                "plan.confirm_rejected",
                session.id,
                object_id=draft_id,
                metadata={"reason": "draft_not_found"},
            )
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except DraftNotPending as exc:
            _record_audit(
                "plan.confirm_rejected",
                session.id,
                object_id=draft_id,
                metadata={"reason": "draft_not_pending"},
            )
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except StaleSnapshot as exc:
            _record_audit(
                "plan.confirm_rejected",
                session.id,
                object_id=draft_id,
                metadata={"reason": "stale_snapshot"},
            )
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except IdempotencyKeyConflict as exc:
            _record_audit(
                "plan.confirm_rejected",
                session.id,
                object_id=draft_id,
                metadata={"reason": "idempotency_key_conflict"},
            )
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {
            "plan_id": receipt.plan_id,
            "draft_id": receipt.draft_id,
            "status": receipt.status,
            "version": receipt.version,
            "committed_at": receipt.committed_at,
        }

    @app.get("/plans")
    def list_plans_route(session: Annotated[Row, Depends(current_session)]):
        with db() as connection:
            return {"plans": list_plans(connection, session_id=session.id)}

    return app


app = create_app()
