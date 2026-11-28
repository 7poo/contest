"""PostgreSQL repository/transaction layer (B03.3).

This module is the single place that performs the write-path atomicity
invariant the SQLite `confirm_plan` in `app.py` already follows: insert plan
+ flip draft status + record the idempotency receipt + write an audit event
all happen inside exactly one DB transaction, or none of them happen.

Wired into the live API as of B04: `app.py` calls `confirm_plan` and
`confirm_profile_draft` (added in B04.3) as the only two commit paths for
the whole app. This module's transaction/locking behavior is proven against
a real PostgreSQL test container (see `compose.pgtest.yaml`, used by
`tests/test_db.py`), per `docs/release-plan-be.md` B03.3's own instruction
not to treat SQLite as equivalent proof of locking/transaction behavior;
`app.py`'s own route-level tests (`tests/test_api.py`) run against a SQLite
file via the same SQLAlchemy table definitions for fast, Docker-free
iteration, which proves routing/validation/ownership logic but is not
additional proof of Postgres locking semantics — see `HANDOFF.md`'s B04
entry for why that split is deliberate.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import UTC, date, datetime
from uuid import uuid4

from sqlalchemy import Engine, create_engine, select
from sqlalchemy.engine import Connection

from .db_schema import (
    audit_events,
    cashflow_items,
    drafts,
    financial_snapshots,
    goals,
    idempotency,
    plans,
    scenarios,
    sessions,
)

# B07.4: every audit_events row in the app goes through write_audit_event()
# below, which enforces this allowlist. Values must be short ids or short
# enum-like reason strings -- never a money amount, transcript, token/key,
# or any other free-form/untrusted field (AGENTS.md: "never log raw ...
# personal finance inputs"). This is a programming-time contract (every
# caller is this app's own code, not a request body), so a violation raises
# ValueError rather than being silently dropped or truncated.
_AUDIT_METADATA_ALLOWED_KEYS = frozenset(
    {"draft_id", "scenario_id", "scenario_kind", "plan_id", "previous_plan_id", "reason"}
)
_AUDIT_METADATA_MAX_VALUE_LEN = 64


def _sanitize_audit_metadata(metadata: dict[str, object] | None) -> dict[str, str]:
    if not metadata:
        return {}
    sanitized: dict[str, str] = {}
    for key, value in metadata.items():
        if key not in _AUDIT_METADATA_ALLOWED_KEYS:
            raise ValueError(f"audit metadata key {key!r} is not allowlisted")
        if not isinstance(value, str):
            raise TypeError(f"audit metadata value for {key!r} must be a string")
        if len(value) > _AUDIT_METADATA_MAX_VALUE_LEN:
            raise ValueError(f"audit metadata value for {key!r} exceeds bounded length")
        sanitized[key] = value
    return sanitized


def write_audit_event(
    connection: Connection,
    *,
    session_id: str,
    event_type: str,
    request_id: str,
    object_id: str | None = None,
    metadata: dict[str, object] | None = None,
) -> None:
    """Single place every `audit_events` row is written (B07.4).

    Caller owns the transaction boundary like every other write in this
    module. A row written on a path that then raises/rolls back is undone
    along with everything else in that transaction -- callers that need an
    audit row to survive a rejected (conflict/not-found) request must write
    it in a *separate*, already-committed transaction after catching the
    exception (see `app.py`'s `_record_audit` helper), not from inside the
    transaction that raises.
    """
    connection.execute(
        audit_events.insert().values(
            id=str(uuid4()),
            session_id=session_id,
            event_type=event_type,
            request_id=request_id,
            object_id=object_id,
            metadata_json=_sanitize_audit_metadata(metadata),
        )
    )


def list_audit_events(
    connection: Connection, *, session_id: str, limit: int = 100
) -> list[dict]:
    """Minimal read path for `audit_events` (B07.4).

    No HTTP route exposes this today: `docs/api-contract.md`'s v0.2 table
    does not define an audit-reader endpoint, and adding one that isn't in
    the locked contract would itself be an undocumented interface change.
    This function exists so there is at least one real, working read path
    (used by tests in this slice to assert audit rows actually land) instead
    of the "no reader at all" gap a prior session's handoff flagged -- a
    future slice can wire an HTTP route to this once the contract defines
    one.
    """
    rows = connection.execute(
        select(audit_events)
        .where(audit_events.c.session_id == session_id)
        .order_by(audit_events.c.occurred_at)
        .limit(limit)
    ).all()
    return [
        {
            "id": row.id,
            "event_type": row.event_type,
            "request_id": row.request_id,
            "object_id": row.object_id,
            "occurred_at": row.occurred_at.isoformat(),
            "metadata": row.metadata_json,
        }
        for row in rows
    ]


class PlanConfirmationError(Exception):
    """Base class for a rejected /plans/{draft_id}/confirm attempt.

    Each subclass maps to the HTTP status the API contract already assigns
    to that case (see docs/api-contract.md's error table); this module
    stays transport-agnostic and only raises typed exceptions.
    """


class DraftNotFound(PlanConfirmationError):
    """No pending draft with this id for this session (maps to 404)."""


class DraftNotPending(PlanConfirmationError):
    """Draft already committed or expired; replay must go through idempotency,
    not a second confirm (maps to 409)."""


class StaleSnapshot(PlanConfirmationError):
    """session.version moved since the draft was created; recreate draft
    (maps to 409)."""


class IdempotencyKeyConflict(PlanConfirmationError):
    """Same (session_id, request_key) was already used for a different
    draft_id; never silently overwritten (maps to 409)."""


class ScenarioNotFound(PlanConfirmationError):
    """A requested scenario_id has no row owned by this session (maps to
    404 -- never reveals whether it exists under another session)."""


class ScenarioMismatch(PlanConfirmationError):
    """Scenarios being compared don't all share the same snapshot and/or
    horizon (maps to 409, per docs/api-contract.md's error table)."""


@dataclass(frozen=True)
class PlanReceipt:
    plan_id: str
    draft_id: str
    status: str
    version: int
    committed_at: str  # ISO 8601; persisted in the idempotency receipt so a
    # replay returns this literal value instead of a freshly-computed "now".


@dataclass(frozen=True)
class ProfileReceipt:
    draft_id: str
    status: str
    version: int
    profile_snapshot_id: str
    committed_at: str  # ISO 8601; same replay-stability reasoning as above.


@dataclass(frozen=True)
class ScenarioRecord:
    scenario_id: str
    session_id: str
    snapshot_id: str
    kind: str
    assumptions: dict
    result: dict
    created_at: str  # ISO 8601, already rendered for the JSON response


def get_engine(url: str | None = None) -> Engine:
    """Create an engine for the PostgreSQL release store.

    `url` defaults to `FINTWIN_POSTGRES_URL`, matching `db/migrations/env.py`.
    Raises KeyError/ValueError the same way `env.py` does when misconfigured,
    rather than silently falling back to SQLite.
    """
    resolved = url or os.environ["FINTWIN_POSTGRES_URL"]
    if not resolved.startswith("postgresql+psycopg://"):
        raise ValueError("FINTWIN_POSTGRES_URL must use postgresql+psycopg://")
    return create_engine(resolved)


def confirm_plan(
    connection: Connection,
    *,
    session_id: str,
    draft_id: str,
    idempotency_key: str,
    request_id: str,
) -> PlanReceipt:
    """Confirm a pending draft (B07.2).

    Caller owns the transaction boundary (call inside `engine.begin()` or an
    already-open `Connection` in a transaction) so insert plan + flip draft
    status + idempotency receipt + audit event commit or roll back together.
    Raising from here must leave no partial row behind -- callers that need
    a *conflict/not-found* attempt itself audited must do so in a separate,
    already-committed transaction after catching the exception (see
    `app.py`'s `_record_audit`), since anything written here before a raise
    would be rolled back with everything else.

    Accepts both `kind == 'plan'` drafts (the normal path, B07.1) and
    `kind == 'restore'` drafts (B07.3: `POST /plans/{plan_id}/restore-drafts`
    wraps the restored plan's own `result_json` as
    `{"result": ..., "previous_plan_id": ...}` so this function can set the
    new plan row's `previous_plan_id` -- the old plan row itself is never
    read-modified here, only referenced; plans are append-only).
    """
    prior = connection.execute(
        select(idempotency.c.receipt_json).where(
            idempotency.c.session_id == session_id,
            idempotency.c.request_key == idempotency_key,
        )
    ).first()
    if prior is not None:
        receipt = prior[0]
        if receipt.get("draft_id") != draft_id:
            raise IdempotencyKeyConflict("idempotency key reused for another draft")
        # B07.4: a replay is not a conflict/failure, and nothing else in
        # this transaction changes, so it's safe to audit it here directly.
        write_audit_event(
            connection,
            session_id=session_id,
            event_type="plan.confirm_replayed",
            request_id=request_id,
            object_id=receipt["plan_id"],
            metadata={"draft_id": draft_id},
        )
        return PlanReceipt(
            plan_id=receipt["plan_id"],
            draft_id=receipt["draft_id"],
            status=receipt["status"],
            version=receipt["version"],
            committed_at=receipt["committed_at"],
        )

    draft = connection.execute(
        select(
            drafts.c.id,
            drafts.c.base_version,
            drafts.c.status,
            drafts.c.kind,
            drafts.c.result_json,
        ).where(
            drafts.c.id == draft_id,
            drafts.c.session_id == session_id,
            drafts.c.kind.in_(("plan", "restore")),
        )
    ).first()
    if draft is None:
        raise DraftNotFound("draft not found")
    if draft.status != "pending":
        raise DraftNotPending("draft already committed or expired")

    current_version = connection.execute(
        select(sessions.c.version).where(sessions.c.id == session_id)
    ).scalar_one()
    if current_version != draft.base_version:
        raise StaleSnapshot("snapshot changed; recreate draft")

    if draft.kind == "restore":
        plan_result = draft.result_json["result"]
        previous_plan_id = draft.result_json["previous_plan_id"]
    else:
        plan_result = draft.result_json
        previous_plan_id = None

    plan_id = str(uuid4())
    committed_at = datetime.now(UTC).isoformat()
    connection.execute(
        plans.insert().values(
            id=plan_id,
            session_id=session_id,
            draft_id=draft_id,
            previous_plan_id=previous_plan_id,
            result_json=plan_result,
            version=current_version,
        )
    )
    connection.execute(
        drafts.update().where(drafts.c.id == draft_id).values(status="committed")
    )
    receipt = {
        "plan_id": plan_id,
        "draft_id": draft_id,
        "status": "committed",
        "version": current_version,
        "committed_at": committed_at,
    }
    connection.execute(
        idempotency.insert().values(
            session_id=session_id,
            request_key=idempotency_key,
            draft_id=draft_id,
            receipt_json=receipt,
        )
    )
    audit_metadata: dict[str, object] = {"draft_id": draft_id}
    if previous_plan_id is not None:
        audit_metadata["previous_plan_id"] = previous_plan_id
    write_audit_event(
        connection,
        session_id=session_id,
        event_type="plan.confirmed",
        request_id=request_id,
        object_id=plan_id,
        metadata=audit_metadata,
    )
    return PlanReceipt(
        plan_id=plan_id,
        draft_id=draft_id,
        status="committed",
        version=current_version,
        committed_at=committed_at,
    )


def confirm_profile_draft(
    connection: Connection,
    *,
    session_id: str,
    draft_id: str,
    idempotency_key: str,
    request_id: str,
) -> ProfileReceipt:
    """Confirm a pending profile-edit draft (B04.3).

    Mirrors `confirm_plan`'s atomicity and replay rules exactly, but the
    committed side effect is a new immutable `financial_snapshots` row (plus
    its `cashflow_items`/`goals`) and a `sessions.version` bump, instead of a
    `plans` row. Caller owns the transaction boundary. Only ever reads/writes
    a draft whose `kind == 'profile'`, so a plan draft id can never be
    confirmed through this path (and vice versa via `confirm_plan`).
    """
    prior = connection.execute(
        select(idempotency.c.receipt_json).where(
            idempotency.c.session_id == session_id,
            idempotency.c.request_key == idempotency_key,
        )
    ).first()
    if prior is not None:
        receipt = prior[0]
        if receipt.get("draft_id") != draft_id:
            raise IdempotencyKeyConflict("idempotency key reused for another draft")
        write_audit_event(
            connection,
            session_id=session_id,
            event_type="profile.confirm_replayed",
            request_id=request_id,
            object_id=receipt["profile_snapshot_id"],
            metadata={"draft_id": draft_id},
        )
        return ProfileReceipt(
            draft_id=receipt["draft_id"],
            status=receipt["status"],
            version=receipt["version"],
            profile_snapshot_id=receipt["profile_snapshot_id"],
            committed_at=receipt["committed_at"],
        )

    draft = connection.execute(
        select(drafts.c.id, drafts.c.base_version, drafts.c.status, drafts.c.result_json).where(
            drafts.c.id == draft_id,
            drafts.c.session_id == session_id,
            drafts.c.kind == "profile",
        )
    ).first()
    if draft is None:
        raise DraftNotFound("draft not found")
    if draft.status != "pending":
        raise DraftNotPending("draft already committed or expired")

    current_version = connection.execute(
        select(sessions.c.version).where(sessions.c.id == session_id)
    ).scalar_one()
    if current_version != draft.base_version:
        raise StaleSnapshot("snapshot changed; recreate draft")

    preview = draft.result_json
    new_snapshot_id = str(uuid4())
    new_version = current_version + 1

    connection.execute(
        financial_snapshots.insert().values(
            id=new_snapshot_id,
            session_id=session_id,
            version=new_version,
            as_of_date=date.fromisoformat(preview["as_of"]),
            balance_vnd=preview["balance_vnd"],
            reserve_vnd=preview["reserve_vnd"],
        )
    )
    for item in preview["items"]:
        connection.execute(
            cashflow_items.insert().values(
                id=str(uuid4()),
                snapshot_id=new_snapshot_id,
                kind=item["kind"],
                amount_vnd=item["amount_vnd"],
                due_date=date.fromisoformat(item["due_date"]),
                recurrence=item.get("recurrence", "none"),
                essential=item.get("essential", False),
                label=item["label"],
            )
        )
    for goal in preview["goals"]:
        connection.execute(
            goals.insert().values(
                id=str(uuid4()),
                snapshot_id=new_snapshot_id,
                name=goal["name"],
                target_vnd=goal["target_vnd"],
                funded_vnd=goal["funded_vnd"],
                deadline=date.fromisoformat(goal["deadline"]),
                priority=goal["priority"],
                hard_deadline=goal.get("hard_deadline", False),
            )
        )
    connection.execute(
        sessions.update()
        .where(sessions.c.id == session_id)
        .values(version=new_version, current_snapshot_id=new_snapshot_id)
    )
    connection.execute(drafts.update().where(drafts.c.id == draft_id).values(status="committed"))
    committed_at = datetime.now(UTC).isoformat()
    receipt = {
        "draft_id": draft_id,
        "status": "committed",
        "version": new_version,
        "profile_snapshot_id": new_snapshot_id,
        "committed_at": committed_at,
    }
    connection.execute(
        idempotency.insert().values(
            session_id=session_id,
            request_key=idempotency_key,
            draft_id=draft_id,
            receipt_json=receipt,
        )
    )
    write_audit_event(
        connection,
        session_id=session_id,
        event_type="profile.confirmed",
        request_id=request_id,
        object_id=new_snapshot_id,
        metadata={"draft_id": draft_id},
    )
    return ProfileReceipt(
        draft_id=draft_id,
        status="committed",
        version=new_version,
        profile_snapshot_id=new_snapshot_id,
        committed_at=committed_at,
    )


def list_plans(connection: Connection, *, session_id: str) -> list[dict]:
    rows = connection.execute(
        select(
            plans.c.id,
            plans.c.draft_id,
            plans.c.previous_plan_id,
            plans.c.result_json,
            plans.c.version,
            plans.c.created_at,
        )
        .where(plans.c.session_id == session_id)
        .order_by(plans.c.created_at, plans.c.id)
    ).all()
    return [
        {
            "id": row.id,
            "draft_id": row.draft_id,
            # B07.3: additive field -- null for a normally-confirmed plan,
            # set when this plan was committed from a restore-draft (see
            # `confirm_plan`), so FE/audit can show restore lineage without
            # needing a separate lookup. The restored-from plan row itself
            # is never mutated; plans are append-only.
            "previous_plan_id": row.previous_plan_id,
            "result": row.result_json,
            "version": row.version,
            "created_at": row.created_at.isoformat(),
        }
        for row in rows
    ]


def create_scenario(
    connection: Connection,
    *,
    session_id: str,
    snapshot_id: str,
    kind: str,
    assumptions: dict,
    result: dict,
) -> ScenarioRecord:
    """Persist one simulation/optimization result (B05.3) so a later turn can
    reference "that scenario" by id (e.g. via `/tools/compare-options`)
    instead of re-sending every parameter. Caller owns the transaction
    boundary, same convention as `confirm_plan`/`confirm_profile_draft`.
    This never mutates `financial_snapshots`/`sessions.version` -- a
    scenario is a cached simulation result, not a committed financial
    change, so it does not go through the draft -> confirm -> receipt path.
    """
    scenario_id = str(uuid4())
    connection.execute(
        scenarios.insert().values(
            id=scenario_id,
            session_id=session_id,
            snapshot_id=snapshot_id,
            kind=kind,
            assumptions_json=assumptions,
            result_json=result,
        )
    )
    created_at = connection.execute(
        select(scenarios.c.created_at).where(scenarios.c.id == scenario_id)
    ).scalar_one()
    return ScenarioRecord(
        scenario_id=scenario_id,
        session_id=session_id,
        snapshot_id=snapshot_id,
        kind=kind,
        assumptions=assumptions,
        result=result,
        created_at=created_at.isoformat(),
    )


def get_scenario(
    connection: Connection, *, session_id: str, scenario_id: str
) -> ScenarioRecord:
    """Fetch exactly one scenario, owned by this session (B07.1).

    Used by `POST /plans/drafts`'s v0.2 shape: the request carries only a
    `scenario_id` (plus `base_snapshot_id`/`base_version`), never money
    fields, so a plan draft's `preview` is always re-derived server-side
    from a scenario that was already validated and stored (by
    `/tools/simulate-purchase` or `/tools/optimize-goals`), never from
    numbers an untrusted caller could re-send. Raises `ScenarioNotFound`
    (-> 404, never revealing whether the id exists under another session)
    if there is no such row for this session.
    """
    row = connection.execute(
        select(
            scenarios.c.id,
            scenarios.c.snapshot_id,
            scenarios.c.kind,
            scenarios.c.assumptions_json,
            scenarios.c.result_json,
            scenarios.c.created_at,
        ).where(scenarios.c.session_id == session_id, scenarios.c.id == scenario_id)
    ).first()
    if row is None:
        raise ScenarioNotFound(f"scenario not found for this session: {scenario_id}")
    return ScenarioRecord(
        scenario_id=row.id,
        session_id=session_id,
        snapshot_id=row.snapshot_id,
        kind=row.kind,
        assumptions=row.assumptions_json,
        result=row.result_json,
        created_at=row.created_at.isoformat(),
    )


def get_scenarios_for_comparison(
    connection: Connection,
    *,
    session_id: str,
    scenario_ids: list[str],
    horizon_date: str,
) -> list[ScenarioRecord]:
    """Fetch scenarios for `/tools/compare-options` (B05.4), enforcing that
    every scenario belongs to this session, shares the same snapshot as the
    others, and was simulated with the same `horizon_date` the caller is
    asking to compare -- otherwise raises rather than silently comparing
    apples to oranges. Ownership failure (wrong/other session, or id does
    not exist at all) is `ScenarioNotFound` (-> 404, never reveals which);
    a same-session scenario that just doesn't match snapshot/horizon is
    `ScenarioMismatch` (-> 409, per docs/api-contract.md's error table).
    """
    rows = connection.execute(
        select(
            scenarios.c.id,
            scenarios.c.snapshot_id,
            scenarios.c.kind,
            scenarios.c.assumptions_json,
            scenarios.c.result_json,
            scenarios.c.created_at,
        ).where(scenarios.c.session_id == session_id, scenarios.c.id.in_(scenario_ids))
    ).all()
    found = {row.id: row for row in rows}
    missing = [scenario_id for scenario_id in scenario_ids if scenario_id not in found]
    if missing:
        raise ScenarioNotFound(f"scenario not found for this session: {missing[0]}")

    snapshot_ids = {row.snapshot_id for row in found.values()}
    if len(snapshot_ids) > 1:
        raise ScenarioMismatch("scenarios belong to different snapshots")

    horizons = {row.assumptions_json.get("horizon_date") for row in found.values()}
    if horizons != {horizon_date}:
        raise ScenarioMismatch(
            "scenarios were simulated with a different horizon than requested, "
            "or than each other"
        )

    return [
        ScenarioRecord(
            scenario_id=scenario_id,
            session_id=session_id,
            snapshot_id=found[scenario_id].snapshot_id,
            kind=found[scenario_id].kind,
            assumptions=found[scenario_id].assumptions_json,
            result=found[scenario_id].result_json,
            created_at=found[scenario_id].created_at.isoformat(),
        )
        for scenario_id in scenario_ids  # preserve the caller's requested order
    ]
