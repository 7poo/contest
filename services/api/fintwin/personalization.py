"""Personalization (IL04 -- see docs/release-plan-intelligence.md's "IL04 --
Personalization tối thiểu" and docs/architecture-intelligence-layers.md §6,
L5). Turns a session's own confirmed plan history into an optional
`priority_hint` for `optimizer.optimize_goals()`.

Hard boundary, identical to every other layer in AGENTS.md's invariants and
spelled out again specifically for L5 in architecture-intelligence-layers.md
§6: a priority hint is only ever an *input* to the optimizer's pre-solve LP
objective. It can shift which goals get how much of the shared headroom
before the solver runs; it can never bypass, weaken, or skip
`optimizer._round_and_reverify()`'s post-solve integer re-check (that
function does not even know this module exists -- see optimizer.py's own
IL04 note). This module is read-only (`drafts` only, via SQLAlchemy Core,
same pattern `semantic/registry.py` (IL01) uses for `cashflow_items`): it
never writes a row, never adds a table, and never writes anything to
`audit_events` beyond the allowlist `repository.write_audit_event()` already
enforces (it doesn't write audit events at all).

Behavioral signal used, and why (a judgment call -- the task spec
deliberately leaves the exact signal definition open; flagged again in this
slice's HANDOFF.md entry):

- The v1.1 signal is a committed plan/restore draft that has its existing
  plan row and idempotency receipt. `confirm_plan()` creates these together
  and flips the draft to `committed` in the same transaction. Pending or
  expired drafts, and rows without that committed lifecycle, are not
  preference evidence. A `kind='plan'` draft's
  `result_json` is a *verbatim copy* of the originating scenario's own
  `result` at draft-creation time (see `app.py`'s `POST /plans/drafts` and
  `docs/codemap.md`'s note on this) -- `drafts` has no `scenario_id` column,
  so the only way to tell *what kind of choice* a plan draft represents is
  to read the shape of its own `result_json`:
    * `finance.simulate_purchase()`'s result always carries a top-level
      `"payment_type"` key, one of `"cash"` (trả thẳng), `"installment"`
      (trả góp), or `"defer"` (trì hoãn) -- see finance.py. This is a
      *single* chosen option per scenario (simulate_purchase takes one
      `payment_type`, not a three-way comparison), so it is a direct,
      reliable behavioral signal, not a guess.
    * `optimizer.optimize_goals()`'s result always carries `"allocation"`
      (a `goal_id -> funded_vnd` dict) and `"unmet_goals"`, never
      `"payment_type"` -- this is the "tối ưu/goal-funding" kind, and it is
      the *only* kind of decision that carries real `goal_id`s, which is
      why `priority_hint` below can only ever contain goal_ids that have
      shown up in at least one optimize-kind draft; a goal a session has
      only ever seen through purchase-kind drafts has no `goal_id` link at
      all for this module to hang a hint on. A session with purchase-only
      history gets `{}` back (no personalization effect yet) rather than a
      guessed goal mapping -- see `compute_priority_hint`'s docstring.
    * A `kind='restore'` draft wraps the restored plan's own result as
      `{"result": ..., "previous_plan_id": ...}` (B07.3); this module
      unwraps that one level before classifying.
    * A `kind='profile'` draft (editing cashflow items/goals directly) is
      not a choice among purchase/optimize options at all and is excluded
      from scoring.
  An unrecognized `result_json` shape (neither key present -- e.g. a future
  scenario kind this module predates) is silently excluded from scoring,
  never guessed at.
- "safety/reserve-building" vs. "spend/experience" (the axis
  architecture-intelligence-layers.md §6 names) maps onto the above as:
  `defer` (declining to spend now) and a *committed* `optimize` decision
  (actively setting money aside toward a declared goal instead of an
  immediate purchase) are safety-leaning; `cash` and `installment` (both
  complete an immediate purchase -- installment additionally commits future
  cashflow and usually carries fees) are spend-leaning. This matches
  architecture-intelligence-layers.md §6's own example framing almost
  verbatim ("một session hay chọn an toàn quỹ dự phòng" vs. "một session
  hay chọn trải nghiệm/mua ngay").
- A cold-start session has no learned goal hints (`{}`), which preserves
  the optimizer's original priority weights exactly. Only `committed`
  decisions contribute; pending/expired drafts are neutral. Entries carry
  the existing `draft_id` and `plan_id`; repeated receipt/draft rows with
  either same ID are counted once, so a confirm replay cannot amplify a
  preference.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import Connection, Engine, and_, select

from .db_schema import drafts, idempotency, plans

# --- tunable constants (documented, not magic) ------------------------------

# Bounds the final per-goal hint value. +/-3.0 is large enough to visibly
# re-order soft goals that were close in priority without letting one
# session's history swamp every declared tier. The optimizer does not apply
# hints to its hard-deadline phase.
_HINT_CLAMP = 3.0

_SAFETY_STYLES = frozenset({"defer", "optimize"})
_SPEND_STYLES = frozenset({"cash", "installment"})

DraftKind = Literal["profile", "plan", "restore"]
DraftStatus = Literal["pending", "committed", "expired"]
_PurchaseStyle = Literal["cash", "installment", "defer"]


@dataclass(frozen=True)
class DraftHistoryEntry:
    """One `drafts` row, already fetched -- the only shape
    `compute_priority_hint` consumes. Deliberately tiny so tests can build
    entries without a database. `draft_id`/`plan_id` are the existing
    lifecycle IDs used to collapse duplicate receipt or draft rows; they
    are optional only for small pure-function fixtures."""

    kind: DraftKind
    status: DraftStatus
    result: dict  # drafts.result_json, verbatim (not yet unwrapped for 'restore').
    draft_id: str | None = None
    plan_id: str | None = None


PREFERENCE_VERSION = "confirmed_plan_choices_v1"
PREFERENCE_SIGNAL_SOURCE = "confirmed_plan_receipts"


@dataclass(frozen=True)
class PriorityPreference:
    """Versioned preference result with its confirmed-signal explanation."""

    version: str
    signal_source: Literal["confirmed_plan_receipts"]
    confirmed_signal_count: int
    priority_hint: dict[str, float]
    explanation: str
    explanations: dict[str, str]


def fetch_draft_history(
    engine_or_connection: Engine | Connection, *, session_id: str
) -> list[DraftHistoryEntry]:
    """Read confirmed plan/restore drafts with their plan rows and receipt,
    oldest commit first. The join follows the existing atomic lifecycle:
    `confirm_plan()` writes the plan, marks the draft committed, and stores
    an idempotency receipt in one transaction. A replay returns the stored
    receipt and does not create another plan. All three persisted lifecycle
    rows are required so a committed-looking orphan draft or plan is not
    treated as a confirmed preference signal. This is read-only and uses no
    new table or repository API. Every join is scoped to the requested
    session."""

    def _run(connection: Connection) -> list[DraftHistoryEntry]:
        rows = connection.execute(
            select(
                drafts.c.id.label("draft_id"),
                drafts.c.kind,
                drafts.c.status,
                drafts.c.result_json,
                plans.c.id.label("plan_id"),
                plans.c.version.label("plan_version"),
                idempotency.c.receipt_json,
            )
            .select_from(
                drafts.join(
                    plans,
                    and_(
                        plans.c.session_id == drafts.c.session_id,
                        plans.c.draft_id == drafts.c.id,
                    ),
                ).join(
                    idempotency,
                    and_(
                        idempotency.c.session_id == drafts.c.session_id,
                        idempotency.c.draft_id == drafts.c.id,
                    ),
                )
            )
            .where(
                drafts.c.session_id == session_id,
                plans.c.session_id == session_id,
                idempotency.c.session_id == session_id,
                idempotency.c.draft_id == drafts.c.id,
                drafts.c.kind.in_(("plan", "restore")),
                drafts.c.status == "committed",
            )
            .order_by(plans.c.created_at, plans.c.id)
        ).all()
        # `plans.draft_id` is unique, so the join yields at most one row for
        # each confirmation. In-memory replay records are deduplicated by
        # these IDs in `compute_priority_hint()`.
        history: list[DraftHistoryEntry] = []
        for row in rows:
            receipt = row.receipt_json
            if (
                not isinstance(receipt, dict)
                or receipt.get("status") != "committed"
                or receipt.get("draft_id") != row.draft_id
                or receipt.get("plan_id") != row.plan_id
                or type(receipt.get("version")) is not int
                or receipt["version"] != row.plan_version
            ):
                continue
            history.append(
                DraftHistoryEntry(
                    draft_id=row.draft_id,
                    plan_id=row.plan_id,
                    kind=row.kind,
                    status=row.status,
                    result=row.result_json,
                )
            )
        return history

    if isinstance(engine_or_connection, Connection):
        return _run(engine_or_connection)
    with engine_or_connection.connect() as connection:
        return _run(connection)


@dataclass(frozen=True)
class _Decision:
    """One classified behavioral data point, derived from a single
    `DraftHistoryEntry` -- internal to this module (not returned to
    callers)."""

    style: Literal["cash", "installment", "defer", "optimize"]
    funded_goal_ids: tuple[str, ...] = ()
    unmet_goal_ids: tuple[str, ...] = ()


def _classify(entry: DraftHistoryEntry) -> _Decision | None:
    """Maps one draft row to a `_Decision`, or `None` when it isn't a shape
    this module knows how to read (a `kind='profile'` draft, or any future
    scenario-result shape this module predates). Never guesses: an
    unrecognized shape is excluded from scoring, not mis-classified."""
    if entry.kind == "profile" or entry.status != "committed":
        return None

    if not isinstance(entry.result, dict):
        return None

    result = entry.result
    if entry.kind == "restore":
        # B07.3: a restore draft wraps the restored plan's own result as
        # {"result": ..., "previous_plan_id": ...} -- see
        # repository.confirm_plan's docstring.
        result = result.get("result", {})
        if not isinstance(result, dict):
            return None

    payment_type = result.get("payment_type")
    if payment_type in ("cash", "installment", "defer"):
        return _Decision(style=payment_type)

    allocation = result.get("allocation")
    if isinstance(allocation, dict) and all(
        isinstance(goal_id, str) and isinstance(amount, (int, float))
        for goal_id, amount in allocation.items()
    ):
        funded = tuple(
            sorted(goal_id for goal_id, amount in allocation.items() if amount > 0)
        )
        unmet = tuple(
            sorted(
                g["goal_id"]
                for g in result.get("unmet_goals", [])
                if isinstance(g, dict) and isinstance(g.get("goal_id"), str)
            )
        )
        return _Decision(
            style="optimize", funded_goal_ids=funded, unmet_goal_ids=unmet
        )

    return None


def _compute_priority_hint(history: Sequence[DraftHistoryEntry]) -> dict[str, float]:
    """IL04.2/IL04.3's `priority_hint`. Pure and deterministic: the same
    `history` sequence always produces the same `dict` (no randomness, no
    clock) -- see this module's docstring for the behavioral signal.

    Only confirmed (`status == 'committed'`) decisions are considered.
    Repeated records with the same `draft_id` or `plan_id` are one event;
    callers without IDs remain useful for isolated, one-event fixtures.

    Two passes over the classified decisions:

    1. A single session-wide `tilt` scalar: safety-leaning styles
       (`defer`, `optimize`) contribute +1 per confirmation; spend-leaning
       styles (`cash`, `installment`) contribute -1 per confirmation. This
       is the part of purchase-style history (which carries no `goal_id`)
       that can still contribute.
    2. A per-goal refinement, `goal_net`, built *only* from committed
       `optimize`-style decisions (the only decisions this module trusts
       enough to attribute to one specific goal): +1 for each decision
       where that goal_id was actually funded, -1 for each decision where
       it was left in `unmet_goals` despite the user confirming that plan.

    The returned dict has one entry per goal_id that has appeared (funded
    or unmet) in a confirmed optimize-style draft, each equal to
    `clamp(tilt + goal_net.get(goal_id, 0.0), -3.0, 3.0)`. Pending and
    expired events do not create goal entries or affect the tilt.

    A session whose history is purchase-only (no optimize-style draft at
    all) has no goal_id to attach a hint to and gets `{}` back -- not a
    guessed mapping onto whatever goals happen to exist today. This is a
    deliberate MVP limitation (flagged in this slice's HANDOFF.md entry),
    not an oversight: today's signal does not yet differentiate individual
    goals' own track record from the session's overall purchase-style
    tendency when the session has never actually run the optimizer.
    """
    tilt = 0.0
    goal_net: dict[str, float] = {}
    observed_goal_ids: set[str] = set()
    seen_draft_ids: set[str] = set()
    seen_plan_ids: set[str] = set()

    for entry in history:
        if entry.status != "committed":
            continue
        if entry.draft_id is not None and entry.draft_id in seen_draft_ids:
            continue
        if entry.plan_id is not None and entry.plan_id in seen_plan_ids:
            continue
        if entry.draft_id is not None:
            seen_draft_ids.add(entry.draft_id)
        if entry.plan_id is not None:
            seen_plan_ids.add(entry.plan_id)

        decision = _classify(entry)
        if decision is None:
            continue

        polarity = 1.0 if decision.style in _SAFETY_STYLES else -1.0
        tilt += polarity

        if decision.style == "optimize":
            observed_goal_ids.update(decision.funded_goal_ids)
            observed_goal_ids.update(decision.unmet_goal_ids)
            for goal_id in decision.funded_goal_ids:
                goal_net[goal_id] = goal_net.get(goal_id, 0.0) + 1.0
            for goal_id in decision.unmet_goal_ids:
                goal_net[goal_id] = goal_net.get(goal_id, 0.0) - 1.0

    return {
        goal_id: max(-_HINT_CLAMP, min(_HINT_CLAMP, tilt + goal_net.get(goal_id, 0.0)))
        for goal_id in sorted(observed_goal_ids)
    }


def compute_priority_preference(
    history: Sequence[DraftHistoryEntry],
) -> PriorityPreference:
    """Build an explainable preference from distinct committed plan receipts.

    This is pure and deterministic. Only recognized entries whose persisted
    lifecycle is committed contribute. `fetch_draft_history()` additionally
    requires a matching plan and idempotency receipt in the same session.
    No transcript, pending draft, expired draft, or free-text field is read.
    """
    seen_draft_ids: set[str] = set()
    seen_plan_ids: set[str] = set()
    decisions: list[_Decision] = []
    for entry in history:
        if entry.status != "committed":
            continue
        if entry.draft_id is not None and entry.draft_id in seen_draft_ids:
            continue
        if entry.plan_id is not None and entry.plan_id in seen_plan_ids:
            continue
        if entry.draft_id is not None:
            seen_draft_ids.add(entry.draft_id)
        if entry.plan_id is not None:
            seen_plan_ids.add(entry.plan_id)
        decision = _classify(entry)
        if decision is not None:
            decisions.append(decision)

    priority_hint = _compute_priority_hint(history)
    safety_count = sum(decision.style in _SAFETY_STYLES for decision in decisions)
    spend_count = sum(decision.style in _SPEND_STYLES for decision in decisions)
    funded_by_goal: dict[str, int] = {}
    unmet_by_goal: dict[str, int] = {}
    for decision in decisions:
        for goal_id in decision.funded_goal_ids:
            funded_by_goal[goal_id] = funded_by_goal.get(goal_id, 0) + 1
        for goal_id in decision.unmet_goal_ids:
            unmet_by_goal[goal_id] = unmet_by_goal.get(goal_id, 0) + 1

    explanations = {
        goal_id: (
            f"{funded_by_goal.get(goal_id, 0)} confirmed optimization choice(s) funded this goal; "
            f"{unmet_by_goal.get(goal_id, 0)} left it unmet. The score also includes "
            f"{safety_count} confirmed defer/optimization and {spend_count} confirmed "
            f"cash/installment choice(s). Preference version: {PREFERENCE_VERSION}."
        )
        for goal_id in sorted(priority_hint)
    }
    explanation = (
        f"Derived from {len(decisions)} distinct confirmed plan receipt(s): "
        f"{safety_count} defer/optimization and {spend_count} cash/installment choice(s). "
        f"Pending, expired, unrecognized, and transcript-only signals are excluded. "
        f"Preference version: {PREFERENCE_VERSION}."
    )
    return PriorityPreference(
        version=PREFERENCE_VERSION,
        signal_source=PREFERENCE_SIGNAL_SOURCE,
        confirmed_signal_count=len(decisions),
        priority_hint=priority_hint,
        explanation=explanation,
        explanations=explanations,
    )


def compute_priority_hint(history: Sequence[DraftHistoryEntry]) -> dict[str, float]:
    """Backward-compatible optimizer input derived from the versioned result."""
    return compute_priority_preference(history).priority_hint
