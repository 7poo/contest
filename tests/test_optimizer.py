"""Tests for the B06 goal optimizer (services/api/fintwin/optimizer.py).

Every fixture below is hand-computed in the docstring of its test (same
convention `tests/test_finance.py` uses for the B05.1 recurrence fix) --
these are not "the solver ran and the test passed" assertions; the expected
numbers are worked out from the LP by hand first, then checked against
what the code actually returns.
"""

from datetime import date

import pytest
from fintwin.finance import CashItem, Snapshot
from fintwin.forecast_risk import MonthlyForecast, compare_monthly_forecast_risk
from fintwin.optimizer import (
    GoalSpec,
    OptimizerRoundingFailed,
    _round_and_reverify,
    optimize_goals,
)


def _snapshot(*, balance_vnd, reserve_vnd, items=()):
    return Snapshot(
        id="s",
        as_of=date(2026, 11, 28),
        balance_vnd=balance_vnd,
        reserve_vnd=reserve_vnd,
        items=items,
    )


# --- B06.4 case 1: a feasible case, with real competition for headroom -----


def test_feasible_case_splits_scarce_headroom_by_priority_weighted_fraction():
    """Hand-worked LP: balance 50,000,000, reserve 10,000,000, no cashflow
    items -> headroom is flat at 40,000,000 at every checkpoint (nothing
    ever changes the baseline balance).

    Two soft goals, total shortfall 50,000,000 > 40,000,000 available, so
    the solver must choose how to split it:
      G1: shortfall 30,000,000, priority 1 (weight (6-1)/30,000,000 = 1/6,000,000)
      G2: shortfall 20,000,000, priority 3 (weight (6-3)/20,000,000 = 3/20,000,000 = 1/6,666,667)
    G1's per-VND weight is bigger (1/6,000,000 > 1/6,666,667), so the LP
    (a fractional-knapsack-shaped problem) should spend on G1 first up to
    its own cap (30,000,000), then give whatever headroom is left
    (40,000,000 - 30,000,000 = 10,000,000) to G2. Checking that is in fact
    optimal: that split's objective is
      (1/6,000,000)*30,000,000 + (3/20,000,000)*10,000,000 = 5 + 1.5 = 6.5
    versus, e.g., funding G2 fully (20,000,000) and G1 with the remaining
    20,000,000: (1/6,000,000)*20,000,000 + 3 = 3.333... + 3 = 6.333... < 6.5.
    So G1 fully funded (30,000,000) / G2 partially funded (10,000,000) is
    the hand-verified optimum, and G2's remaining 10,000,000 shortfall
    should show up in `unmet_goals`.
    """
    snapshot = _snapshot(balance_vnd=50_000_000, reserve_vnd=10_000_000)
    goals = [
        GoalSpec(
            goal_id="g1",
            name="high priority",
            target_vnd=30_000_000,
            funded_vnd=0,
            deadline=date(2027, 1, 1),
            priority=1,
        ),
        GoalSpec(
            goal_id="g2",
            name="medium priority",
            target_vnd=20_000_000,
            funded_vnd=0,
            deadline=date(2027, 6, 1),
            priority=3,
        ),
    ]
    result = optimize_goals(snapshot, goals, date(2027, 6, 1))

    assert result["feasible"] is True
    assert result["reserve_vnd"] == 10_000_000
    assert result["allocation"] == {"g1": 30_000_000, "g2": 10_000_000}
    assert result["unmet_goals"] == [
        {
            "goal_id": "g2",
            "name": "medium priority",
            "shortfall_remaining_vnd": 10_000_000,
            "reason": "lower priority; remaining headroom allocated to higher-priority "
            "or hard-deadline goals first",
        }
    ]
    assert result["reason"] == "1 goal(s) could not be fully funded within the reserve floor; see unmet_goals"


# --- B06.4 case 2: a hard deadline that's infeasible (to fully fund) -------


def test_hard_deadline_cannot_be_fully_funded_before_income_arrives():
    """Hand-worked LP: balance 10,000,000, reserve 8,000,000, a one-off
    +15,000,000 income on 2027-03-01. Headroom before that income lands is
    flat at 10,000,000 - 8,000,000 = 2,000,000; after it lands, headroom is
    25,000,000 - 8,000,000 = 17,000,000.

    A single hard-deadline goal needs 5,000,000 by 2026-12-15 -- before the
    income arrives. At the checkpoint for that deadline, headroom is only
    2,000,000, which is strictly less than the 5,000,000 shortfall, so the
    goal cannot be fully funded without breaching the reserve floor: the
    solver's only valid choice at that checkpoint is x <= 2,000,000, so the
    hand-verified optimum is exactly 2,000,000 (not 5,000,000, and not 0 --
    0 would leave headroom unused for no reason, which is not what maximizing
    the objective does for a goal that is still allowed more).
    """
    snapshot = _snapshot(
        balance_vnd=10_000_000,
        reserve_vnd=8_000_000,
        items=(CashItem(date(2027, 3, 1), 15_000_000, "bonus income"),),
    )
    goals = [
        GoalSpec(
            goal_id="gh",
            name="hard goal",
            target_vnd=5_000_000,
            funded_vnd=0,
            deadline=date(2026, 12, 15),
            priority=1,
            hard_deadline=True,
        )
    ]
    result = optimize_goals(snapshot, goals, date(2027, 3, 1))

    assert result["feasible"] is True  # the overall problem has a valid solution
    assert result["allocation"] == {"gh": 2_000_000}
    assert result["unmet_goals"] == [
        {
            "goal_id": "gh",
            "name": "hard goal",
            "shortfall_remaining_vnd": 3_000_000,
            "reason": "hard deadline cannot be fully funded without breaching the reserve floor",
        }
    ]


# --- B06.4 case 3: cashflow goes negative even with zero allocation --------


def test_baseline_shortfall_reported_infeasible_before_any_goal_funding():
    """Balance 5,000,000 is already below the 10,000,000 reserve at
    `as_of`, with zero cashflow items and zero goal funding -- the reserve
    floor is breached by exactly 5,000,000 before the optimizer ever
    allocates a single VND to any goal. Must be reported as globally
    infeasible, not blamed on (or blurred into) the goal it happens to be
    asked about.
    """
    snapshot = _snapshot(balance_vnd=5_000_000, reserve_vnd=10_000_000)
    goals = [
        GoalSpec(
            goal_id="g1",
            name="irrelevant goal",
            target_vnd=1_000_000,
            funded_vnd=0,
            deadline=date(2026, 12, 1),
            priority=2,
        )
    ]
    result = optimize_goals(snapshot, goals, date(2026, 12, 1))

    assert result["feasible"] is False
    assert "5,000,000" in result["reason"]
    assert result["allocation"] == {"g1": 0}
    assert result["unmet_goals"] == [
        {
            "goal_id": "g1",
            "name": "irrelevant goal",
            "shortfall_remaining_vnd": 1_000_000,
            "reason": "baseline cashflow (ignoring every goal) already breaches the reserve floor",
        }
    ]


def test_baseline_infeasible_with_no_goals_at_all():
    """Same breach as above, but with an empty goal list -- must not crash
    or require at least one goal to detect the baseline problem."""
    snapshot = _snapshot(balance_vnd=5_000_000, reserve_vnd=10_000_000)
    result = optimize_goals(snapshot, [], date(2026, 12, 1))
    assert result["feasible"] is False
    assert result["allocation"] == {}
    assert result["unmet_goals"] == []


# --- B06.4 case 4: determinism ---------------------------------------------


def test_same_input_produces_the_same_output_every_time():
    """HiGHS is a deterministic solver for a fixed LP (no random seed, no
    threading nondeterminism at this problem size), but that is exactly
    the kind of solver-internals assumption AGENTS.md says not to trust
    without checking -- so this actually re-runs it and compares the full
    result dict byte-for-byte, five times, rather than asserting it once.
    """
    snapshot = _snapshot(balance_vnd=50_000_000, reserve_vnd=10_000_000)
    goals = [
        GoalSpec(
            goal_id="g1",
            name="high priority",
            target_vnd=30_000_000,
            funded_vnd=0,
            deadline=date(2027, 1, 1),
            priority=1,
        ),
        GoalSpec(
            goal_id="g2",
            name="medium priority",
            target_vnd=20_000_000,
            funded_vnd=0,
            deadline=date(2027, 6, 1),
            priority=3,
        ),
    ]
    first = optimize_goals(snapshot, goals, date(2027, 6, 1))
    for _ in range(4):
        again = optimize_goals(snapshot, goals, date(2027, 6, 1))
        assert again == first


# --- Two-phase hard-before-soft guarantee (beyond the mandated 4 cases) ----


def test_hard_deadline_goal_is_fully_funded_before_a_bigger_higher_priority_soft_goal():
    """This is the exact failure mode a single-pass priority-weighted LP
    (no hard/soft phase split) would get wrong, which is why this module
    solves hard-deadline goals in their own phase first (see optimizer.py's
    module docstring) -- demonstrated here, not just asserted.

    balance 100,000,000, reserve 0 -> headroom flat at 100,000,000.
      G_hard: shortfall 90,000,000, priority 5 (lowest), hard_deadline=True
      G_soft: shortfall 50,000,000, priority 1 (highest), hard_deadline=False
    Naive per-VND weights: hard = (6-5)/90,000,000 = 1/90,000,000 ~= 1.11e-8;
    soft = (6-1)/50,000,000 = 1/10,000,000 = 1e-7. The naive weight favors
    the soft goal ~9x per VND, so a single-pass weighted LP would fund the
    soft goal fully first (50,000,000) and leave only 50,000,000 of the
    100,000,000 for the hard goal -- 40,000,000 short of its 90,000,000
    requirement, despite being marked hard_deadline.

    This module's two-phase approach instead solves the hard goal alone
    first: max x_hard s.t. x_hard <= 90,000,000 (own cap) and <= 100,000,000
    (headroom) -> x_hard = 90,000,000 (fully funded). Phase 2 then gives the
    soft goal whatever is left: 100,000,000 - 90,000,000 = 10,000,000 of its
    50,000,000 need.
    """
    snapshot = _snapshot(balance_vnd=100_000_000, reserve_vnd=0)
    goals = [
        GoalSpec(
            goal_id="hard",
            name="hard, low priority, huge shortfall",
            target_vnd=90_000_000,
            funded_vnd=0,
            deadline=date(2027, 1, 1),
            priority=5,
            hard_deadline=True,
        ),
        GoalSpec(
            goal_id="soft",
            name="soft, high priority, smaller shortfall",
            target_vnd=50_000_000,
            funded_vnd=0,
            deadline=date(2027, 1, 1),
            priority=1,
            hard_deadline=False,
        ),
    ]
    result = optimize_goals(snapshot, goals, date(2027, 1, 1))

    assert result["feasible"] is True
    assert result["allocation"] == {"hard": 90_000_000, "soft": 10_000_000}
    assert result["unmet_goals"] == [
        {
            "goal_id": "soft",
            "name": "soft, high priority, smaller shortfall",
            "shortfall_remaining_vnd": 40_000_000,
            "reason": "lower priority; remaining headroom allocated to higher-priority "
            "or hard-deadline goals first",
        }
    ]


# --- Already-funded goals are passed through, never treated as unmet ------


def test_already_funded_goal_is_not_in_unmet_and_consumes_no_headroom():
    snapshot = _snapshot(balance_vnd=50_000_000, reserve_vnd=10_000_000)
    goals = [
        GoalSpec(
            goal_id="done",
            name="already funded",
            target_vnd=5_000_000,
            funded_vnd=5_000_000,
            deadline=date(2027, 1, 1),
            priority=1,
        ),
        GoalSpec(
            goal_id="g2",
            name="needs funding",
            target_vnd=20_000_000,
            funded_vnd=0,
            deadline=date(2027, 1, 1),
            priority=1,
        ),
    ]
    result = optimize_goals(snapshot, goals, date(2027, 1, 1))
    assert result["feasible"] is True
    assert result["allocation"] == {"done": 0, "g2": 20_000_000}
    assert result["unmet_goals"] == []


# --- B06.2's post-rounding re-check, exercised directly --------------------


def test_round_and_reverify_rejects_a_manufactured_over_budget_allocation():
    """Directly exercises the B06.2 safety net (independent of whether the
    solver itself would ever actually produce such a value) -- the step the
    task explicitly warns is the one most likely to be skipped under time
    pressure. A continuous "solution" that spends more than the checkpoint's
    headroom must be rejected, not floored-and-published.
    """
    goal = GoalSpec(
        goal_id="x",
        name="x",
        target_vnd=10,
        funded_vnd=0,
        deadline=date(2026, 12, 1),
        priority=1,
    )
    checkpoints = [date(2026, 12, 1)]
    headroom = {date(2026, 12, 1): 5}
    with pytest.raises(OptimizerRoundingFailed):
        _round_and_reverify([goal], checkpoints, headroom, {"x": 9.0})


def test_optimize_goals_reports_infeasible_rather_than_raise_on_rounding_failure():
    """Same safety net, but through the public `optimize_goals` entry point:
    even if the solver ever lied about what it could satisfy, the caller
    gets a normal `feasible: False` result with a reason, never an
    unhandled exception or a published-but-wrong number.

    Forced by monkeypatching `_solve_lp` to always claim every goal is
    fully funded, regardless of headroom. Reuses the scarce-headroom
    fixture from `test_feasible_case_splits_scarce_headroom_by_priority_weighted_fraction`
    (shortfalls sum to 50,000,000 against only 40,000,000 of real
    headroom), so claiming both goals fully funded (50,000,000 total) is a
    lie the per-goal shortfall clip alone cannot hide -- it only becomes
    visible at the aggregate per-checkpoint re-check, which is exactly the
    step this is verifying is not skipped.
    """
    import fintwin.optimizer as optimizer_module

    snapshot = _snapshot(balance_vnd=50_000_000, reserve_vnd=10_000_000)
    goals = [
        GoalSpec(
            goal_id="g1",
            name="g1",
            target_vnd=30_000_000,
            funded_vnd=0,
            deadline=date(2027, 1, 1),
            priority=1,
        ),
        GoalSpec(
            goal_id="g2",
            name="g2",
            target_vnd=20_000_000,
            funded_vnd=0,
            deadline=date(2027, 6, 1),
            priority=3,
        ),
    ]

    def _lying_solver(goals_arg, checkpoints, headroom):
        # Ignore headroom entirely; always claim full funding.
        return {g.goal_id: float(g.shortfall_vnd) for g in goals_arg}

    original = optimizer_module._solve_lp
    optimizer_module._solve_lp = _lying_solver
    try:
        result = optimize_goals(snapshot, goals, date(2027, 6, 1))
    finally:
        optimizer_module._solve_lp = original

    assert result["feasible"] is False
    assert "rounding" in result["reason"]
    assert result["allocation"] == {"g1": 0, "g2": 0}


# --- Request-level validation (deadline/horizon ordering) ------------------


def test_goal_deadline_after_horizon_is_rejected():
    snapshot = _snapshot(balance_vnd=50_000_000, reserve_vnd=10_000_000)
    goals = [
        GoalSpec(
            goal_id="g1",
            name="g1",
            target_vnd=1_000_000,
            funded_vnd=0,
            deadline=date(2028, 1, 1),
            priority=1,
        )
    ]
    with pytest.raises(ValueError):
        optimize_goals(snapshot, goals, date(2027, 1, 1))


def test_horizon_before_snapshot_as_of_is_rejected():
    snapshot = _snapshot(balance_vnd=50_000_000, reserve_vnd=10_000_000)
    with pytest.raises(ValueError):
        optimize_goals(snapshot, [], date(2020, 1, 1))


# --- L6.1b: forecast_risk gate (docs/release-plan-intelligence.md's
# "L6.1b" checklist item) -----------------------------------------------


def _forecast_and_horizon(*, predicted_expense_vnd, predicted_income_vnd):
    """Shared fixture for the L6.1b gate tests below. `snapshot` has no
    planned/recurring items at all, so `optimize_goals()`'s own baseline
    check (`safe_to_spend()` on the unmodified snapshot) is always
    `shortfall_vnd == 0`: balance stays flat at 50,000,000 the entire
    horizon, 40,000,000 above the 10,000,000 reserve. Every case below
    therefore starts from "baseline passes" by construction, isolating
    what the gate itself does with the *stress* side.

    `compare_monthly_forecast_risk()`'s stress snapshot replaces the whole
    forecast month with one expense on 2026-12-01 and one income on
    2026-12-31 (see `forecast_risk.py`). Hand-worked balance series for the
    stress case, starting at 50,000,000:
      2026-12-01: 50,000,000 - predicted_expense_vnd
      2026-12-31: that value + predicted_income_vnd
    `shortfall_vnd` (from `finance.safe_to_spend`) is
    `max(0, reserve_vnd - min(balance over the series))` = `max(0,
    10,000,000 - min(50,000,000, 50,000,000 - predicted_expense_vnd,
    50,000,000 - predicted_expense_vnd + predicted_income_vnd))`.
    """
    snapshot = _snapshot(balance_vnd=50_000_000, reserve_vnd=10_000_000)
    horizon_date = date(2027, 1, 31)
    forecast = MonthlyForecast(
        snapshot_id=snapshot.id,
        month_start=date(2026, 12, 1),
        predicted_income_vnd=predicted_income_vnd,
        predicted_expense_vnd=predicted_expense_vnd,
        source="ledger",
        basis="synthetic",
        seed_version="demo-ledger-v2",
        cutoff_date=date(2026, 10, 31),
    )
    forecast_risk = compare_monthly_forecast_risk(snapshot, forecast, horizon_date)
    return snapshot, horizon_date, forecast_risk


def test_forecast_risk_gate_refuses_feasible_when_stress_month_breaches_reserve():
    """Baseline passes (see `_forecast_and_horizon`'s docstring), but the
    stress month's 80,000,000 expense on 2026-12-01 alone drops the balance
    to 50,000,000 - 80,000,000 = -30,000,000 -- 40,000,000 below the
    10,000,000 reserve -- before the 5,000,000 forecast income arrives on
    2026-12-31. `shortfall_vnd = 10,000,000 - (-30,000,000) = 40,000,000 >
    0`, so the gate must force `feasible` to `False` even though the
    baseline-only check (computed first, inside `optimize_goals`, with zero
    goals) reported `True`.
    """
    snapshot, horizon_date, forecast_risk = _forecast_and_horizon(
        predicted_expense_vnd=80_000_000, predicted_income_vnd=5_000_000
    )
    assert forecast_risk.stress.shortfall_vnd == 40_000_000  # hand-verified above

    result = optimize_goals(snapshot, [], horizon_date, forecast_risk=forecast_risk)

    assert result["baseline_feasible"] is True
    assert result["feasible"] is False
    assert result["forecast_risk_checked"] is True
    assert result["forecast_stress_breach"] is True
    assert result["forecast_basis_calibrated"] is False  # basis is "synthetic", not "historical"
    assert result["forecast_risk_basis"] == "synthetic"
    assert result["forecast_risk_source"] == "ledger"
    assert "40,000,000" in result["reason"]
    assert "feasible" in result["reason"]


def test_forecast_risk_gate_does_not_false_block_when_stress_also_passes():
    """Same baseline, but a small forecast expense (5,000,000) never pushes
    the stress-case balance below the reserve: minimum stress balance is
    50,000,000 - 5,000,000 = 45,000,000 >= 10,000,000 reserve, so
    `shortfall_vnd == 0` on the stress side too. The gate must not flip an
    otherwise-feasible result to infeasible just because a forecast_risk
    was supplied -- only an actual breach should do that.
    """
    snapshot, horizon_date, forecast_risk = _forecast_and_horizon(
        predicted_expense_vnd=5_000_000, predicted_income_vnd=5_000_000
    )
    assert forecast_risk.stress.shortfall_vnd == 0  # hand-verified above

    result = optimize_goals(snapshot, [], horizon_date, forecast_risk=forecast_risk)

    assert result["feasible"] is True
    assert result["baseline_feasible"] is True
    assert result["forecast_risk_checked"] is True
    assert result["forecast_stress_breach"] is False


def test_forecast_risk_gate_rejects_mismatched_snapshot_or_horizon():
    """A `forecast_risk` computed against a different snapshot or horizon
    than this `optimize_goals()` call is a malformed request (a stale or
    swapped-in comparison), not a normal infeasible result -- raised as
    `ValueError`, the same convention every other request-shape error in
    this module uses (mapped to 422 by the route layer)."""
    snapshot, horizon_date, forecast_risk = _forecast_and_horizon(
        predicted_expense_vnd=5_000_000, predicted_income_vnd=5_000_000
    )
    other_snapshot = Snapshot(
        id="other-snapshot",
        as_of=date(2026, 11, 28),
        balance_vnd=50_000_000,
        reserve_vnd=10_000_000,
        items=(),
    )
    with pytest.raises(ValueError):
        optimize_goals(other_snapshot, [], horizon_date, forecast_risk=forecast_risk)
    with pytest.raises(ValueError):
        optimize_goals(snapshot, [], date(2027, 6, 30), forecast_risk=forecast_risk)


def test_optimize_goals_without_forecast_risk_is_byte_for_byte_unchanged():
    """L6.1b transparency/no-regression check, same spirit as IL04's
    `test_optimize_goals_route_matches_direct_call_with_no_hint_for_fresh_session`:
    omitting `forecast_risk` (every caller before this slice, and the
    default) must reproduce the exact pre-L6.1b result dict -- no new keys
    silently added, nothing recomputed differently.
    """
    snapshot = _snapshot(balance_vnd=50_000_000, reserve_vnd=10_000_000)
    goals = [
        GoalSpec(
            goal_id="g1",
            name="high priority",
            target_vnd=30_000_000,
            funded_vnd=0,
            deadline=date(2027, 1, 1),
            priority=1,
        )
    ]
    result = optimize_goals(snapshot, goals, date(2027, 6, 1))
    assert set(result.keys()) == {
        "snapshot_id",
        "horizon_date",
        "feasible",
        "reason",
        "reserve_vnd",
        "minimum_balance_vnd",
        "allocation",
        "unmet_goals",
    }
    assert result["feasible"] is True
    assert result["allocation"] == {"g1": 30_000_000}
