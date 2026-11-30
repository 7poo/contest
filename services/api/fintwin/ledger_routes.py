"""Bearer-scoped routes for structured ledger input and bill source selection."""

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import and_, select
from sqlalchemy.engine import Engine, Row

from .db_schema import (
    canonical_transaction_type_expression,
    demo_datasets,
    ledger_bill_splits,
    ledger_extended_transaction_semantics,
    ledger_receivables,
    ledger_reconciliation_drafts,
    ledger_reconciliation_entries,
    ledger_transaction_accounts,
    ledger_transaction_semantics,
    ledger_transactions,
    sessions,
)
from .reconciliation import (
    ReconciliationEntryConflict,
    ReconciliationIdempotencyConflict,
    ReconciliationNotFound,
    ReconciliationNotPending,
    ReconciliationStale,
    confirm_ledger_reconciliation,
)
from .repository import write_audit_event
from .seed import EXPANDED_SEED_VERSION
from .semantic.registry import SemanticLayerError, query_metric

MAX_VND = 100_000_000_000
MAX_RECONCILIATION_ENTRIES = 100
RECONCILIATION_DRAFT_TTL = timedelta(minutes=30)

LedgerCategory = Literal[
    "salary",
    "freelance",
    "allowance",
    "housing",
    "food",
    "utilities",
    "transport",
    "family_support",
    "education",
    "lifestyle",
    "medical",
    "shopping",
]


class ReconciliationEntryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entry_id: UUID
    direction: Literal["income", "expense"]
    amount_vnd: int = Field(gt=0, le=MAX_VND, strict=True)
    category: LedgerCategory

    @model_validator(mode="after")
    def category_matches_direction(self):
        valid_categories = (
            {"salary", "freelance", "allowance"}
            if self.direction == "income"
            else {
                "housing",
                "food",
                "utilities",
                "transport",
                "family_support",
                "education",
                "lifestyle",
                "medical",
                "shopping",
            }
        )
        if self.category not in valid_categories:
            raise ValueError("category does not match the transaction direction")
        return self


class ReconciliationDraftRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_snapshot_id: UUID
    base_version: int = Field(ge=1, strict=True)
    transaction_date: date
    entries: list[ReconciliationEntryInput] = Field(
        min_length=1, max_length=MAX_RECONCILIATION_ENTRIES
    )

    @model_validator(mode="after")
    def validate_entries(self):
        entry_ids = [entry.entry_id for entry in self.entries]
        if len(set(entry_ids)) != len(entry_ids):
            raise ValueError("entry IDs must be unique within a reconciliation draft")
        return self


def _daily_preview(
    connection,
    *,
    session_id: str,
    transaction_date: date,
    entries: list[dict],
) -> dict:
    """Use L3's canonical income/expense definitions for the current day."""
    day_period = f"{transaction_date.isoformat()}:{transaction_date.isoformat()}"
    try:
        income = query_metric(
            connection,
            session_id,
            "total_income",
            {},
            day_period,
            source="ledger",
        ).value
        expense = query_metric(
            connection,
            session_id,
            "actual_expense",
            {},
            day_period,
            source="ledger",
        ).value
    except SemanticLayerError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if type(income) is not int or type(expense) is not int:
        raise HTTPException(status_code=503, detail="daily actual metrics are unavailable")

    added_income = sum(
        entry["amount_vnd"] for entry in entries if entry["direction"] == "income"
    )
    added_expense = sum(
        entry["amount_vnd"] for entry in entries if entry["direction"] == "expense"
    )
    return {
        "transaction_date": transaction_date.isoformat(),
        "planned": None,
        "actual": {
            "income_vnd": income,
            "expense_vnd": expense,
            # This net is recognized income minus personal consumption
            # expense, matching the two metrics above; it is not gross
            # external cash movement.
            "net_vnd": income - expense,
        },
        "projected_actual": {
            "income_vnd": income + added_income,
            "expense_vnd": expense + added_expense,
            "net_vnd": income + added_income - expense - added_expense,
        },
        "variance": None,
    }


def create_ledger_router(
    engine: Engine,
    current_session: Callable[..., Row],
    record_audit: Callable[..., None],
) -> APIRouter:
    router = APIRouter()

    @router.get("/bills/eligible-expenses")
    def list_eligible_bill_expenses(
        session: Annotated[Row, Depends(current_session)],
    ):
        """Return a small, deterministic list of this session's split sources."""
        with engine.connect() as connection:
            owner = connection.execute(
                select(sessions.c.version, sessions.c.current_snapshot_id).where(
                    sessions.c.id == session.id
                )
            ).first()
            dataset = connection.execute(
                select(demo_datasets.c.id, demo_datasets.c.seed_version).where(
                    demo_datasets.c.session_id == session.id
                )
            ).first()
            if dataset is None:
                raise HTTPException(status_code=404, detail="ledger history is not available")
            if dataset.seed_version != EXPANDED_SEED_VERSION:
                raise HTTPException(
                    status_code=422,
                    detail="structured bill splitting requires an expanded ledger session",
                )
            rows = connection.execute(
                select(
                    ledger_transactions.c.id,
                    ledger_transactions.c.transaction_date,
                    ledger_transactions.c.category,
                    ledger_transactions.c.amount_vnd,
                )
                .select_from(
                    ledger_transactions.join(
                        ledger_transaction_accounts,
                        and_(
                            ledger_transaction_accounts.c.session_id
                            == ledger_transactions.c.session_id,
                            ledger_transaction_accounts.c.dataset_id
                            == ledger_transactions.c.dataset_id,
                            ledger_transaction_accounts.c.row_key == ledger_transactions.c.row_key,
                        ),
                    )
                    .outerjoin(
                        ledger_transaction_semantics,
                        ledger_transaction_semantics.c.transaction_id == ledger_transactions.c.id,
                    )
                    .outerjoin(
                        ledger_extended_transaction_semantics,
                        ledger_extended_transaction_semantics.c.transaction_id
                        == ledger_transactions.c.id,
                    )
                    .outerjoin(
                        ledger_receivables,
                        and_(
                            ledger_receivables.c.session_id == ledger_transactions.c.session_id,
                            ledger_receivables.c.dataset_id == ledger_transactions.c.dataset_id,
                            ledger_receivables.c.paid_on_behalf_row_key
                            == ledger_transactions.c.row_key,
                        ),
                    )
                    .outerjoin(
                        ledger_bill_splits,
                        and_(
                            ledger_bill_splits.c.session_id == ledger_transactions.c.session_id,
                            ledger_bill_splits.c.dataset_id == ledger_transactions.c.dataset_id,
                            ledger_bill_splits.c.source_row_key == ledger_transactions.c.row_key,
                        ),
                    )
                )
                .where(
                    ledger_transactions.c.session_id == session.id,
                    ledger_transactions.c.dataset_id == dataset.id,
                    ledger_transactions.c.direction == "expense",
                    canonical_transaction_type_expression() == "expense",
                    ledger_receivables.c.id.is_(None),
                    ledger_bill_splits.c.bill_draft_id.is_(None),
                )
                .order_by(ledger_transactions.c.transaction_date.desc(), ledger_transactions.c.id)
                .limit(100)
            ).all()
        if owner is None or owner.current_snapshot_id is None:
            raise HTTPException(status_code=404, detail="current snapshot is not available")
        return {
            "snapshot_id": owner.current_snapshot_id,
            "version": owner.version,
            "expenses": [
                {
                    "transaction_id": row.id,
                    "transaction_date": row.transaction_date.isoformat(),
                    "category": row.category,
                    "amount_vnd": row.amount_vnd,
                }
                for row in rows
            ],
        }

    @router.post("/ledger/reconciliation/drafts")
    def create_reconciliation_draft(
        request: ReconciliationDraftRequest,
        session: Annotated[Row, Depends(current_session)],
    ):
        """Stage validated historical rows and preview canonical actual totals."""
        entries = [entry.model_dump(mode="json") for entry in request.entries]
        draft_id = str(uuid4())
        now = datetime.now(UTC)
        with engine.begin() as connection:
            owner = connection.execute(
                select(sessions.c.version, sessions.c.current_snapshot_id).where(
                    sessions.c.id == session.id
                )
            ).first()
            if (
                owner is None
                or owner.current_snapshot_id != str(request.base_snapshot_id)
                or owner.version != request.base_version
            ):
                raise HTTPException(
                    status_code=409,
                    detail="base snapshot/version is stale; refetch GET /profile and retry",
                )
            dataset = connection.execute(
                select(demo_datasets).where(demo_datasets.c.session_id == session.id)
            ).first()
            if dataset is None:
                raise HTTPException(status_code=404, detail="ledger history is not available")
            if not (
                dataset.history_start <= request.transaction_date <= dataset.history_end
                and request.transaction_date < dataset.as_of_date
            ):
                raise HTTPException(
                    status_code=422,
                    detail=(
                        "transaction_date must be within the synthetic ledger history window "
                        "and before the snapshot as_of date"
                    ),
                )

            entry_ids = [entry["entry_id"] for entry in entries]
            committed = connection.execute(
                select(ledger_reconciliation_entries.c.entry_id).where(
                    ledger_reconciliation_entries.c.session_id == session.id,
                    ledger_reconciliation_entries.c.dataset_id == dataset.id,
                    ledger_reconciliation_entries.c.entry_id.in_(entry_ids),
                )
            ).first()
            if committed is not None:
                raise HTTPException(
                    status_code=409,
                    detail="one or more entry IDs were already committed",
                )

            preview = _daily_preview(
                connection,
                session_id=session.id,
                transaction_date=request.transaction_date,
                entries=entries,
            )
            connection.execute(
                ledger_reconciliation_drafts.insert().values(
                    id=draft_id,
                    session_id=session.id,
                    dataset_id=dataset.id,
                    base_snapshot_id=owner.current_snapshot_id,
                    base_version=owner.version,
                    transaction_date=request.transaction_date,
                    result_json={"entries": entries, "preview": preview},
                    status="pending",
                    created_at=now,
                    expires_at=now + RECONCILIATION_DRAFT_TTL,
                )
            )
            write_audit_event(
                connection,
                session_id=session.id,
                event_type="ledger_recon.draft_created",
                request_id=str(uuid4()),
                object_id=draft_id,
                metadata={"draft_id": draft_id, "reason": "structured_entries"},
            )
        return {
            "draft_id": draft_id,
            "status": "pending",
            "base_snapshot_id": owner.current_snapshot_id,
            "base_version": owner.version,
            "preview": preview,
        }

    @router.post("/ledger/reconciliation/drafts/{draft_id}/confirm")
    def confirm_reconciliation_draft(
        draft_id: UUID,
        session: Annotated[Row, Depends(current_session)],
        idempotency_key: str | None = Header(default=None),
    ):
        if not idempotency_key or len(idempotency_key) > 128:
            raise HTTPException(status_code=400, detail="Idempotency-Key required (max 128 chars)")
        try:
            with engine.begin() as connection:
                receipt = confirm_ledger_reconciliation(
                    connection,
                    session_id=session.id,
                    draft_id=str(draft_id),
                    idempotency_key=idempotency_key,
                    request_id=str(uuid4()),
                )
        except ReconciliationNotFound as exc:
            record_audit(
                "ledger_reconciliation.rejected",
                session.id,
                object_id=str(draft_id),
                metadata={"reason": "draft_not_found"},
            )
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ReconciliationNotPending as exc:
            record_audit(
                "ledger_reconciliation.rejected",
                session.id,
                object_id=str(draft_id),
                metadata={"reason": "draft_not_pending"},
            )
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ReconciliationStale as exc:
            record_audit(
                "ledger_reconciliation.rejected",
                session.id,
                object_id=str(draft_id),
                metadata={"reason": "stale_snapshot"},
            )
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ReconciliationIdempotencyConflict as exc:
            record_audit(
                "ledger_reconciliation.rejected",
                session.id,
                object_id=str(draft_id),
                metadata={"reason": "idempotency_key_conflict"},
            )
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ReconciliationEntryConflict as exc:
            record_audit(
                "ledger_reconciliation.rejected",
                session.id,
                object_id=str(draft_id),
                metadata={"reason": "duplicate_entry_id"},
            )
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {
            "draft_id": receipt.draft_id,
            "status": receipt.status,
            "version": receipt.version,
            "transaction_ids": receipt.transaction_ids,
            "transaction_count": receipt.transaction_count,
            "committed_at": receipt.committed_at,
        }

    return router
