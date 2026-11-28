from fintwin.events import UiEvent, accept_event


def test_stale_and_untrusted_events_cannot_update_workspace():
    event = UiEvent(1, "session-a", 2, "tool-1", "snapshot-a", "ui.cashflow", {"v": 1})
    assert accept_event(event, session_id="session-a", active_turn=2, snapshot_id="snapshot-a")
    assert not accept_event(event, session_id="session-a", active_turn=3, snapshot_id="snapshot-a")
    assert not accept_event(event, session_id="session-b", active_turn=2, snapshot_id="snapshot-a")
    assert not accept_event(event, session_id="session-a", active_turn=2, snapshot_id="snapshot-b")
    assert not accept_event(
        UiEvent(1, "session-a", 2, "tool-1", "snapshot-a", "html", {}),
        session_id="session-a",
        active_turn=2,
        snapshot_id="snapshot-a",
    )
