"""Goal optimizer (B06). Pure function, integer-VND output, no I/O.

Turns a session's goals and the finance engine's own per-period cashflow
projection into a linear program (SciPy `linprog`, HiGHS method) and
decides, in integer VND, how much to allocate toward each goal's remaining
shortfall (`target_vnd - funded_vnd`) without ever letting the projected
balance drop below `reserve_vnd` at any point in the horizon, and without
ever funding a goal past that shortfall.

Modeling choices, stated explicitly because they are judgment calls, not
facts handed down by the spec:

- An allocation is modeled as a lump sum "set aside now, counted against
  the reserve floor from the moment it is decided until the goal's own
  deadline onward" -- not a drip-fed contribution schedule. Concretely: for
  every checkpoint date `t` (every date the baseline cashflow actually
  moves, unioned with every goal's own deadline), the constraint is

      balance_without_any_goal_funding(t) - reserve_vnd
          >= sum(x_g for g with deadline_g <= t)

  i.e. once a goal's deadline has passed, its allocation permanently counts
  against every later checkpoint's headroom too (it doesn't un-commit).
  This is the "per-period cashflow constraint" B06.1 asks for: a goal with
  an earlier deadline tightens the feasible region for every later
  checkpoint, exactly the way a real forced-early commitment would.
- `priority` (1 = highest, 5 = lowest per `docs/api-contract.md`'s
  `GoalInput`, which does not itself state a direction -- "1" reads as
  "top priority" in the FE form copy, `ProfileForm.tsx`'s "Ưu tiên 1..5"
  labels, so that convention is kept here) feeds the objective as a
  per-VND weight `(6 - priority) / shortfall_vnd`: maximizing the
  priority-weighted *fraction* of each goal's shortfall funded, not the
  raw VND amount, so a huge low-priority goal cannot out-weigh a small
  high-priority one purely by being expensive.
- `hard_deadline` is treated as a strict tier, not just a bigger weight: a
  single per-unit weight cannot *guarantee* hard-deadline goals are funded
  before soft ones in every possible combination of shortfall sizes (a
  low-priority hard goal with an astronomical shortfall has a tiny
  per-VND weight and could lose a shared pool of headroom to a
  high-priority soft goal with a tiny shortfall under a single-pass LP --
  verified by hand while designing this module, see HANDOFF.md). So this
  solves two separate LPs in sequence ("two-phase"): phase 1 optimizes
  only the hard-deadline goals against the real per-period headroom;
  phase 2 fixes those amounts and optimizes the soft goals against
  whatever headroom phase 1 left over. Hard-deadline goals can never be
  starved by a soft goal, by construction, not by tuning a constant.
- Reserve is read straight from `finance.safe_to_spend()`'s own
  `reserve_vnd` and never adjusted -- this module only ever *subtracts*
  goal allocations from headroom above that floor, never the floor itself.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from scipy.optimize import linprog

from .finance import Snapshot, safe_to_spend

# Objective weight per goal is (6 - priority) / shortfall_vnd, so priority 1
# (highest) weighs 5x a tied priority-5 goal's per-VND share of headroom.
_PRIORITY_WEIGHT_CEILING = 6


class OptimizerError(Exception):
    """Base class for an optimizer-internal failure (never raised for an
    ordinary "not enough headroom" case -- that is reported as a normal
    result with `feasible` and `unmet_goals`, not an exception)."""


class OptimizerRoundingFailed(OptimizerError):
    """B06.2: the post-rounding integer re-check failed. Caught by
    `optimize_goals`, which reports `feasible: False` with a reason instead
    of ever returning a number that was not independently re-verified."""


class OptimizerInfeasible(OptimizerError):
    """A phase's LP itself reported infeasible/unbounded. Should not happen
    given every phase's feasible region always contains the all-zero
    vector (headroom is proven >= 0 at every checkpoint before either
    phase runs), but is not assumed away -- see `optimize_goals`."""


@dataclass(frozen=True)
class GoalSpec:
    """Caller-supplied view of one goal. `goal_id` must be stable across a
    session (the DB row id) so the result's `allocation`/`unmet_goals` can
    reference a specific goal unambiguously."""

    goal_id: str
    name: str
    target_vnd: int
    funded_vnd: int
    deadline: date
    priority: int
    hard_deadline: bool = False

    @property
    def shortfall_vnd(self) -> int:
        return self.target_vnd - self.funded_vnd


def _balance_at(series: list[dict], day: date) -> int:
    """Baseline balance as of `day`, using the latest series point on or
    before `day` (balance holds constant between cashflow events). `series`
    is `safe_to_spend()`'s own series: sorted ascending by date, dates as
    ISO strings, first point always `snapshot.as_of`."""
    balance = series[0]["balance_vnd"]
    for point in series:
        point_date = date.fromisoformat(point["date"])
        if point_date > day:
            break
        balance = point["balance_vnd"]
    return balance


def _solve_lp(
    goals: Sequence[GoalSpec], checkpoints: list[date], headroom: dict[date, int]
) -> dict[str, float]:
    """One LP over exactly `goals` (continuous relaxation). `headroom[t]`
    must already be the amount these goals alone are allowed to consume at
    checkpoint `t` (phase 2 passes headroom net of phase 1's allocations).
    Returns a goal_id -> continuous VND dict; never raises for the
    all-zero-allocation point, since every `headroom[t]` passed in here is
    guaranteed >= 0 by the caller before either phase runs.

    The LP variable solved for is `y_g = x_g / shortfall_vnd` (the *fraction*
    of each goal's own shortfall funded, bounded in [0, 1]), not the raw VND
    amount `x_g` -- discovered the hard way while hand-verifying this
    module's own fixture (see HANDOFF.md's B06 entry): with `x_g` as the
    variable, the objective's per-VND weights `(6 - priority) / shortfall`
    are tiny (shortfalls are VND amounts, often >= 10^7), and HiGHS's
    default tolerances treated two decimal LP cases -- that this module's
    own hand-worked numbers proved had a strictly better feasible point --
    as already optimal after zero simplex iterations. The exact same LP,
    rewritten in terms of `y_g` (objective coefficients `6 - priority`,
    O(1); constraint coefficients `shortfall_vnd` moved onto the matrix
    instead of the objective), reproduces the hand-verified optimum
    exactly. This is not a hypothetical: it is the literal bug this
    module shipped with on the first pass, caught only because the task
    required hand-verifying the LP's expected output before trusting the
    solver's `success` flag.
    """
    if not goals:
        return {}
    objective = [-(_PRIORITY_WEIGHT_CEILING - g.priority) for g in goals]
    bounds = [(0.0, 1.0) for _ in goals]
    a_ub: list[list[float]] = []
    b_ub: list[float] = []
    for t in checkpoints:
        row = [float(g.shortfall_vnd) if g.deadline <= t else 0.0 for g in goals]
        if any(row):
            a_ub.append(row)
            b_ub.append(float(headroom[t]))
    result = linprog(
        objective,
        A_ub=a_ub or None,
        b_ub=b_ub or None,
        bounds=bounds,
        method="highs",
    )
    if not result.success:
        raise OptimizerInfeasible(result.message)
    return {
        g.goal_id: fraction * g.shortfall_vnd
        for g, fraction in zip(goals, result.x, strict=True)
    }


def _round_and_reverify(
    goals: Sequence[GoalSpec],
    checkpoints: list[date],
    headroom: dict[date, int],
    continuous: dict[str, float],
) -> tuple[dict[str, int], list[dict]]:
    """B06.2's mandatory step: round the solver's continuous VND amounts to
    integer VND, then re-derive every constraint from scratch in pure
    integer arithmetic -- never trusting the solver's own `success` flag
    for the number that actually gets published.

    Rounding rule is floor (with a tiny epsilon to absorb float noise on an
    otherwise-exact value): floor only ever *shrinks* an amount, and every
    constraint here is an upper bound (`x <= shortfall`, `sum(x) <=
    headroom`), so shrinking a value that satisfied an upper bound keeps
    satisfying it. That is an argument for why this should always pass, not
    a reason to skip re-deriving and checking it explicitly below.
    """
    allocation = {
        g.goal_id: max(0, min(math.floor(continuous.get(g.goal_id, 0.0) + 1e-6), g.shortfall_vnd))
        for g in goals
    }

    by_id = {g.goal_id: g for g in goals}
    for t in checkpoints:
        spent = sum(
            amount for goal_id, amount in allocation.items() if by_id[goal_id].deadline <= t
        )
        if spent > headroom[t]:
            raise OptimizerRoundingFailed(
                f"rounded allocation {spent:,} VND exceeds headroom "
                f"{headroom[t]:,} VND at checkpoint {t.isoformat()}"
            )
    for g in goals:
        if not (0 <= allocation[g.goal_id] <= g.shortfall_vnd):
            raise OptimizerRoundingFailed(
                f"goal {g.goal_id!r} allocation {allocation[g.goal_id]:,} VND "
                f"out of bounds [0, {g.shortfall_vnd:,}] after rounding"
            )

    unmet = []
    for g in goals:
        remaining = g.shortfall_vnd - allocation[g.goal_id]
        if remaining > 0:
            reason = (
                "hard deadline cannot be fully funded without breaching the reserve floor"
                if g.hard_deadline
                else "lower priority; remaining headroom allocated to higher-priority "
                "or hard-deadline goals first"
            )
            unmet.append(
                {
                    "goal_id": g.goal_id,
                    "name": g.name,
                    "shortfall_remaining_vnd": remaining,
                    "reason": reason,
                }
            )
    return allocation, unmet


def optimize_goals(snapshot: Snapshot, goals: Sequence[GoalSpec], horizon_date: date) -> dict:
    """B06.1-B06.3. Never raises for an ordinary infeasible-allocation case
    (reported via the return value's `feasible`/`reason`/`unmet_goals`);
    raises `ValueError` only for a malformed request (bad dates), which the
    caller maps to 422, matching `finance.py`'s own convention.
    """
    if horizon_date < snapshot.as_of:
        raise ValueError("horizon precedes snapshot")
    for g in goals:
        if g.deadline < snapshot.as_of:
            raise ValueError(f"goal {g.goal_id!r} deadline precedes snapshot as_of")
        if g.deadline > horizon_date:
            raise ValueError(f"goal {g.goal_id!r} deadline exceeds horizon_date")

    baseline = safe_to_spend(snapshot, horizon_date)
    reserve_vnd = baseline["reserve_vnd"]

    # The reserve floor is never the optimizer's to lower: if the existing
    # cashflow alone (zero goal funding) already breaches it somewhere in
    # the horizon, that is reported as globally infeasible before the LP
    # ever runs -- no allocation could fix a problem goal funding didn't
    # cause (B06.4's "cashflow goes negative even with zero allocation").
    if baseline["shortfall_vnd"] > 0:
        return {
            "snapshot_id": snapshot.id,
            "horizon_date": horizon_date.isoformat(),
            "feasible": False,
            "reason": (
                "projected cashflow already breaches the reserve floor by "
                f"{baseline['shortfall_vnd']:,} VND before any goal funding"
            ),
            "reserve_vnd": reserve_vnd,
            "minimum_balance_vnd": baseline["minimum_balance_vnd"],
            "allocation": {g.goal_id: 0 for g in goals},
            "unmet_goals": [
                {
                    "goal_id": g.goal_id,
                    "name": g.name,
                    "shortfall_remaining_vnd": g.shortfall_vnd,
                    "reason": "baseline cashflow (ignoring every goal) already "
                    "breaches the reserve floor",
                }
                for g in goals
                if g.shortfall_vnd > 0
            ],
        }

    series = baseline["series"]
    fundable = [g for g in goals if g.shortfall_vnd > 0]
    checkpoints = sorted(
        {date.fromisoformat(p["date"]) for p in series} | {g.deadline for g in fundable}
    )
    # Proven >= 0 for every checkpoint: each value reuses a balance that is
    # already one of the points `safe_to_spend()` checked above (the
    # baseline's own minimum over the whole series was >= reserve_vnd).
    headroom = {t: _balance_at(series, t) - reserve_vnd for t in checkpoints}

    hard_goals = [g for g in fundable if g.hard_deadline]
    soft_goals = [g for g in fundable if not g.hard_deadline]

    hard_continuous = _solve_lp(hard_goals, checkpoints, headroom)
    remaining_headroom = {
        t: headroom[t] - sum(hard_continuous[g.goal_id] for g in hard_goals if g.deadline <= t)
        for t in checkpoints
    }
    soft_continuous = _solve_lp(soft_goals, checkpoints, remaining_headroom)
    continuous = hard_continuous | soft_continuous

    try:
        allocation_fundable, unmet = _round_and_reverify(fundable, checkpoints, headroom, continuous)
    except OptimizerRoundingFailed as exc:
        return {
            "snapshot_id": snapshot.id,
            "horizon_date": horizon_date.isoformat(),
            "feasible": False,
            "reason": f"integer rounding could not be safely re-verified: {exc}",
            "reserve_vnd": reserve_vnd,
            "minimum_balance_vnd": baseline["minimum_balance_vnd"],
            "allocation": {g.goal_id: 0 for g in goals},
            "unmet_goals": [
                {
                    "goal_id": g.goal_id,
                    "name": g.name,
                    "shortfall_remaining_vnd": g.shortfall_vnd,
                    "reason": "rounding safety check failed; no allocation published",
                }
                for g in goals
                if g.shortfall_vnd > 0
            ],
        }

    allocation = {g.goal_id: 0 for g in goals} | allocation_fundable
    reason = (
        f"{len(unmet)} goal(s) could not be fully funded within the reserve floor; "
        "see unmet_goals"
        if unmet
        else None
    )
    return {
        "snapshot_id": snapshot.id,
        "horizon_date": horizon_date.isoformat(),
        "feasible": True,
        "reason": reason,
        "reserve_vnd": reserve_vnd,
        "minimum_balance_vnd": baseline["minimum_balance_vnd"],
        "allocation": allocation,
        "unmet_goals": unmet,
    }
