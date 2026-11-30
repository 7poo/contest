"""Synthetic baseline cashflow forecast: `finance.cashflow()`'s median plus a
documented, deterministic uncertainty band.

This is the IL02 "Predictive baseline" slice (`docs/release-plan-intelligence.md`,
section "IL02 -- Predictive baseline"; see also `docs/architecture-intelligence-layers.md`
section 5, "L4 -- Predictive Intelligence"). It is deliberately **not** L4 as the
original seven-layer proposal describes it: a model fit to real transaction history.
This repo has no real historical transaction data flowing anywhere yet -- IL03's CSV
parser exists (`ingestion/csv_parser.py`) but no route calls it, so nothing has
actually been imported into the ledger (see `docs/codemap.md`'s entry for that
module). Fitting a model against history that does not exist would be meaningless,
so this module does the honest thing instead: it reuses `finance.cashflow()`'s own
deterministic balance projection (built from the user's *declared* `CashItem`s --
salary, rent, etc.) as the median, and wraps it in a synthetic uncertainty band that
widens with time-from-now. It never recomputes or duplicates that balance
projection -- `cashflow()` stays the single source of truth for it, used by
`safe_to_spend()`/`simulate_purchase()` exactly as before this module existed.
Nothing here feeds back into, or replaces, that deterministic path.

Band formula (the one real judgment call in this slice -- flagged explicitly here,
same discipline `finance._occurrences()`'s docstring and the other IL slices use):

    t_days          = (point.date - snapshot.as_of).days        # always >= 0
    daily_shock_vnd = DAILY_UNCERTAINTY_RATE * mean(|item.amount_vnd|
                                                      for item in snapshot.items)
    half_width_vnd  = daily_shock_vnd * sqrt(t_days)
    p10_vnd         = median_vnd - floor(half_width_vnd)
    p90_vnd         = median_vnd + ceil(half_width_vnd)

- `sqrt(t_days)` time-scaling is the standard random-walk assumption: if each day
  carries an independent, roughly-sized "shock" on top of the declared deterministic
  flows, the *variance* of the cumulative shock after `t` days grows linearly with
  `t`, so a defensible band half-width (its standard deviation) grows with
  `sqrt(t)`. This is the textbook baseline to reach for when there is no historical
  variance to fit -- there isn't one here, see above -- not a number tuned against
  real data.
- `daily_shock_vnd` scales with the *actual* size of this snapshot's declared items
  (mean absolute amount of `snapshot.items`) rather than a flat currency-agnostic
  constant, so the band stays proportionate whether the snapshot looks like the
  35M-VND-balance demo fixture or a very different income scale. A flat VND constant
  would be arbitrary. If a snapshot declares no items at all, `daily_shock_vnd` is
  `0.0`: there is nothing on record to size a plausible deviation against, so the
  band degenerates to zero width (the median is reported with no modeled
  uncertainty) rather than inventing a number from nothing.
- `DAILY_UNCERTAINTY_RATE = 0.10` is a judgment call, not a measured statistic --
  there is no historical data to measure it against yet (see `basis` below). It is a
  module-level constant precisely so it is easy to find and retune later once real
  variance is available.
- The band is intentionally asymmetric **by rounding, not by model**: `floor` on the
  low side and `ceil` on the high side guarantee `p10_vnd <= median_vnd <= p90_vnd`
  and a non-shrinking width even after truncating a float half-width down to integer
  VND -- never a negative-width band from naive rounding.
- The series granularity mirrors `cashflow()`'s own output exactly: one point per day
  something actually changes, balance implicitly constant in between. This module
  does not resample to one row per literal calendar day -- that would be a second,
  divergent projection decision layered on top of `finance.py`'s, which is exactly
  what "reuse, don't reimplement" rules out.

`basis` is always `"synthetic"` today. There is deliberately no parameter on
`forecast_cashflow()` to request `"historical"` -- adding one would be a flag no
caller could ever truthfully set, since nothing in this repo computes real
historical variance yet. A future `"historical"` basis would need: (a) IL03's CSV
parser wired to an actual ingestion route (it isn't -- see `docs/codemap.md`'s
`ingestion/csv_parser.py` entry), (b) enough real transaction history behind a
session for a variance estimate to mean anything, and (c) a separate code path that
derives `daily_shock_vnd` (or replaces the whole band formula) from that real
history instead of from `snapshot.items`. Until all three exist, this module has
exactly one producible `basis` value; the `Literal["synthetic", "historical"]` type
exists so that future path can slot in without a breaking type change, not because
this module can produce the other value today.

Read-only / pure: no DB access, no route, no I/O, no caching (IL02.4's
precompute-and-cache-by-snapshot_id is a stretch goal for whoever wires this to a
route -- out of scope for this slice, see `docs/release-plan-intelligence.md`).
Horizon-before-`as_of` is not special-cased here -- `forecast_cashflow()` calls
`finance.cashflow()` first and lets its `ValueError("horizon precedes snapshot")`
propagate unchanged, the same way `safe_to_spend()`/`simulate_purchase()` never
catch or reword that error either (see `finance.py`). Inventing a different error
type or message for this one function would be a second, inconsistent convention
for the same failure mode.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from typing import Literal

from .finance import Snapshot, cashflow

# Fraction of a snapshot's mean absolute declared CashItem amount treated as one
# day's "typical shock" size for the synthetic uncertainty band. Not a measured
# statistic -- see the module docstring. Kept as a single named constant so it is
# easy to find and retune once real historical variance exists.
DAILY_UNCERTAINTY_RATE = 0.10


@dataclass(frozen=True)
class ForecastPoint:
    """One day of the forecast: the reused deterministic median plus a band.

    Field names match the `series[]` item shape already locked in
    `docs/api-contract.md`'s "Đề xuất v0.3" section for `POST /tools/forecast-cashflow`.
    """

    date: date
    median_vnd: int
    p10_vnd: int
    p90_vnd: int


@dataclass(frozen=True)
class ForecastResult:
    """Whole-horizon forecast. `basis` is always `"synthetic"` -- see module docstring."""

    snapshot_id: str
    as_of: date
    horizon_date: date
    basis: Literal["synthetic", "historical"]
    series: tuple[ForecastPoint, ...]


def _daily_shock_vnd(snapshot: Snapshot) -> float:
    """Synthetic per-day uncertainty scale in VND (float -- internal only, never
    published directly; see module docstring for why this is `0.0` when a snapshot
    declares no items, and why the scale is tied to `snapshot.items`'s own
    magnitudes rather than a flat constant).
    """
    if not snapshot.items:
        return 0.0
    magnitudes = [abs(item.amount_vnd) for item in snapshot.items]
    return DAILY_UNCERTAINTY_RATE * (sum(magnitudes) / len(magnitudes))


def forecast_cashflow(snapshot: Snapshot, horizon_date: date) -> ForecastResult:
    """Baseline-plus-synthetic-uncertainty forecast through `horizon_date`.

    Median = `finance.cashflow(snapshot, horizon_date)`'s own daily balance series,
    reused point for point (see module docstring -- this function never recomputes a
    balance projection). Each point additionally carries a `p10_vnd`/`p90_vnd` band
    that widens with time-from-now; see module docstring for the exact formula and
    the reasoning behind it.

    Raises the same `ValueError` as `finance.cashflow()` when `horizon_date` precedes
    `snapshot.as_of` -- propagated unchanged, not caught or reworded, matching how
    `safe_to_spend()`/`simulate_purchase()` already handle that case.
    """
    median_series = cashflow(snapshot, horizon_date)
    daily_shock_vnd = _daily_shock_vnd(snapshot)

    points: list[ForecastPoint] = []
    for point in median_series:
        days_since_as_of = (point.date - snapshot.as_of).days
        half_width_vnd = daily_shock_vnd * math.sqrt(days_since_as_of)
        low_delta = math.floor(half_width_vnd)
        high_delta = math.ceil(half_width_vnd)
        points.append(
            ForecastPoint(
                date=point.date,
                median_vnd=point.balance_vnd,
                p10_vnd=point.balance_vnd - low_delta,
                p90_vnd=point.balance_vnd + high_delta,
            )
        )

    return ForecastResult(
        snapshot_id=snapshot.id,
        as_of=snapshot.as_of,
        horizon_date=horizon_date,
        # Only value any code path produces today -- see module docstring for what
        # a future "historical" path would require before this could honestly change.
        basis="synthetic",
        series=tuple(points),
    )
