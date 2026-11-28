# API contract v0.1

All money fields are integer VND. Dates are `YYYY-MM-DD` in Asia/Ho_Chi_Minh. Errors are HTTP 4xx with `detail`. Do not pass a user ID or session ID in financial tool arguments; the bearer token determines ownership.

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/health` | Liveness |
| POST | `/demo/session` | Creates isolated demo snapshot; returns bearer token once |
| GET/PATCH | `/profile` | Reads/changes own snapshot; PATCH increments version |
| POST | `/tools/safe-to-spend` | Daily minimum above reserve through `horizon_date` |
| POST | `/tools/simulate-purchase` | Cash, installment, or deferred schedule and daily series |
| POST | `/plans/drafts` | Recalculates a scenario and stores a pending draft |
| POST | `/plans/{draft_id}/confirm` | Explicit commit; requires `Idempotency-Key` header |
| GET | `/plans` | Lists committed plans for current session |

Example simulation:

```json
{
  "amount_vnd": 25000000,
  "payment_type": "installment",
  "purchase_date": "2026-11-28",
  "horizon_date": "2027-11-01",
  "term_months": 12,
  "total_fees_vnd": 2000000,
  "first_due_date": "2026-12-01"
}
```

The engine requires known total installment fees and first due date. It allocates the total evenly across installments, with integer remainders in the earliest payments. It does **not** model interest compounding, down payment, or lender contract details yet. UI must label these assumptions and ask for missing terms.

For UI events use `schema_version=1`, `session_id`, `turn_id`, `tool_call_id`, `snapshot_id`, `type`, `payload`. The client must reject any event whose session, turn or snapshot differs from current state. The allowlist is `ui.cashflow`, `ui.comparison`, `ui.draft`, `plan.committed`, `tool.failed`.

The local API has no public voice credential endpoint yet. Add it after the provider spike and protect it with auth, per-session rate limits and a spend cap.
