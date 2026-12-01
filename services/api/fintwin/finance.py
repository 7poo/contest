"""Integer-VND financial calculations. Dates are local calendar dates in Asia/Ho_Chi_Minh."""

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal


@dataclass(frozen=True)
class CashItem:
    due_date: date
    amount_vnd: int  # Positive income; negative expense.
    label: str
    recurrence: Literal["none", "monthly"] = "none"


@dataclass(frozen=True)
class Snapshot:
    id: str
    as_of: date
    balance_vnd: int
    reserve_vnd: int
    items: tuple[CashItem, ...]


@dataclass(frozen=True)
class CashPoint:
    date: date
    balance_vnd: int
    reserve_gap_vnd: int


def _add_months(day: date, months: int) -> date:
    year = day.year + (day.month - 1 + months) // 12
    month = (day.month - 1 + months) % 12 + 1
    first_next = date(year + (month == 12), month % 12 + 1, 1)
    last = first_next - timedelta(days=1)
    return date(year, month, min(day.day, last.day))


def next_cash_item_date(item: CashItem, on_or_after: date) -> date | None:
    """Find the next scheduled date using the original monthly anchor."""
    if item.due_date >= on_or_after:
        return item.due_date
    if item.recurrence != "monthly":
        return None
    months = (on_or_after.year - item.due_date.year) * 12 + on_or_after.month - item.due_date.month
    candidate = _add_months(item.due_date, months)
    return candidate if candidate >= on_or_after else _add_months(item.due_date, months + 1)


def _occurrences(item: CashItem, as_of: date, through: date) -> list[date]:
    """Dates `item` actually lands on within `[as_of, through]`.

    `"none"` fires once, on its own `due_date`. `"monthly"` repeats every
    month from its first `due_date` up to `through` -- the B05.1 fix for the
    documented gap where a stored monthly salary/expense row only fired once
    instead of recurring to the query horizon. Each occurrence is computed as
    `_add_months(item.due_date, k)`, re-anchored to the *original* due_date
    every time rather than chained from the previous occurrence, so a
    due_date on the 31st clamps consistently to each month's own last day
    (handles month-end and leap-day correctly) instead of drifting earlier
    month over month (Jan 31 -> Feb 28 -> Mar 28 would be the drifting bug).
    """
    if item.recurrence == "none":
        return [item.due_date] if as_of <= item.due_date <= through else []
    if item.recurrence != "monthly":
        raise ValueError(f"unsupported recurrence: {item.recurrence!r}")
    if item.due_date > through:
        return []
    occurrences: list[date] = []
    month = 0
    while True:
        occurrence = _add_months(item.due_date, month)
        if occurrence > through:
            break
        if occurrence >= as_of:
            occurrences.append(occurrence)
        month += 1
    return occurrences


def cashflow(
    snapshot: Snapshot, through: date, extra: tuple[CashItem, ...] = ()
) -> list[CashPoint]:
    if through < snapshot.as_of:
        raise ValueError("horizon precedes snapshot")
    daily_net: dict[date, int] = {}
    for item in snapshot.items + extra:
        for occurrence in _occurrences(item, snapshot.as_of, through):
            daily_net[occurrence] = daily_net.get(occurrence, 0) + item.amount_vnd
    points = [
        CashPoint(snapshot.as_of, snapshot.balance_vnd, snapshot.balance_vnd - snapshot.reserve_vnd)
    ]
    balance = snapshot.balance_vnd
    for day, net in sorted(daily_net.items()):
        balance += net
        points.append(CashPoint(day, balance, balance - snapshot.reserve_vnd))
    return points


def safe_to_spend(snapshot: Snapshot, through: date) -> dict:
    points = cashflow(snapshot, through)
    minimum = min(point.reserve_gap_vnd for point in points)
    return {
        "snapshot_id": snapshot.id,
        "horizon_date": through.isoformat(),
        "available_vnd": max(0, minimum),
        "shortfall_vnd": max(0, -minimum),
        "minimum_balance_vnd": min(point.balance_vnd for point in points),
        "reserve_vnd": snapshot.reserve_vnd,
        "series": [point.__dict__ | {"date": point.date.isoformat()} for point in points],
    }


def simulate_purchase(
    snapshot: Snapshot,
    *,
    amount_vnd: int,
    payment_type: Literal["cash", "installment", "defer"],
    purchase_date: date,
    horizon_date: date,
    term_months: int | None = None,
    total_fees_vnd: int | None = None,
    first_due_date: date | None = None,
) -> dict:
    if amount_vnd <= 0 or purchase_date < snapshot.as_of:
        raise ValueError("invalid amount or purchase date")
    if horizon_date < purchase_date:
        raise ValueError("horizon precedes purchase")
    schedule: list[CashItem]
    if payment_type in {"cash", "defer"}:
        if term_months is not None or total_fees_vnd is not None:
            raise ValueError("cash/defer cannot include installment terms")
        schedule = [CashItem(purchase_date, -amount_vnd, "purchase")]
        total_cost = amount_vnd
    elif payment_type == "installment":
        if not term_months or term_months < 1 or term_months > 60:
            raise ValueError("term_months must be 1..60")
        if total_fees_vnd is None or total_fees_vnd < 0:
            raise ValueError("installment fees must be known and nonnegative")
        if first_due_date is None or first_due_date < purchase_date:
            raise ValueError("first_due_date must be on or after purchase")
        total_cost = amount_vnd + total_fees_vnd
        base, remainder = divmod(total_cost, term_months)
        schedule = [
            CashItem(_add_months(first_due_date, i), -(base + (i < remainder)), "installment")
            for i in range(term_months)
        ]
    else:
        raise ValueError("unsupported payment type")
    points = cashflow(snapshot, horizon_date, tuple(schedule))
    minimum_gap = min(point.reserve_gap_vnd for point in points)
    return {
        "snapshot_id": snapshot.id,
        "payment_type": payment_type,
        "amount_vnd": amount_vnd,
        "total_cost_vnd": total_cost,
        "fees_vnd": total_cost - amount_vnd,
        "minimum_balance_vnd": min(point.balance_vnd for point in points),
        "reserve_shortfall_vnd": max(0, -minimum_gap),
        "schedule": [
            {"date": item.due_date.isoformat(), "amount_vnd": -item.amount_vnd} for item in schedule
        ],
        "series": [point.__dict__ | {"date": point.date.isoformat()} for point in points],
    }


def demo_snapshot(snapshot_id: str = "demo-snapshot") -> Snapshot:
    """Contest fixture: 35m balance, 8m obligations before salary, 15m reserve.

    Mirrors the DB-backed demo fixture in `seed.py` exactly (same amounts,
    dates, and `recurrence` flags) so both the in-memory finance tests and
    the live `/demo/session` route exercise the same recurrence-expansion
    path in `cashflow()`/`_occurrences()` -- no separate manual unrolling.
    """
    return Snapshot(
        id=snapshot_id,
        as_of=date(2026, 11, 28),
        balance_vnd=35_000_000,
        reserve_vnd=15_000_000,
        items=(
            CashItem(date(2026, 11, 29), -8_000_000, "pre-salary essentials"),
            CashItem(date(2026, 12, 1), 20_000_000, "salary", "monthly"),
            CashItem(date(2026, 12, 15), -12_000_000, "monthly essentials", "monthly"),
        ),
    )
