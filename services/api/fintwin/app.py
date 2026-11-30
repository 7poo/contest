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
import threading
import time
from collections import defaultdict, deque
from contextlib import contextmanager
from dataclasses import asdict
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any, Literal
from uuid import uuid4

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import Engine, create_engine, select
from sqlalchemy.engine import Connection, Row
from starlette.concurrency import run_in_threadpool

from .agent.conversation import Facts, RulePlanner
from .agent.nlu import add_months
from .agent.state import StateStore
from .agent.tools import ToolError, ToolRouter
from .db_schema import cashflow_items, drafts, financial_snapshots, goals, metadata, plans, sessions
from .events import UI_TYPES, UiEvent
from .finance import CashItem, Snapshot, safe_to_spend, simulate_purchase
from .optimizer import GoalSpec, optimize_goals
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
from .voice.audio import MAX_BYTES as VOICE_MAX_BYTES
from .voice.audio import AudioRejected
from .voice.stt import VoiceUnavailable
from .voice.tts import TtsUnavailable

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


class AgentTurnRequest(BaseModel):
    """POST /agent/turns: one user turn as text (typed, or a transcript from /voice/transcribe).

    ``heard_alternatives_vnd`` are the other amounts the speech recognizer heard
    (``amount_alternatives_vnd`` from /voice/transcribe). They are untrusted and only ever make
    the assistant ask "X hay Y?"; they are never used as an amount on their own.
    """

    model_config = ConfigDict(extra="forbid")
    input_text: str = Field(min_length=1, max_length=500)
    heard_alternatives_vnd: list[Annotated[int, Field(gt=0, le=MAX_VND, strict=True)]] = Field(
        default_factory=list, max_length=3
    )
    # The text is a speech transcript: unclear turns are asked again instead of answered with help.
    from_voice: bool = Field(default=False, strict=True)


class AgentSpeakRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    turn_id: int = Field(ge=1, strict=True)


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


VOICE_CONTENT_TYPES = {"audio/wav", "audio/x-wav", "audio/wave", "audio/vnd.wave"}
VOICE_REJECT_STATUS = {"too_large": 413, "too_long": 413, "unsupported_format": 415,
                       "too_short": 422}


def create_app(
    database_url: str | None = None,
    voice_pipeline: Any | None = None,
    speaker: Any | None = None,
    planner: Any | None = None,
) -> FastAPI:
    """``voice_pipeline`` (a ``fintwin.voice.pipeline.VoiceInputPipeline``), ``speaker``
    (``fintwin.voice.tts.Speaker``) and ``planner`` (``fintwin.agent.conversation.Planner``) are
    injectable for tests; by default the voice pieces load lazily from env on first use and the
    planner is the rule-based one."""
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

    voice_limiter = _RateLimiter(
        limit=int(os.environ.get("FINTWIN_VOICE_RATE_LIMIT", "30")),
        window_seconds=float(os.environ.get("FINTWIN_VOICE_RATE_WINDOW_S", "60")),
    )
    voice_state: dict[str, Any] = {"pipeline": voice_pipeline}
    voice_load_lock = threading.Lock()

    def _voice_pipeline():
        # The lock stops two first requests from each loading the ~200 MB model.
        with voice_load_lock:
            if voice_state["pipeline"] is None:
                from .voice.pipeline import pipeline_from_env

                voice_state["pipeline"] = pipeline_from_env()  # raises VoiceUnavailable
            return voice_state["pipeline"]

    def _preload_voice() -> None:
        try:
            _voice_pipeline()
        except VoiceUnavailable:
            pass  # the route still answers 503; nothing else depends on voice

    if voice_pipeline is None and os.environ.get("FINTWIN_VOICE_PRELOAD", "").lower() in ("1", "true"):
        # Measured: the first request after start took ~2.3 s (model load) vs ~0.1 s afterwards.
        threading.Thread(target=_preload_voice, name="voice-preload", daemon=True).start()

    agent_limiter = _RateLimiter(
        limit=int(os.environ.get("FINTWIN_AGENT_RATE_LIMIT", "60")),
        window_seconds=float(os.environ.get("FINTWIN_AGENT_RATE_WINDOW_S", "60")),
    )
    agent_store = StateStore()
    agent_planner = planner if planner is not None else RulePlanner()
    tts_state: dict[str, Any] = {"speaker": speaker, "failed": False}
    tts_lock = threading.Lock()

    def _speaker():
        with tts_lock:
            if tts_state["speaker"] is None:
                if tts_state["failed"]:
                    raise TtsUnavailable("tts unavailable")
                from .voice.tts import speaker_from_env

                try:
                    tts_state["speaker"] = speaker_from_env()
                except TtsUnavailable:
                    tts_state["failed"] = True  # don't retry the import on every reply
                    raise
            return tts_state["speaker"]

    def _preload_tts() -> None:
        try:
            _speaker()
        except TtsUnavailable:
            pass

    if speaker is None and os.environ.get("FINTWIN_VOICE_PRELOAD", "").lower() in ("1", "true"):
        threading.Thread(target=_preload_tts, name="tts-preload", daemon=True).start()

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
        snapshot = _finance_snapshot(profile)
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
            result = optimize_goals(snapshot, goal_specs, request.horizon_date)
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

    @app.post("/voice/transcribe")
    async def voice_transcribe(request: Request, session: Annotated[Row, Depends(current_session)]):
        """Vietnamese speech -> transcript + amount candidates. Untrusted output: it never calls
        a tool or writes data; the client shows it for the user to review and send as text.
        Neither audio nor transcript is stored or logged."""
        content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
        if content_type not in VOICE_CONTENT_TYPES:
            raise HTTPException(status_code=415, detail="send audio/wav (16-bit PCM)")
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > VOICE_MAX_BYTES:
            raise HTTPException(status_code=413, detail="audio too large")
        if not voice_limiter.allow(session.id):
            raise HTTPException(status_code=429, detail="too many voice requests; slow down")
        body = bytearray()
        async for chunk in request.stream():
            body += chunk
            if len(body) > VOICE_MAX_BYTES:
                raise HTTPException(status_code=413, detail="audio too large")
        try:
            pipeline = await run_in_threadpool(_voice_pipeline)
            result = await run_in_threadpool(pipeline.process, bytes(body))
        except VoiceUnavailable as exc:
            raise HTTPException(status_code=503, detail="voice input is not available") from exc
        except AudioRejected as exc:
            raise HTTPException(
                status_code=VOICE_REJECT_STATUS.get(exc.code, 422), detail=exc.code
            ) from exc
        return {
            "transcript": result.transcript,
            "speech_detected": result.speech_detected,
            "amount_candidates_vnd": result.amount_candidates_vnd,
            "amount_ambiguous": result.amount_ambiguous,
            "amount_unit_missing": result.amount_unit_missing,
            "amount_uncertain": result.amount_uncertain,
            "amount_alternatives_vnd": result.amount_alternatives_vnd,
            "needs_clarification": result.needs_clarification,
            "audio_ms": result.audio_ms,
            "speech_ms": result.speech_ms,
            "processing_ms": result.processing_ms,
            "engine": result.engine,
            "trust": "untrusted_transcript",
        }

    def _next_income(profile: dict[str, Any]) -> date | None:
        as_of = date.fromisoformat(profile["as_of"])
        upcoming = []
        for item in profile["items"]:
            if item["kind"] != "income":
                continue
            first = due = date.fromisoformat(item["due_date"])
            months = 0
            while item.get("recurrence") == "monthly" and due < as_of and months < 600:
                months += 1
                due = add_months(first, months)
            if due >= as_of:
                upcoming.append(due)
        return min(upcoming) if upcoming else None

    def _agent_tools(session: Row) -> ToolRouter:
        """Allowlisted tools, each running the same typed request model + route logic as the
        public endpoint, for the bearer's own session. No confirm tool exists (AGENTS.md)."""

        def run(handler, model, args):
            try:
                return handler(model(**args), session) if model else handler(session)
            except HTTPException as exc:
                raise ToolError(exc.status_code, str(exc.detail)) from exc
            except ValidationError as exc:
                raise ToolError(422, "invalid tool arguments") from exc

        return ToolRouter({
            "get_financial_summary": lambda a: run(financial_summary, FinancialSummaryRequest, a),
            "simulate_purchase": lambda a: run(simulate, PurchaseRequest, a),
            "compare_options": lambda a: run(compare_options, CompareOptionsRequest, a),
            "optimize_goals": lambda a: run(optimize_goals_route, OptimizeGoalsRequest, a),
            "create_plan_draft": lambda a: run(create_plan_draft, PlanDraftRequest, a),
            "list_plans": lambda a: run(list_plans_route, None, a),
        })

    @app.post("/agent/turns")
    def agent_turn(request: AgentTurnRequest, session: Annotated[Row, Depends(current_session)]):
        """One conversation turn (text or a voice transcript): the assistant asks back, or calls
        allowlisted tools and answers from their results. Writes at most a pending plan draft;
        only the UI confirm tap commits. Neither the text nor the reply is stored or logged."""
        if not agent_limiter.allow(session.id):
            raise HTTPException(status_code=429, detail="too many turns; slow down")
        with db() as connection:
            profile = _load_profile(connection, session.id)
        facts = Facts(
            as_of=date.fromisoformat(profile["as_of"]),
            snapshot_id=profile["snapshot_id"],
            version=profile["version"],
            reserve_vnd=profile["reserve_vnd"],
            balance_vnd=profile["balance_vnd"],
            next_income=_next_income(profile),
        )
        router = _agent_tools(session)
        with agent_store.lock():  # turns of a session run one at a time (single process)
            state = agent_store.get(session.id)
            state.turn += 1
            turn_id = state.turn
            outcome = agent_planner.respond(
                request.input_text,
                heard_alternatives=request.heard_alternatives_vnd,
                state=state,
                facts=facts,
                tools=router,
                spoken=request.from_voice,
            )
            state.last_speech = outcome.reply.speech
        events = [
            asdict(UiEvent(1, session.id, turn_id, str(uuid4()), e.snapshot_id, e.type, e.payload))
            for e in outcome.events
            if e.type in UI_TYPES
        ]
        return {
            "turn_id": turn_id,
            "assistant_text": outcome.reply.text,
            "speech_text": outcome.reply.speech,
            "events": events,
            "awaiting": outcome.awaiting,
            "tools_called": router.calls,
        }

    @app.post("/agent/speak")
    def agent_speak(request: AgentSpeakRequest, session: Annotated[Row, Depends(current_session)]):
        """Speech (WAV) for the assistant's reply of the session's *latest* turn. Only replies the
        server wrote can be spoken; an older turn id is 409 (the user has moved on)."""
        if not voice_limiter.allow(session.id):
            raise HTTPException(status_code=429, detail="too many voice requests; slow down")
        with agent_store.lock():
            state = agent_store.get(session.id)
            text = state.last_speech if request.turn_id == state.turn else ""
        if not text:
            raise HTTPException(status_code=409, detail="not the latest turn")
        try:
            wav = _speaker().speak(text)
        except TtsUnavailable as exc:
            raise HTTPException(status_code=503, detail="speech output is not available") from exc
        return Response(content=wav, media_type="audio/wav", headers={"Cache-Control": "no-store"})

    return app


app = create_app()
