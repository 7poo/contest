"""IL04: tests for the personalization behavioral-scoring layer
(services/api/fintwin/personalization.py) and its optional, additive wiring
into optimizer.optimize_goals().

Same "hand-compute before trusting the code" discipline tests/test_optimizer.py
and tests/test_semantic.py already use: every expected number below is
worked out by hand in the test's own docstring first, not just asserted
because the code happened to produce it.
"""

from datetime import UTC, date, datetime, timedelta

from fintwin.db_schema import drafts, metadata
from fintwin.finance import Snapshot
from fintwin.optimizer import GoalSpec, _apply_priority_hint, _HintedGoalView, optimize_goals
from fintwin.personalization import (
    DraftHistoryEntry,
    compute_priority_hint,
    fetch_draft_history,
)
from fintwin.seed import seed_demo_session
from sqlalchemy import create_engine

# --- IL04.3: two different histories -> different, reproducible hints -----


def test_safety_favoring_and_spend_favoring_histories_produce_different_hints():
    """Hand-worked:

    History A (safety-favoring): one committed "plan" draft whose result is
    optimizer-shaped (has "allocation") and funded "g1" with nothing left
    unmet. Style is "optimize" (safety-leaning) and committed -> tilt =
    +1.0; "g1" was funded -> goal_net["g1"] = +1.0.
    hint_a["g1"] = 1.0 + 1.0 = 2.0.

    History B (spend-favoring): one committed "cash" purchase (style is
    spend-leaning and committed -> tilt += -1.0) plus one committed
    "restore" draft (B07.3's wrapped shape) whose *inner* result is
    optimizer-shaped and left "g1" unmet (style "optimize" is still
    safety-leaning *as a style*, and it was committed -> tilt += +1.0;
    but "g1" specifically was left unmet -> goal_net["g1"] = -1.0).
    tilt_b = -1.0 + 1.0 = 0.0. hint_b["g1"] = 0.0 + (-1.0) = -1.0.

    2.0 != -1.0: different histories produce different hints for the same
    goal, in the directionally-expected sign, and both are pure functions
    of their input (asserted by re-calling below).
    """
    history_a = [
        DraftHistoryEntry(
            kind="plan",
            status="committed",
            result={"allocation": {"g1": 500_000}, "unmet_goals": []},
        ),
    ]
    history_b = [
        DraftHistoryEntry(kind="plan", status="committed", result={"payment_type": "cash"}),
        DraftHistoryEntry(
            kind="restore",
            status="committed",
            result={
                "previous_plan_id": "p0",
                "result": {
                    "allocation": {"g1": 0},
                    "unmet_goals": [
                        {
                            "goal_id": "g1",
                            "name": "g1",
                            "shortfall_remaining_vnd": 500_000,
                            "reason": "lower priority",
                        }
                    ],
                },
            },
        ),
    ]

    hint_a = compute_priority_hint(history_a)
    hint_b = compute_priority_hint(history_b)

    assert hint_a == {"g1": 2.0}
    assert hint_b == {"g1": -1.0}
    assert hint_a != hint_b

    # Deterministic: same input, called repeatedly, same output every time
    # -- no randomness, no clock dependency.
    for _ in range(3):
        assert compute_priority_hint(history_a) == hint_a
        assert compute_priority_hint(history_b) == hint_b


def test_empty_history_produces_empty_hint():
    assert compute_priority_hint([]) == {}


def test_profile_drafts_and_unrecognized_shapes_are_excluded_from_scoring():
    """A `kind='profile'` draft (editing cashflow items/goals directly) is
    not a choice among purchase/optimize options, and a result shape this
    module doesn't recognize (e.g. a future scenario kind) must never be
    guessed at -- both must be silently excluded, not mis-scored."""
    history = [
        DraftHistoryEntry(kind="profile", status="committed", result={"as_of": "2026-11-28"}),
        DraftHistoryEntry(kind="plan", status="committed", result={"some_future_shape": True}),
    ]
    assert compute_priority_hint(history) == {}


def test_hint_is_clamped_to_a_bounded_range():
    """Ten committed optimize-kind drafts, all funding "g1" and nothing
    else: hand-computed tilt = 10 * 1.0 = 10.0, goal_net["g1"] = 10 * 1.0 =
    10.0 -> an unclamped sum of 20.0, clamped down to the documented +3.0
    bound (_HINT_CLAMP) so one long history cannot swamp every goal's
    declared priority tier outright."""
    history = [
        DraftHistoryEntry(
            kind="plan",
            status="committed",
            result={"allocation": {"g1": 1}, "unmet_goals": []},
        )
        for _ in range(10)
    ]
    assert compute_priority_hint(history) == {"g1": 3.0}


def test_goal_id_only_observed_through_optimize_style_drafts():
    """Purchase-style history alone (no optimize-kind draft at all)
    contributes to the global tilt but carries no goal_id at all (a
    purchase scenario has no `allocation`) -- the module must return `{}`
    rather than guessing which goal that tilt should apply to, per its own
    documented MVP limitation."""
    history = [
        DraftHistoryEntry(kind="plan", status="committed", result={"payment_type": "defer"}),
        DraftHistoryEntry(kind="plan", status="expired", result={"payment_type": "installment"}),
    ]
    assert compute_priority_hint(history) == {}


# --- fetch_draft_history: read-only against a real `drafts` table ---------


def _seeded_engine_with_drafts(tmp_path):
    """Fresh SQLite file (same pattern tests/test_semantic.py uses), seeded
    via the real seed_demo_session() for a valid (session, snapshot) pair,
    then two hand-inserted `drafts` rows -- this is the only place in this
    test file that writes to a database, and it is this test's own
    throwaway tmp_path file, never the shared dev fintwin.db."""
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'personalization.db'}")
    metadata.create_all(engine)
    session_id = "personalization-test-session"
    with engine.begin() as connection:
        seed_result = seed_demo_session(
            connection, session_id=session_id, snapshot_id="personalization-test-snapshot"
        )
        now = datetime.now(UTC)
        connection.execute(
            drafts.insert().values(
                id="draft-1",
                session_id=session_id,
                base_snapshot_id=seed_result.snapshot_id,
                base_version=seed_result.version,
                kind="plan",
                result_json={"payment_type": "cash"},
                status="committed",
                created_at=now,
                expires_at=now + timedelta(minutes=30),
            )
        )
        connection.execute(
            drafts.insert().values(
                id="draft-2",
                session_id=session_id,
                base_snapshot_id=seed_result.snapshot_id,
                base_version=seed_result.version,
                kind="plan",
                result_json={"allocation": {"demo-goal": 1_000_000}, "unmet_goals": []},
                status="expired",
                created_at=now + timedelta(seconds=1),
                expires_at=now + timedelta(minutes=30),
            )
        )
    return engine, session_id


def test_fetch_draft_history_reads_rows_in_creation_order(tmp_path):
    engine, session_id = _seeded_engine_with_drafts(tmp_path)

    history = fetch_draft_history(engine, session_id=session_id)
    assert [h.kind for h in history] == ["plan", "plan"]
    assert [h.status for h in history] == ["committed", "expired"]
    assert history[0].result == {"payment_type": "cash"}
    assert history[1].result == {"allocation": {"demo-goal": 1_000_000}, "unmet_goals": []}

    # Also accepts an already-open Connection directly (same
    # isinstance(Connection) dispatch semantic/registry.py's query_metric
    # uses), not just an Engine.
    with engine.connect() as connection:
        via_connection = fetch_draft_history(connection, session_id=session_id)
    assert via_connection == history


def test_fetch_draft_history_feeds_compute_priority_hint_end_to_end(tmp_path):
    """draft-1 ("cash", committed) -> tilt += -1.0. draft-2 (optimizer-
    shaped, funded "demo-goal", but status='expired' i.e. NOT committed)
    -> tilt += polarity(+1.0, "optimize" is safety-leaning) * weight(-0.5,
    not committed) = -0.5; goal_net is untouched by a non-committed
    decision (only committed optimize-kind decisions feed goal_net), but
    "demo-goal" still enters observed_goal_ids (it was referenced, funded>0,
    in that draft). Total tilt = -1.0 + -0.5 = -1.5 ->
    hint["demo-goal"] = -1.5 + 0.0 = -1.5.
    """
    engine, session_id = _seeded_engine_with_drafts(tmp_path)
    history = fetch_draft_history(engine, session_id=session_id)
    assert compute_priority_hint(history) == {"demo-goal": -1.5}


# --- optimizer.optimize_goals() wiring (IL04) -------------------------------


def _snapshot(*, balance_vnd, reserve_vnd, items=()):
    return Snapshot(
        id="s",
        as_of=date(2026, 11, 28),
        balance_vnd=balance_vnd,
        reserve_vnd=reserve_vnd,
        items=items,
    )


def test_optimize_goals_without_hint_matches_test_optimizer_fixture_exactly():
    """Backward compatibility is IL04's own acceptance bar (see
    docs/release-plan-intelligence.md's IL04 section): reuses the exact
    fixture from tests/test_optimizer.py's
    test_feasible_case_splits_scarce_headroom_by_priority_weighted_fraction
    (balance 50,000,000, reserve 10,000,000, g1 shortfall 30,000,000/
    priority 1, g2 shortfall 20,000,000/priority 3 -> hand-verified optimum
    g1=30,000,000, g2=10,000,000 there) and checks it is produced
    byte-for-byte identically whether `priority_hint` is omitted, `None`,
    or `{}`.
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
    baseline = optimize_goals(snapshot, goals, date(2027, 6, 1))
    assert baseline["allocation"] == {"g1": 30_000_000, "g2": 10_000_000}

    assert optimize_goals(snapshot, goals, date(2027, 6, 1), priority_hint=None) == baseline
    assert optimize_goals(snapshot, goals, date(2027, 6, 1), priority_hint={}) == baseline


def test_priority_hint_flips_allocation_toward_the_hinted_goal_hand_verified():
    """Same fixture as above (no-hint optimum: g1 fully funded at
    30,000,000, g2 only partially funded at 10,000,000 of its 20,000,000
    need -- see tests/test_optimizer.py). Hand-worked with
    `priority_hint={"g2": 10.0}`:

    g1's weight stays 6-1=5. g2's weight becomes (6-3)+10=13 (the hint is
    additive on the objective weight). Per-VND weights: g1 =
    5/30,000,000 ~= 1.667e-7; g2 = 13/20,000,000 = 6.5e-7 -- g2's per-VND
    weight is now the bigger one, so the fractional-knapsack-shaped LP
    should fill g2 to its own cap FIRST (20,000,000), then give the
    remaining 40,000,000 - 20,000,000 = 20,000,000 of headroom to g1
    (short by 10,000,000 of its 30,000,000 need) -- the exact reverse of
    the no-hint case.

    Checking optimality by hand the same way tests/test_optimizer.py does:
    enumerating this 2-variable LP's vertices (y1, y2 in [0,1],
    30*y1 + 20*y2 <= 40, in millions) gives candidates (0,0)->0, (1,0)->5,
    (0,1)->13, (1,0.5)->11.5, (2/3,1)->16.333 -- the last one is the
    unique maximum of `5*y1 + 13*y2`, confirming g1=20,000,000/g2=20,000,000
    is the hand-verified optimum, not just whatever the solver happened to
    return.

    Also independently re-derives the headroom constraint (never trusting
    _round_and_reverify blindly, same discipline as its own docstring):
    20,000,000 + 20,000,000 = 40,000,000 = the full headroom, so the
    post-solve integer re-check still ran and still produced a feasible,
    in-bounds, exactly-at-the-boundary integer result -- it was not
    skipped just because a hint was supplied.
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
    result = optimize_goals(snapshot, goals, date(2027, 6, 1), priority_hint={"g2": 10.0})

    assert result["feasible"] is True
    assert result["allocation"] == {"g1": 20_000_000, "g2": 20_000_000}
    assert result["unmet_goals"] == [
        {
            "goal_id": "g1",
            "name": "high priority",
            "shortfall_remaining_vnd": 10_000_000,
            "reason": "lower priority; remaining headroom allocated to higher-priority "
            "or hard-deadline goals first",
        }
    ]
    # Re-derive the reserve-floor invariant independently of
    # _round_and_reverify's own internals: never spend more than the real
    # headroom (balance - reserve), hint or no hint.
    assert sum(result["allocation"].values()) <= 50_000_000 - 10_000_000


# --- _apply_priority_hint: the mechanism itself, in isolation --------------


def test_apply_priority_hint_returns_the_same_objects_when_hint_is_empty():
    """Not just an equivalent list -- the literal same object, so a caller
    that omits `priority_hint` exercises the exact pre-IL04 code path
    through `_solve_lp`, with zero new allocation."""
    goals = [
        GoalSpec(
            goal_id="g1", name="g1", target_vnd=10, funded_vnd=0, deadline=date(2026, 12, 1), priority=1
        )
    ]
    assert _apply_priority_hint(goals, None) is goals
    assert _apply_priority_hint(goals, {}) is goals


def test_apply_priority_hint_floors_effective_weight_at_zero_never_negative():
    """goal has priority=5 -> base weight 6-5=1. A hint of -1000 would
    drive the effective weight to 1 + (-1000) = -999 without the floor;
    `_apply_priority_hint` must clamp that to exactly 0.0 (never flip its
    sign), which the view's `priority` field encodes as `6 - 0.0 = 6.0`.
    """
    goal = GoalSpec(
        goal_id="g1", name="g1", target_vnd=10, funded_vnd=0, deadline=date(2026, 12, 1), priority=5
    )
    [view] = _apply_priority_hint([goal], {"g1": -1000.0})
    assert isinstance(view, _HintedGoalView)
    assert view.goal_id == "g1"
    assert view.priority == 6.0
    assert view.shortfall_vnd == goal.shortfall_vnd
    assert view.deadline == goal.deadline


def test_apply_priority_hint_ignores_a_stale_goal_id_not_in_this_calls_list():
    """A hint referencing a goal_id that doesn't exist in this call's own
    goal list (e.g. stale personalization data for a goal the session no
    longer has) must be silently ignored for that id, never an error, and
    must not affect the goal(s) that *are* present."""
    goal = GoalSpec(
        goal_id="g1", name="g1", target_vnd=10, funded_vnd=0, deadline=date(2026, 12, 1), priority=1
    )
    [view] = _apply_priority_hint([goal], {"does-not-exist": 5.0})
    assert view.priority == 1.0  # base weight 6-1=5, hint doesn't apply -> unchanged
