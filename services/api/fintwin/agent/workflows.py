"""Persistent, bearer-scoped state for deterministic planning conversations.

The table stores only validated task fields and backend-created scenario IDs.
Each accepted follow-up uses a revision compare-and-swap so two tabs cannot
silently replace each other's preview.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal
from uuid import uuid4

from sqlalchemy import select, update
from sqlalchemy.engine import Connection

from ..db_schema import agent_workflows
from ..repository import lock_session_state

WorkflowStatus = Literal[
    "collecting", "comparison_ready", "awaiting_confirmation", "completed"
]


class WorkflowError(ValueError):
    """Base error for a workflow that is missing, stale, or not actionable."""


class ActiveWorkflowExists(WorkflowError):
    """The authenticated session already has an unfinished planning task."""


class StaleWorkflowRevision(WorkflowError):
    """The requested workflow or revision is not the current session state."""


@dataclass(frozen=True)
class WorkflowRecord:
    session_id: str
    workflow_id: str
    snapshot_id: str
    base_version: int
    revision: int
    status: WorkflowStatus
    state: dict[str, Any]


def _record(row: Any) -> WorkflowRecord:
    return WorkflowRecord(
        session_id=row.session_id,
        workflow_id=row.workflow_id,
        snapshot_id=row.snapshot_id,
        base_version=row.base_version,
        revision=row.revision,
        status=row.status,
        state=dict(row.state_json),
    )


def get_agent_workflow(
    connection: Connection, *, session_id: str
) -> WorkflowRecord | None:
    """Read only the workflow owned by the authenticated session."""
    row = connection.execute(
        select(agent_workflows).where(agent_workflows.c.session_id == session_id)
    ).first()
    return None if row is None else _record(row)


def open_agent_workflow(
    connection: Connection,
    *,
    session_id: str,
    snapshot_id: str,
    base_version: int,
    state: dict[str, Any],
) -> WorkflowRecord:
    """Create a workflow or replace a completed/stale workflow for this session."""
    owner = lock_session_state(connection, session_id=session_id)
    if (
        owner is None
        or owner.current_snapshot_id != snapshot_id
        or owner.version != base_version
    ):
        raise StaleWorkflowRevision("session changed; reload the current task")

    current = get_agent_workflow(connection, session_id=session_id)
    workflow_id = str(uuid4())
    if current is None:
        connection.execute(
            agent_workflows.insert().values(
                session_id=session_id,
                workflow_id=workflow_id,
                snapshot_id=snapshot_id,
                base_version=base_version,
                revision=0,
                status="collecting",
                state_json=state,
            )
        )
    elif (
        current.status == "completed"
        or current.snapshot_id != snapshot_id
        or current.base_version != base_version
    ):
        result = connection.execute(
            update(agent_workflows)
            .where(
                agent_workflows.c.session_id == session_id,
                agent_workflows.c.workflow_id == current.workflow_id,
                agent_workflows.c.revision == current.revision,
                agent_workflows.c.snapshot_id == current.snapshot_id,
                agent_workflows.c.base_version == current.base_version,
                agent_workflows.c.status == current.status,
            )
            .values(
                workflow_id=workflow_id,
                snapshot_id=snapshot_id,
                base_version=base_version,
                revision=0,
                status="collecting",
                state_json=state,
            )
        )
        if result.rowcount != 1:
            raise StaleWorkflowRevision("workflow changed; retry with the current task")
    else:
        raise ActiveWorkflowExists("this session already has an unfinished planning task")

    return WorkflowRecord(
        session_id=session_id,
        workflow_id=workflow_id,
        snapshot_id=snapshot_id,
        base_version=base_version,
        revision=0,
        status="collecting",
        state=state,
    )


def advance_agent_workflow(
    connection: Connection,
    *,
    current: WorkflowRecord,
    expected_revision: int,
    snapshot_id: str,
    base_version: int,
    state: dict[str, Any],
    status: WorkflowStatus,
) -> WorkflowRecord:
    """Persist one accepted turn with an optimistic revision check.

    The owner scope always comes from the authenticated route argument. The
    workflow ID supplied by a browser is only a correlation check and is
    never used without that session scope.
    """
    owner = lock_session_state(connection, session_id=current.session_id)
    if (
        owner is None
        or owner.current_snapshot_id != snapshot_id
        or owner.version != base_version
        or current.snapshot_id != snapshot_id
        or current.base_version != base_version
    ):
        raise StaleWorkflowRevision("session changed; reload the current task")
    if expected_revision != current.revision:
        raise StaleWorkflowRevision("workflow revision is stale; reload the current task")
    result = connection.execute(
        update(agent_workflows)
        .where(
            agent_workflows.c.session_id == current.session_id,
            agent_workflows.c.workflow_id == current.workflow_id,
            agent_workflows.c.snapshot_id == snapshot_id,
            agent_workflows.c.base_version == base_version,
            agent_workflows.c.revision == expected_revision,
            agent_workflows.c.status == current.status,
        )
        .values(revision=expected_revision + 1, status=status, state_json=state)
    )
    if result.rowcount != 1:
        raise StaleWorkflowRevision("workflow revision is stale; reload the current task")
    return WorkflowRecord(
        session_id=current.session_id,
        workflow_id=current.workflow_id,
        snapshot_id=snapshot_id,
        base_version=base_version,
        revision=expected_revision + 1,
        status=status,
        state=state,
    )


def update_agent_workflow_state(
    connection: Connection,
    *,
    current: WorkflowRecord,
    state: dict[str, Any],
    status: WorkflowStatus,
) -> WorkflowRecord:
    """Update structured state without consuming another user-turn revision."""
    owner = lock_session_state(connection, session_id=current.session_id)
    if (
        owner is None
        or owner.current_snapshot_id != current.snapshot_id
        or owner.version != current.base_version
    ):
        raise StaleWorkflowRevision("session changed; reload the current task")
    result = connection.execute(
        update(agent_workflows)
        .where(
            agent_workflows.c.session_id == current.session_id,
            agent_workflows.c.workflow_id == current.workflow_id,
            agent_workflows.c.revision == current.revision,
            agent_workflows.c.status == current.status,
        )
        .values(status=status, state_json=state)
    )
    if result.rowcount != 1:
        raise StaleWorkflowRevision("workflow changed; reload the current task")
    return WorkflowRecord(
        session_id=current.session_id,
        workflow_id=current.workflow_id,
        snapshot_id=current.snapshot_id,
        base_version=current.base_version,
        revision=current.revision,
        status=status,
        state=state,
    )


def complete_agent_workflow_for_draft(
    connection: Connection, *, session_id: str, draft_id: str
) -> bool:
    """Complete the current workflow when its exact draft is confirmed."""
    current = get_agent_workflow(connection, session_id=session_id)
    if (
        current is None
        or current.status != "awaiting_confirmation"
        or current.state.get("draft_id") != draft_id
    ):
        return False
    result = connection.execute(
        update(agent_workflows)
        .where(
            agent_workflows.c.session_id == session_id,
            agent_workflows.c.workflow_id == current.workflow_id,
            agent_workflows.c.revision == current.revision,
            agent_workflows.c.status == "awaiting_confirmation",
        )
        .values(status="completed")
    )
    return result.rowcount == 1
