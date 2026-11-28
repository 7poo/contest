"""Local-first API spine. The demo session is isolated and writes require explicit confirmation."""

import hashlib
import json
import os
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Annotated
from uuid import uuid4

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from .finance import CashItem, Snapshot, demo_snapshot, safe_to_spend, simulate_purchase


class ProfilePatch(BaseModel):
    balance_vnd: int | None = Field(default=None, ge=0)
    reserve_vnd: int | None = Field(default=None, ge=0)


class SafeSpendRequest(BaseModel):
    horizon_date: date


class PurchaseRequest(BaseModel):
    amount_vnd: int = Field(gt=0)
    payment_type: str
    purchase_date: date
    horizon_date: date
    term_months: int | None = None
    total_fees_vnd: int | None = None
    first_due_date: date | None = None


class DraftRequest(PurchaseRequest):
    note: str = Field(default="", max_length=500)


def _snapshot_to_json(snapshot: Snapshot) -> str:
    return json.dumps(
        {
            "id": snapshot.id,
            "as_of": snapshot.as_of.isoformat(),
            "balance_vnd": snapshot.balance_vnd,
            "reserve_vnd": snapshot.reserve_vnd,
            "items": [
                {"due_date": x.due_date.isoformat(), "amount_vnd": x.amount_vnd, "label": x.label}
                for x in snapshot.items
            ],
        }
    )


def _snapshot_from_json(raw: str) -> Snapshot:
    data = json.loads(raw)
    return Snapshot(
        data["id"],
        date.fromisoformat(data["as_of"]),
        data["balance_vnd"],
        data["reserve_vnd"],
        tuple(
            CashItem(date.fromisoformat(x["due_date"]), x["amount_vnd"], x["label"])
            for x in data["items"]
        ),
    )


def _simulate(snapshot: Snapshot, request: PurchaseRequest) -> dict:
    try:
        return simulate_purchase(snapshot, **request.model_dump(exclude={"note"}))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def create_app(db_path: str | Path | None = None) -> FastAPI:
    path = str(db_path or os.environ.get("FINTWIN_DB_PATH", "./fintwin.db"))
    app = FastAPI(title="FinTwin Live API", version="0.1.0")

    @contextmanager
    def db():
        connection = sqlite3.connect(path, timeout=5, isolation_level=None)
        connection.row_factory = sqlite3.Row
        try:
            yield connection
        finally:
            connection.close()

    with db() as connection:
        connection.executescript(
            """
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS sessions (
              id TEXT PRIMARY KEY, token_hash TEXT NOT NULL UNIQUE,
              snapshot_json TEXT NOT NULL, version INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS drafts (
              id TEXT PRIMARY KEY, session_id TEXT NOT NULL, base_version INTEGER NOT NULL,
              result_json TEXT NOT NULL, note TEXT NOT NULL, status TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS plans (
              id TEXT PRIMARY KEY, session_id TEXT NOT NULL, draft_id TEXT NOT NULL UNIQUE,
              result_json TEXT NOT NULL, version INTEGER NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS idempotency (
              session_id TEXT NOT NULL, request_key TEXT NOT NULL, plan_id TEXT NOT NULL,
              PRIMARY KEY(session_id, request_key)
            );
            """
        )

    def current_session(authorization: str | None = Header(default=None)) -> sqlite3.Row:
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(status_code=401, detail="bearer token required")
        token = authorization.removeprefix("Bearer ")
        digest = hashlib.sha256(token.encode()).hexdigest()
        with db() as connection:
            row = connection.execute(
                "SELECT * FROM sessions WHERE token_hash=?", (digest,)
            ).fetchone()
        if row is None:
            raise HTTPException(status_code=401, detail="invalid session")
        return row

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.post("/demo/session")
    def create_demo_session():
        session_id = str(uuid4())
        token = secrets.token_urlsafe(32)
        snapshot = demo_snapshot(str(uuid4()))
        with db() as connection:
            connection.execute(
                "INSERT INTO sessions VALUES (?, ?, ?, 1)",
                (
                    session_id,
                    hashlib.sha256(token.encode()).hexdigest(),
                    _snapshot_to_json(snapshot),
                ),
            )
        return {"session_id": session_id, "token": token, "snapshot_id": snapshot.id, "version": 1}

    @app.get("/profile")
    def get_profile(session: Annotated[sqlite3.Row, Depends(current_session)]):
        return {"snapshot": json.loads(session["snapshot_json"]), "version": session["version"]}

    @app.patch("/profile")
    def patch_profile(
        patch: ProfilePatch, session: Annotated[sqlite3.Row, Depends(current_session)]
    ):
        snapshot = _snapshot_from_json(session["snapshot_json"])
        updated = Snapshot(
            str(uuid4()),
            snapshot.as_of,
            patch.balance_vnd if patch.balance_vnd is not None else snapshot.balance_vnd,
            patch.reserve_vnd if patch.reserve_vnd is not None else snapshot.reserve_vnd,
            snapshot.items,
        )
        with db() as connection:
            connection.execute(
                "UPDATE sessions SET snapshot_json=?, version=version+1 WHERE id=?",
                (_snapshot_to_json(updated), session["id"]),
            )
            version = connection.execute(
                "SELECT version FROM sessions WHERE id=?", (session["id"],)
            ).fetchone()[0]
        return {"snapshot_id": updated.id, "version": version}

    @app.post("/tools/safe-to-spend")
    def safe_spend(
        request: SafeSpendRequest, session: Annotated[sqlite3.Row, Depends(current_session)]
    ):
        try:
            return safe_to_spend(
                _snapshot_from_json(session["snapshot_json"]), request.horizon_date
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/tools/simulate-purchase")
    def simulate(
        request: PurchaseRequest, session: Annotated[sqlite3.Row, Depends(current_session)]
    ):
        return _simulate(_snapshot_from_json(session["snapshot_json"]), request)

    @app.post("/plans/drafts")
    def create_draft(
        request: DraftRequest, session: Annotated[sqlite3.Row, Depends(current_session)]
    ):
        result = _simulate(_snapshot_from_json(session["snapshot_json"]), request)
        draft_id = str(uuid4())
        with db() as connection:
            connection.execute(
                "INSERT INTO drafts VALUES (?, ?, ?, ?, ?, 'pending')",
                (draft_id, session["id"], session["version"], json.dumps(result), request.note),
            )
        return {
            "draft_id": draft_id,
            "base_version": session["version"],
            "status": "pending",
            "result": result,
        }

    @app.post("/plans/{draft_id}/confirm")
    def confirm_plan(
        draft_id: str,
        session: Annotated[sqlite3.Row, Depends(current_session)],
        idempotency_key: str | None = Header(default=None),
    ):
        if not idempotency_key or len(idempotency_key) > 128:
            raise HTTPException(status_code=400, detail="Idempotency-Key required (max 128 chars)")
        with db() as connection:
            connection.execute("BEGIN IMMEDIATE")
            prior = connection.execute(
                "SELECT plan_id FROM idempotency WHERE session_id=? AND request_key=?",
                (session["id"], idempotency_key),
            ).fetchone()
            if prior:
                plan = connection.execute(
                    "SELECT draft_id FROM plans WHERE id=?", (prior["plan_id"],)
                ).fetchone()
                if plan["draft_id"] != draft_id:
                    connection.execute("ROLLBACK")
                    raise HTTPException(
                        status_code=409, detail="idempotency key reused for another draft"
                    )
                connection.execute("COMMIT")
                return {"plan_id": prior["plan_id"], "draft_id": draft_id, "status": "committed"}
            draft = connection.execute(
                "SELECT * FROM drafts WHERE id=? AND session_id=?", (draft_id, session["id"])
            ).fetchone()
            if draft is None:
                connection.execute("ROLLBACK")
                raise HTTPException(status_code=404, detail="draft not found")
            if draft["status"] != "pending":
                connection.execute("ROLLBACK")
                raise HTTPException(status_code=409, detail="draft already committed")
            current = connection.execute(
                "SELECT version FROM sessions WHERE id=?", (session["id"],)
            ).fetchone()
            if current["version"] != draft["base_version"]:
                connection.execute("ROLLBACK")
                raise HTTPException(status_code=409, detail="snapshot changed; recreate draft")
            plan_id = str(uuid4())
            connection.execute(
                "INSERT INTO plans(id,session_id,draft_id,result_json,version) VALUES (?,?,?,?,?)",
                (plan_id, session["id"], draft_id, draft["result_json"], current["version"]),
            )
            connection.execute("UPDATE drafts SET status='committed' WHERE id=?", (draft_id,))
            connection.execute(
                "INSERT INTO idempotency VALUES (?,?,?)", (session["id"], idempotency_key, plan_id)
            )
            connection.execute("COMMIT")
        return {"plan_id": plan_id, "draft_id": draft_id, "status": "committed"}

    @app.get("/plans")
    def list_plans(session: Annotated[sqlite3.Row, Depends(current_session)]):
        with db() as connection:
            rows = connection.execute(
                "SELECT id,draft_id,result_json,version,created_at FROM plans WHERE session_id=? ORDER BY created_at,id",
                (session["id"],),
            ).fetchall()
        return {
            "plans": [
                {
                    "id": r["id"],
                    "draft_id": r["draft_id"],
                    "result": json.loads(r["result_json"]),
                    "version": r["version"],
                    "created_at": r["created_at"],
                }
                for r in rows
            ]
        }

    return app


app = create_app()
