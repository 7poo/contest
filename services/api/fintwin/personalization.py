"""Personalization (IL04 -- see docs/release-plan-intelligence.md's "IL04 --
Personalization tối thiểu" and docs/architecture-intelligence-layers.md §6,
L5). Turns a session's own committed/cancelled plan-draft history into an
optional `priority_hint` for `optimizer.optimize_goals()`.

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

- The only committed/cancelled history available without a schema change is
  the `drafts` table (`kind IN ('profile', 'plan', 'restore')`, `status IN
  ('pending', 'committed', 'expired')`). A `kind='plan'` draft's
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
- Per docs/release-plan-intelligence.md's IL04.1 ("đếm bao nhiêu lần ...
  được xác nhận, bao nhiêu lần ... bị huỷ (status != 'committed')"),
  confirmed (`status == 'committed'`) and not-confirmed (`status !=
  'committed'`, i.e. still `'pending'` or already `'expired'` at read time)
  both count, in opposite directions for the same style: confirming a
  style is full evidence *for* its polarity; not confirming it is treated
  as weaker (half-weight) evidence *against* that polarity -- declining a
  `cash`-purchase draft is itself a mild safety-leaning signal, not a
  neutral non-event. A currently-`pending` draft is a snapshot-in-time read
  (deterministic given the DB state at query time, per this module's own
  determinism requirement -- it does not wait to see what the draft
  eventually becomes).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import Connection, Engine, select

from .db_schema import drafts

# --- tunable constants (documented, not magic) ------------------------------

# A committed decision counts as full (+/-1.0) evidence for its own
# style's polarity. A decision that was *not* committed (still pending, or
# expired without ever being committed) counts as weaker evidence in the
# OPPOSITE direction -- the user was offered that style and did not take
# it -- at half the weight of an actual confirmation, since not confirming
# is a noisier signal (could be unrelated -- ran out of time, snapshot went
# stale -- not necessarily "I didn't want this style").
_CANCELLED_WEIGHT = 0.5

# Bounds the final per-goal hint value. Chosen relative to the optimizer's
# own base weight range (`6 - priority` spans 1..5 for priority 1..5, see
# optimizer.py): +/-3.0 is large enough to visibly re-order two goals that
# were close in priority (the exact scenario tests/test_personalization.py
# hand-verifies), without one session's history being able to swamp every
# declared priority tier outright regardless of how long that history gets.
_HINT_CLAMP = 3.0

_SAFETY_STYLES = frozenset({"defer", "optimize"})
_SPEND_STYLES = frozenset({"cash", "installment"})

DraftKind = Literal["profile", "plan", "restore"]
DraftStatus = Literal["pending", "committed", "expired"]
_PurchaseStyle = Literal["cash", "installment", "defer"]


@dataclass(frozen=True)
class DraftHistoryEntry:
    """One `drafts` row, already fetched -- the only shape
    `compute_priority_hint` consumes. Deliberately tiny (three fields, not
    the full ORM row) so a test can build one by hand with no database at
    all, the same way `optimizer.py`'s own tests build a `GoalSpec` by hand
    rather than going through a DB fixture."""

    kind: DraftKind
    status: DraftStatus
    result: dict  # drafts.result_json, verbatim (not yet unwrapped for 'restore').


def fetch_draft_history(
    engine_or_connection: Engine | Connection, *, session_id: str
) -> list[DraftHistoryEntry]:
    """Read-only: every `drafts` row this session has ever created (any
    kind/status), oldest first. No write, no new table, no new repository
    function -- queries the same `drafts` table `app.py`/`repository.py`
    already own, the same way `semantic/registry.py` (IL01) reads
    `cashflow_items` directly via a bound `Engine | Connection` parameter
    rather than adding a repository function for a read only that module
    needs (same `isinstance(Connection)` dispatch, see `semantic/
    registry.py`'s `query_metric`). Does not touch `plans`, `scenarios`, or
    `audit_events` -- everything this module needs (kind, status,
    result_json) already lives on `drafts` alone (see this module's
    docstring and docs/codemap.md's `app.py`/`repository.py` sections)."""

    def _run(connection: Connection) -> list[DraftHistoryEntry]:
        rows = connection.execute(
            select(drafts.c.kind, drafts.c.status, drafts.c.result_json)
            .where(drafts.c.session_id == session_id)
            .order_by(drafts.c.created_at)
        ).all()
        return [
            DraftHistoryEntry(kind=row.kind, status=row.status, result=row.result_json)
            for row in rows
        ]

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
    committed: bool
    funded_goal_ids: tuple[str, ...] = ()
    unmet_goal_ids: tuple[str, ...] = ()


def _classify(entry: DraftHistoryEntry) -> _Decision | None:
    """Maps one draft row to a `_Decision`, or `None` when it isn't a shape
    this module knows how to read (a `kind='profile'` draft, or any future
    scenario-result shape this module predates). Never guesses: an
    unrecognized shape is excluded from scoring, not mis-classified."""
    if entry.kind == "profile":
        return None

    result = entry.result
    if entry.kind == "restore":
        # B07.3: a restore draft wraps the restored plan's own result as
        # {"result": ..., "previous_plan_id": ...} -- see
        # repository.confirm_plan's docstring.
        result = result.get("result", {})

    committed = entry.status == "committed"

    payment_type = result.get("payment_type")
    if payment_type in ("cash", "installment", "defer"):
        return _Decision(style=payment_type, committed=committed)

    allocation = result.get("allocation")
    if isinstance(allocation, dict):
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
            style="optimize", committed=committed, funded_goal_ids=funded, unmet_goal_ids=unmet
        )

    return None


def compute_priority_hint(history: Sequence[DraftHistoryEntry]) -> dict[str, float]:
    """IL04.2/IL04.3's `priority_hint`. Pure and deterministic: the same
    `history` sequence always produces the same `dict` (no randomness, no
    clock) -- see this module's docstring for the behavioral signal.

    Two passes over the classified decisions:

    1. A single session-wide `tilt` scalar: safety-leaning styles
       (`defer`, a *committed* `optimize`) contribute +1 per confirmation
       (-0.5 per non-confirmation, i.e. evidence pointing the other way);
       spend-leaning styles (`cash`, `installment`) contribute -1 per
       confirmation (+0.5 per non-confirmation). This is the part of the
       signal purchase-style history (which carries no `goal_id`) can
       still contribute.
    2. A per-goal refinement, `goal_net`, built *only* from committed
       `optimize`-style decisions (the only decisions this module trusts
       enough to attribute to one specific goal): +1 for each decision
       where that goal_id was actually funded, -1 for each decision where
       it was left in `unmet_goals` despite the user confirming that plan.

    The returned dict has one entry per goal_id that has appeared (funded
    or unmet) in *any* optimize-style draft in the history (committed or
    not -- even a cancelled optimization draft means the session has at
    least expressed interest in exploring funding for that goal), each
    equal to `clamp(tilt + goal_net.get(goal_id, 0.0), -3.0, 3.0)`.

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

    for entry in history:
        decision = _classify(entry)
        if decision is None:
            continue

        polarity = 1.0 if decision.style in _SAFETY_STYLES else -1.0
        evidence_weight = 1.0 if decision.committed else -_CANCELLED_WEIGHT
        tilt += polarity * evidence_weight

        if decision.style == "optimize":
            observed_goal_ids.update(decision.funded_goal_ids)
            observed_goal_ids.update(decision.unmet_goal_ids)
            if decision.committed:
                for goal_id in decision.funded_goal_ids:
                    goal_net[goal_id] = goal_net.get(goal_id, 0.0) + 1.0
                for goal_id in decision.unmet_goal_ids:
                    goal_net[goal_id] = goal_net.get(goal_id, 0.0) - 1.0

    return {
        goal_id: max(-_HINT_CLAMP, min(_HINT_CLAMP, tilt + goal_net.get(goal_id, 0.0)))
        for goal_id in sorted(observed_goal_ids)
    }
