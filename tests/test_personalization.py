"""IL04: tests for the personalization behavioral-scoring layer
(services/api/fintwin/personalization.py) and its optional, additive wiring
into optimizer.optimize_goals().

Same "hand-compute before trusting the code" discipline tests/test_optimizer.py
and tests/test_semantic.py already use: every expected number below is
worked out by hand in the test's own docstring first, not just asserted
because the code happened to produce it.
"""

from datetime import UTC, date, datetime, timedelta

from fintwin.db_schema import drafts, idempotency, metadata, plans
from fintwin.finance import Snapshot
from fintwin.optimizer import GoalSpec, _apply_priority_hint, _HintedGoalView, optimize_goals
from fintwin.personalization import (
    DraftHistoryEntry,
    compute_priority_hint,
    compute_priority_preference,
    fetch_draft_history,
)
from fintwin.repository import confirm_plan
from fintwin.seed import seed_demo_session
from sqlalchemy import create_engine, update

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
    # Cold start is the neutral preference: {} makes the optimizer keep its
    # exact pre-personalization priority weights.
    assert compute_priority_hint([]) == {}


def test_pending_and_expired_drafts_are_neutral_not_negative_evidence():
    history = [
        DraftHistoryEntry(
            kind="plan",
            status="pending",
            result={"payment_type": "cash"},
            draft_id="pending-cash",
        ),
        DraftHistoryEntry(
            kind="plan",
            status="expired",
            result={"allocation": {"g1": 1}, "unmet_goals": []},
            draft_id="expired-optimization",
        ),
    ]
    assert compute_priority_hint(history) == {}


def test_preference_exposes_version_and_explanation_from_confirmed_signals_only():
    history = [
        DraftHistoryEntry(
            kind="plan",
            status="committed",
            result={"allocation": {"g1": 100}, "unmet_goals": []},
            draft_id="confirmed-draft",
            plan_id="confirmed-plan",
        ),
        DraftHistoryEntry(
            kind="plan",
            status="pending",
            result={"allocation": {"g1": 0}, "unmet_goals": [{"goal_id": "g1"}]},
            draft_id="pending-draft",
        ),
        DraftHistoryEntry(
            kind="plan",
            status="expired",
            result={"payment_type": "cash"},
            draft_id="expired-draft",
        ),
    ]

    preference = compute_priority_preference(history)

    assert preference.version == "confirmed_plan_choices_v1"
    assert preference.signal_source == "confirmed_plan_receipts"
    assert preference.confirmed_signal_count == 1
    assert preference.priority_hint == {"g1": 2.0}
    assert preference.explanation.startswith("Derived from 1 distinct confirmed plan receipt")
    assert "Pending, expired" in preference.explanation
    assert "funded this goal" in preference.explanations["g1"]


def test_replayed_confirmation_identity_is_counted_once():
    confirmed = DraftHistoryEntry(
        kind="plan",
        status="committed",
        result={"allocation": {"g1": 100}, "unmet_goals": []},
        draft_id="draft-1",
        plan_id="plan-1",
    )
    # A repeated stored draft/receipt identity is one confirmation even if a
    # caller accidentally supplies it twice. Identity, never result amount,
    # is the deduplication key.
    assert compute_priority_hint([confirmed, confirmed]) == {"g1": 2.0}


def test_distinct_confirmations_with_identical_results_are_counted_separately():
    result = {"allocation": {"g1": 100}, "unmet_goals": []}
    history = [
        DraftHistoryEntry(
            kind="plan",
            status="committed",
            result=result,
            draft_id="draft-1",
            plan_id="plan-1",
        ),
        DraftHistoryEntry(
            kind="plan",
            status="committed",
            result=result,
            draft_id="draft-2",
            plan_id="plan-2",
        ),
    ]
    # Identical payloads are separate explicit confirmations because their
    # stored IDs differ. Deduplication is identity-based, never content-based.
    assert compute_priority_hint(history) == {"g1": 3.0}


def test_explicit_restore_is_a_distinct_confirmed_event():
    original = DraftHistoryEntry(
        kind="plan",
        status="committed",
        result={"allocation": {"g1": 100}, "unmet_goals": []},
        draft_id="draft-1",
        plan_id="plan-1",
    )
    restored = DraftHistoryEntry(
        kind="restore",
        status="committed",
        result={"previous_plan_id": "plan-1", "result": {"payment_type": "defer"}},
        draft_id="restore-draft-1",
        plan_id="plan-2",
    )
    # Restore creates a new plan/draft identity and is an explicit new
    # confirmation. It adds one safety tilt to the original optimize choice:
    # (tilt +2) + (g1 goal_net +1) = 3.0. An idempotent replay would retain
    # the original draft/plan identity and would not add that extra event.
    assert compute_priority_hint([original, restored]) == {"g1": 3.0}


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


def test_negative_hint_remains_inside_the_v1_1_bound():
    """Three confirmed cash choices and one confirmed optimization that
    leaves g1 unmet produce raw hint -3 (-2 session tilt and -1 goal net).
    The learned hint remains in the documented [-3, +3] range. The optimizer
    separately ignores it in the hard-deadline phase, preserving the
    declared priority weights there."""
    history = [
        DraftHistoryEntry(
            kind="plan",
            status="committed",
            result={"payment_type": "cash"},
            draft_id=f"cash-draft-{index}",
        )
        for index in range(3)
    ]
    history.append(
        DraftHistoryEntry(
            kind="plan",
            status="committed",
            result={
                "allocation": {"g1": 0},
                "unmet_goals": [{"goal_id": "g1"}],
            },
            draft_id="optimization-draft",
        )
    )
    assert compute_priority_hint(history) == {"g1": -3.0}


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
    then hand-inserted draft/plan/receipt rows -- this is the only place in this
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
            plans.insert().values(
                id="plan-1",
                session_id=session_id,
                draft_id="draft-1",
                previous_plan_id=None,
                result_json={"payment_type": "cash"},
                version=seed_result.version,
                created_at=now,
            )
        )
        connection.execute(
            idempotency.insert().values(
                session_id=session_id,
                request_key="key-1",
                draft_id="draft-1",
                receipt_json={
                    "draft_id": "draft-1",
                    "plan_id": "plan-1",
                    "status": "committed",
                    "version": seed_result.version,
                    "committed_at": now.isoformat(),
                },
                created_at=now,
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
        connection.execute(
            drafts.insert().values(
                id="draft-3",
                session_id=session_id,
                base_snapshot_id=seed_result.snapshot_id,
                base_version=seed_result.version,
                kind="plan",
                result_json={"allocation": {"demo-goal": 1_000_000}, "unmet_goals": []},
                status="committed",
                created_at=now + timedelta(seconds=2),
                expires_at=now + timedelta(minutes=30),
            )
        )
        connection.execute(
            plans.insert().values(
                id="plan-3",
                session_id=session_id,
                draft_id="draft-3",
                previous_plan_id=None,
                result_json={"allocation": {"demo-goal": 1_000_000}, "unmet_goals": []},
                version=seed_result.version,
                created_at=now + timedelta(seconds=2),
            )
        )
        connection.execute(
            idempotency.insert().values(
                session_id=session_id,
                request_key="key-3",
                draft_id="draft-3",
                receipt_json={
                    "draft_id": "draft-3",
                    "plan_id": "plan-3",
                    "status": "committed",
                    "version": seed_result.version,
                    "committed_at": (now + timedelta(seconds=2)).isoformat(),
                },
                created_at=now + timedelta(seconds=2),
            )
        )
    return engine, session_id


def test_fetch_draft_history_reads_rows_in_creation_order(tmp_path):
    engine, session_id = _seeded_engine_with_drafts(tmp_path)

    history = fetch_draft_history(engine, session_id=session_id)
    assert [h.kind for h in history] == ["plan", "plan"]
    assert [h.status for h in history] == ["committed", "committed"]
    assert [h.draft_id for h in history] == ["draft-1", "draft-3"]
    assert [h.plan_id for h in history] == ["plan-1", "plan-3"]
    assert history[0].result == {"payment_type": "cash"}
    assert history[1].result == {"allocation": {"demo-goal": 1_000_000}, "unmet_goals": []}

    # Also accepts an already-open Connection directly (same
    # isinstance(Connection) dispatch semantic/registry.py's query_metric
    # uses), not just an Engine.
    with engine.connect() as connection:
        via_connection = fetch_draft_history(connection, session_id=session_id)
    assert via_connection == history


def test_fetch_draft_history_feeds_compute_priority_hint_end_to_end(tmp_path):
    """draft-1 (cash) contributes -1 and draft-3 (confirmed optimize,
    funding demo-goal) contributes +1 tilt and +1 goal_net. The expired
    optimize draft has no plan row and is excluded by the persisted
    lifecycle query, so hint[demo-goal] = 0 + 1 = 1.
    """
    engine, session_id = _seeded_engine_with_drafts(tmp_path)
    history = fetch_draft_history(engine, session_id=session_id)
    assert compute_priority_hint(history) == {"demo-goal": 1.0}


def test_fetch_draft_history_is_session_scoped(tmp_path):
    engine, session_id = _seeded_engine_with_drafts(tmp_path)
    other_session_id = "personalization-other-session"
    with engine.begin() as connection:
        seed_result = seed_demo_session(
            connection,
            session_id=other_session_id,
            snapshot_id="personalization-other-snapshot",
        )
        now = datetime.now(UTC)
        connection.execute(
            drafts.insert().values(
                id="other-draft",
                session_id=other_session_id,
                base_snapshot_id=seed_result.snapshot_id,
                base_version=seed_result.version,
                kind="plan",
                result_json={"payment_type": "defer"},
                status="committed",
                created_at=now,
                expires_at=now + timedelta(minutes=30),
            )
        )
        connection.execute(
            plans.insert().values(
                id="other-plan",
                session_id=other_session_id,
                draft_id="other-draft",
                previous_plan_id=None,
                result_json={"payment_type": "defer"},
                version=seed_result.version,
                created_at=now,
            )
        )
        connection.execute(
            idempotency.insert().values(
                session_id=other_session_id,
                request_key="other-key",
                draft_id="other-draft",
                receipt_json={
                    "draft_id": "other-draft",
                    "plan_id": "other-plan",
                    "status": "committed",
                    "version": seed_result.version,
                    "committed_at": now.isoformat(),
                },
                created_at=now,
            )
        )

    own = fetch_draft_history(engine, session_id=session_id)
    other = fetch_draft_history(engine, session_id=other_session_id)
    assert [entry.draft_id for entry in own] == ["draft-1", "draft-3"]
    assert [entry.draft_id for entry in other] == ["other-draft"]


def test_fetch_draft_history_ignores_committed_plan_without_receipt(tmp_path):
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'orphan-plan.db'}")
    metadata.create_all(engine)
    session_id = "orphan-plan-session"
    with engine.begin() as connection:
        seed_result = seed_demo_session(
            connection, session_id=session_id, snapshot_id="orphan-plan-snapshot"
        )
        now = datetime.now(UTC)
        connection.execute(
            drafts.insert().values(
                id="orphan-draft",
                session_id=session_id,
                base_snapshot_id=seed_result.snapshot_id,
                base_version=seed_result.version,
                kind="plan",
                result_json={"allocation": {"goal-1": 100}, "unmet_goals": []},
                status="committed",
                created_at=now,
                expires_at=now + timedelta(minutes=30),
            )
        )
        connection.execute(
            plans.insert().values(
                id="orphan-plan",
                session_id=session_id,
                draft_id="orphan-draft",
                previous_plan_id=None,
                result_json={"allocation": {"goal-1": 100}, "unmet_goals": []},
                version=seed_result.version,
                created_at=now,
            )
        )

    assert fetch_draft_history(engine, session_id=session_id) == []
    with engine.begin() as connection:
        connection.execute(
            idempotency.insert().values(
                session_id=session_id,
                request_key="wrong-receipt-key",
                draft_id="orphan-draft",
                receipt_json={
                    "draft_id": "another-draft",
                    "plan_id": "orphan-plan",
                    "status": "committed",
                },
            )
        )
    assert fetch_draft_history(engine, session_id=session_id) == []
    with engine.begin() as connection:
        connection.execute(
            update(idempotency)
            .where(
                idempotency.c.session_id == session_id,
                idempotency.c.request_key == "wrong-receipt-key",
            )
            .values(
                receipt_json={
                    "draft_id": "orphan-draft",
                    "plan_id": "orphan-plan",
                    "status": "committed",
                    "version": seed_result.version + 1,
                }
            )
        )
    assert fetch_draft_history(engine, session_id=session_id) == []
    with engine.begin() as connection:
        connection.execute(
            update(idempotency)
            .where(
                idempotency.c.session_id == session_id,
                idempotency.c.request_key == "wrong-receipt-key",
            )
            .values(
                receipt_json={
                    "draft_id": "orphan-draft",
                    "plan_id": "orphan-plan",
                    "status": "committed",
                    "version": seed_result.version,
                }
            )
        )
    [entry] = fetch_draft_history(engine, session_id=session_id)
    assert entry.draft_id == "orphan-draft"
    assert entry.plan_id == "orphan-plan"


def test_idempotent_confirm_replay_returns_one_personalization_event(tmp_path):
    """The real confirmation lifecycle writes one plan and one stored
    receipt. Replaying the same (draft_id, idempotency key) returns the same
    receipt and the reader sees one signal, not two. A single confirmed
    optimize event gives tilt +1 and goal_net +1, hence hint g1=2; counting
    replay twice would clamp the resulting value to 3 instead.
    """
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'replay.db'}")
    metadata.create_all(engine)
    session_id = "personalization-replay-session"
    with engine.begin() as connection:
        seed_result = seed_demo_session(
            connection, session_id=session_id, snapshot_id="personalization-replay-snapshot"
        )
        now = datetime.now(UTC)
        connection.execute(
            drafts.insert().values(
                id="replay-draft",
                session_id=session_id,
                base_snapshot_id=seed_result.snapshot_id,
                base_version=seed_result.version,
                kind="plan",
                result_json={"allocation": {"g1": 100}, "unmet_goals": []},
                status="pending",
                created_at=now,
                expires_at=now + timedelta(minutes=30),
            )
        )

    with engine.begin() as connection:
        first = confirm_plan(
            connection,
            session_id=session_id,
            draft_id="replay-draft",
            idempotency_key="replay-key",
            request_id="request-first",
        )
    with engine.begin() as connection:
        replay = confirm_plan(
            connection,
            session_id=session_id,
            draft_id="replay-draft",
            idempotency_key="replay-key",
            request_id="request-replay",
        )

    assert replay == first
    history = fetch_draft_history(engine, session_id=session_id)
    assert len(history) == 1
    assert history[0].draft_id == "replay-draft"
    assert history[0].plan_id == first.plan_id
    assert compute_priority_hint(history) == {"g1": 2.0}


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


def test_hint_cannot_bypass_hard_deadline_or_reserve_and_returns_vnd_integers():
    """A very strong preference for the soft goal must not override the
    optimizer's hard-before-soft phase. The 95M headroom is enough to fully
    fund the 90M hard goal, leaving 5M for the soft goal; the reserve floor,
    deadline behavior, and integer VND checks still hold with a hint."""
    snapshot = _snapshot(balance_vnd=100_000_000, reserve_vnd=5_000_000)
    goals = [
        GoalSpec(
            goal_id="hard",
            name="hard deadline",
            target_vnd=90_000_000,
            funded_vnd=0,
            deadline=date(2027, 1, 1),
            priority=5,
            hard_deadline=True,
        ),
        GoalSpec(
            goal_id="soft",
            name="soft goal",
            target_vnd=50_000_000,
            funded_vnd=0,
            deadline=date(2027, 1, 1),
            priority=1,
        ),
    ]
    # This confirmed history produces -3 for the hard goal. The optimizer
    # ignores that hint in its hard phase, while the +3 soft-goal hint is
    # still allowed to reorder the residual soft allocation.
    history = [
        DraftHistoryEntry(
            kind="plan",
            status="committed",
            result={"payment_type": "cash"},
            draft_id=f"cash-{index}",
        )
        for index in range(3)
    ]
    history.append(
        DraftHistoryEntry(
            kind="plan",
            status="committed",
            result={"allocation": {"hard": 0}, "unmet_goals": [{"goal_id": "hard"}]},
            draft_id="optimization",
        )
    )
    priority_hint = compute_priority_hint(history)
    assert priority_hint == {"hard": -3.0}

    result = optimize_goals(
        snapshot,
        goals,
        date(2027, 1, 1),
        priority_hint={**priority_hint, "soft": 3.0},
    )

    assert result["feasible"] is True
    assert result["allocation"] == {"hard": 90_000_000, "soft": 5_000_000}
    assert all(type(amount) is int for amount in result["allocation"].values())
    assert sum(result["allocation"].values()) <= snapshot.balance_vnd - snapshot.reserve_vnd


def test_hint_does_not_reorder_declared_priority_within_hard_deadline_tier():
    snapshot = _snapshot(balance_vnd=100_000_000, reserve_vnd=0)
    goals = [
        GoalSpec(
            goal_id="hard-high",
            name="higher declared priority",
            target_vnd=50_000_000,
            funded_vnd=0,
            deadline=date(2027, 1, 1),
            priority=1,
            hard_deadline=True,
        ),
        GoalSpec(
            goal_id="hard-low",
            name="lower declared priority",
            target_vnd=90_000_000,
            funded_vnd=0,
            deadline=date(2027, 1, 1),
            priority=5,
            hard_deadline=True,
        ),
    ]

    result = optimize_goals(
        snapshot,
        goals,
        date(2027, 1, 1),
        priority_hint={"hard-high": -3.0, "hard-low": 3.0},
    )

    # With no learned weights in this tier, base per-VND priority funds the
    # higher-priority goal fully, then allocates the remaining 50M to low.
    assert result["allocation"] == {"hard-high": 50_000_000, "hard-low": 50_000_000}
    assert sum(result["allocation"].values()) <= snapshot.balance_vnd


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
