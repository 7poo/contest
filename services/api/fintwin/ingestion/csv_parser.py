"""CSV -> `CashflowItemInput`-shaped draft rows (IL03, CSV only this slice).

Scope and non-goals
--------------------
This module is a pure parser/validator: `parse_csv()` takes raw CSV text and
an `as_of` date and returns two lists, nothing else. It does not touch any
database table, does not call any HTTP endpoint, and does not decide
anything about money on its own -- per AGENTS.md's invariants, data from an
uploaded CSV is untrusted input, validated here at the boundary, and the
output is only ever a *proposal*. Whoever calls this (a future
`POST /ingestion/csv-drafts` route, or a human/script assembling a request)
still has to send the "ok" rows through the existing
`POST /profile/drafts` -> explicit UI confirmation -> confirm endpoint
before any of them can affect `financial_snapshots`/`cashflow_items`. OCR/
receipt-vision ingestion is explicitly out of scope for this slice (see
`docs/release-plan-intelligence.md`'s IL03.4, marked "if time remains").

Why this does not import `services.api.fintwin.app` (a deliberate judgment
call, flagged explicitly rather than silently done)
----------------------------------------------------
The task for this slice asked to reuse `app.py`'s `CashflowItemInput`
Pydantic model by importing it if reasonably possible, rather than
redefining a parallel schema that could drift. That was tried first, and
rejected for two concrete reasons found while reading `app.py`, not a style
preference:

1. `app.py`'s last line is `app = create_app()`, executed unconditionally at
   module import time (needed so `uvicorn fintwin.app:app` has something to
   serve). `create_app()` builds a real SQLAlchemy `Engine` and calls
   `metadata.create_all(engine, checkfirst=True)` against it -- by default
   `sqlite+pysqlite:///./fintwin.db`, the exact file AGENTS.md says never to
   hand-edit. Merely importing a name from `app.py` -- even a Pydantic
   class, even via a local/deferred import inside a function -- runs that
   line, so every call to this module's parser would silently boot a
   FastAPI app and touch a SQLite file as a side effect of parsing some CSV
   text in memory. That is a surprising, heavyweight dependency for a
   module whose own job description is "no I/O, no DB".
2. `docs/api-contract.md`'s v0.3 proposal anticipates a *future*
   `POST /ingestion/csv-drafts` route living in `app.py` that calls into
   this package to do the parsing. If this module imported `app.py` at its
   own top level (or even lazily -- Python still has to fully execute
   `app.py` once to populate `sys.modules['fintwin.app']`), wiring that
   route would create `app.py -> ingestion.csv_parser -> app.py`, a real
   circular import, not a hypothetical one -- `app.py` cannot both be
   imported by this module and import this module.

Given that, this module instead mirrors the exact field constraints
`CashflowItemInput`/`db_schema.py` already enforce (see the constants
below, each with a comment pointing at its source of truth) rather than
inventing looser or stricter rules. The drift risk this was meant to avoid
is covered a different way: `tests/test_ingestion.py` imports the real
`fintwin.app.CashflowItemInput` (safe to do from a *test* -- the full suite
already imports `app.py` via `tests/test_api.py` regardless) and asserts
every row this parser accepts also round-trips cleanly through that real
model, so any future drift between the two fails a test immediately instead
of silently diverging.

Income vs. expense convention (explicit column, never inferred from sign)
--------------------------------------------------------------------------
`db_schema.py`'s `cashflow_items` table (and `CashflowItemInput`) stores an
always-positive `amount_vnd` (`CheckConstraint("amount_vnd > 0")`) plus a
separate `kind IN ('income', 'expense')` column -- unlike
`finance.CashItem`, which instead folds the sign into `amount_vnd` itself
("positive income; negative expense", see `finance.py`). Those are two
different, deliberate conventions at two different layers of this codebase
(see `docs/codemap.md`'s note on this same distinction for the semantic
layer). Because this module's output is meant to flow into
`CashflowItemInput`/`POST /profile/drafts`, it follows *that* layer's
convention, not `finance.CashItem`'s: a CSV row must say "income" or
"expense" explicitly via a `kind`/`type` column. A negative amount is never
read as "this must be an expense" -- it is rejected outright, the same as
any other non-positive amount, regardless of what `kind` says. This is a
deliberate design choice (not the only valid one), made because the
alternative (sign-inferred kind) would silently disagree with this row
format's own "reject non-positive amounts, never coerce" rule for the
ordinary case of a plain negative-amount typo, and would import a
convention from the wrong layer. Tested explicitly below (negative amount
always rejected; missing/blank/garbage `kind` always rejected; sign has no
effect on the rejection).

Column matching
----------------
Headers are matched case-insensitively, with surrounding whitespace and a
leading UTF-8 BOM (common from Excel "CSV UTF-8" exports) stripped. Accepted
header spellings per field are listed in `_FIELD_ALIASES` below. Any column
in the CSV that isn't one of the recognised aliases is read and, for
`category`, used only as a fallback label (see below); anything else
unrecognised is ignored, not an error -- an extra "bank_ref"/"notes2"-style
column some export tool added is not a reason to reject the file.

Required columns, if *any* alias for one is missing from the header row,
fail the whole file immediately with one combined reason listing every
missing field -- not a per-row guess, and not N copies of the same error
for N rows. Required: date, amount, description/label, kind/type. The
`category` column is fully optional, and -- per IL03.1's own instruction not
to confidently infer a category -- is used only as a fallback for `label`
when the description/label cell is blank, never written anywhere else:
`CashflowItemInput` has no category field at all (`db_schema.py` only has
free-text `label` and boolean `essential` -- see `docs/codemap.md`'s
semantic-layer note that a real normalised category column would be a
`db_schema.py` schema change, out of scope here).

Date format: ISO `YYYY-MM-DD`, or `DD/MM/YYYY` (the common Vietnamese/
local written form). `MM/DD/YYYY` is deliberately *not* accepted -- for
many dates it would be ambiguous with `DD/MM/YYYY` (e.g. "03/04/2026"), and
guessing which convention a given file uses is exactly what this module
must not do.

Amount format: an optional leading `+`/`-` sign, then digits, optionally
grouped in threes with commas (`"1,250,000"` or `"1250000"`, not
`"1.250.000"` or `"1250000.00"`). VND has no sub-unit and AGENTS.md's own
invariant is that amounts are integer VND, so any decimal point is a format
error, not a value to round.

A blank line (every cell empty after stripping) is skipped silently -- not
counted as accepted, not counted as rejected -- since spreadsheet exports
routinely leave a trailing blank row and there is no ambiguous *value* there
to misjudge.
"""

import csv
import io
import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

# Mirrors services/api/fintwin/app.py's `CashflowItemInput`/`MAX_VND`/
# `MAX_HORIZON` constraints (see that module's docstring and this file's
# own module docstring for why those are not imported directly). Kept as
# plain constants, each cross-checked against the real values in
# `tests/test_ingestion.py` so a future change to `app.py` that isn't
# mirrored here fails a test rather than silently drifting.
_MAX_AMOUNT_VND = 100_000_000_000
_MAX_HORIZON = timedelta(days=365 * 10)
_LABEL_MIN_LENGTH = 1
_LABEL_MAX_LENGTH = 100

_KNOWN_KINDS: frozenset[str] = frozenset({"income", "expense"})

# Canonical field -> accepted header spellings (matched case-insensitively,
# BOM/whitespace-stripped). "category" has no corresponding
# `CashflowItemInput` field; see the module docstring for how it's used.
_FIELD_ALIASES: dict[str, frozenset[str]] = {
    "date": frozenset({"date", "due_date", "transaction_date"}),
    "amount": frozenset({"amount", "amount_vnd", "value"}),
    "label": frozenset({"description", "label", "memo", "note"}),
    "kind": frozenset({"kind", "type"}),
    "category": frozenset({"category", "category_raw", "tag"}),
}

# Order matters only for the combined "missing required column(s)" message
# below, so it's stable and reads in the same order a human filling a CSV
# template would expect.
_REQUIRED_FIELDS: tuple[str, ...] = ("date", "amount", "label", "kind")

_FIELD_DISPLAY_NAMES: dict[str, str] = {
    "date": "date (accepted headers: date, due_date, transaction_date)",
    "amount": "amount (accepted headers: amount, amount_vnd, value)",
    "label": "description/label (accepted headers: description, label, memo, note)",
    "kind": (
        "kind/type (accepted headers: kind, type) -- income/expense must be "
        "given explicitly here, it is never inferred from the amount's sign"
    ),
}

# Optional leading sign, then plain digits or comma-grouped-in-threes
# digits. No decimal point, no currency symbol, no space/dot grouping --
# see the module docstring's "Amount format" section for why those are
# rejected rather than guessed at.
_AMOUNT_RE = re.compile(r"^[+-]?(\d{1,3}(,\d{3})+|\d+)$")

# DD/MM/YYYY only (see module docstring for why MM/DD/YYYY is not accepted).
_DMY_RE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")

# Strict YYYY-MM-DD shape, checked *before* handing a string to
# `date.fromisoformat()`. As of this Python version, `fromisoformat()` is
# more permissive than plain `YYYY-MM-DD` on its own -- it also accepts a
# compact `YYYYMMDD` form and ISO week-date strings like `"2026-W02-3"`
# (verified directly against this project's interpreter, not assumed from
# memory of an older Python version). Neither of those is documented or
# tested here, and silently accepting one would widen this parser's actual
# behavior past what it claims to do -- exactly the kind of undocumented
# leniency a finance-data parser should not have. This shape check keeps
# the accepted format exactly what the module docstring promises,
# independent of which Python patch version runs it.
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


@dataclass(frozen=True)
class ParsedCashflowItem:
    """One CSV row that parsed cleanly, field-for-field compatible with
    `CashflowItemInput` in `services/api/fintwin/app.py` (same names, same
    types, same constraints). `recurrence` is always `"none"`: a CSV import
    describes one-off historical transactions, not a declared future
    recurring schedule, so this format never produces `"monthly"` rows.
    `essential` always defaults to `False` -- this CSV format has no column
    for it and nothing here infers it.
    """

    kind: Literal["income", "expense"]
    amount_vnd: int
    due_date: date
    label: str
    recurrence: Literal["none", "monthly"] = "none"
    essential: bool = False

    def as_cashflow_item_dict(self) -> dict[str, str | int | bool]:
        """JSON-safe dict with exactly `CashflowItemInput`'s field names --
        ready to drop into `ProfileDraftRequest.items` for
        `POST /profile/drafts` (after whoever calls this has let the user
        review/confirm it; see this package's own module docstring)."""
        return {
            "kind": self.kind,
            "amount_vnd": self.amount_vnd,
            "due_date": self.due_date.isoformat(),
            "label": self.label,
            "recurrence": self.recurrence,
            "essential": self.essential,
        }


@dataclass(frozen=True)
class NeedsReviewRow:
    """One CSV row (or, when `line_number` is `None`, the whole file -- a
    missing header/column) that did not parse cleanly.

    `line_number` is 1-based and counts the header row as line 1, so it
    points at the same line a human would land on opening the file in a
    text editor (the first data row is line 2). `raw` holds the original
    cell values verbatim, keyed by their original header text, for the
    caller to show the user -- empty for a whole-file error, where there is
    no single row to show. `reason` is always a specific, human-readable
    explanation; nothing in this module silently drops or guesses a value
    for an ambiguous row instead of routing it here.
    """

    line_number: int | None
    raw: dict[str, str]
    reason: str


@dataclass(frozen=True)
class CsvParseResult:
    """Return shape of `parse_csv()`: rows ready to review/send to
    `POST /profile/drafts`, and rows that need a human to fix something
    first. Every input row ends up in exactly one of these two lists, or is
    silently skipped only if it is entirely blank (see module docstring)."""

    ok: list[ParsedCashflowItem]
    needs_review: list[NeedsReviewRow]


def parse_csv(csv_text: str, *, as_of: date) -> CsvParseResult:
    """Parse CSV text into `CashflowItemInput`-shaped draft rows.

    `as_of` is the same anchor `ProfileDraftRequest`/`CashflowItemInput`
    validate against in `app.py`: a row dated before `as_of`, or more than
    `MAX_HORIZON` (10 years) after it, is rejected here with the same bound
    the real endpoint would eventually re-check, so an "ok" row from this
    parser should not then turn around and fail `POST /profile/drafts` for
    a reason this function could have caught first.
    """
    # newline="" hands line-ending detection to the csv module itself (the
    # documented stdlib pattern -- see the `csv` module docs' note on
    # `open(..., newline="")`), so a Windows CRLF-saved export doesn't leak
    # a stray "\r" onto the last cell of each row.
    reader = csv.DictReader(io.StringIO(csv_text, newline=""))
    fieldnames = reader.fieldnames

    if not fieldnames:
        return CsvParseResult(
            ok=[],
            needs_review=[
                NeedsReviewRow(
                    line_number=None,
                    raw={},
                    reason=(
                        "CSV has no header row; expected columns for "
                        + ", ".join(_FIELD_DISPLAY_NAMES[field] for field in _REQUIRED_FIELDS)
                    ),
                )
            ],
        )

    header_map, missing = _build_header_map(fieldnames)
    if missing:
        return CsvParseResult(
            ok=[],
            needs_review=[
                NeedsReviewRow(
                    line_number=None,
                    raw={},
                    reason="missing required column(s): " + "; ".join(missing),
                )
            ],
        )

    ok: list[ParsedCashflowItem] = []
    needs_review: list[NeedsReviewRow] = []

    for row in reader:
        # `reader.line_num` (not a manual counter) because `DictReader`
        # silently skips a truly-empty physical line inside its own
        # iterator without yielding a row for it at all -- a plain
        # `enumerate()` here would then under-count every row after one,
        # mislabeling which physical line it came from. `line_num` tracks
        # the underlying reader's true physical line position, so it
        # already accounts for that skip (verified empirically, not just
        # assumed, before relying on it).
        line_number = reader.line_num

        # `DictReader` puts any columns beyond the header count under the
        # `None` key (its `restkey` default); drop that bucket rather than
        # treat it as a named field -- those are unrecognised extra
        # columns, not an error (see module docstring).
        clean_row: dict[str, str] = {
            key: (value or "") for key, value in row.items() if key is not None
        }
        if not any(value.strip() for value in clean_row.values()):
            continue  # fully blank line (e.g. a trailing row from a spreadsheet export)

        item, reason = _parse_row(clean_row, header_map, as_of=as_of)
        if item is not None:
            ok.append(item)
        else:
            needs_review.append(NeedsReviewRow(line_number=line_number, raw=clean_row, reason=reason))

    return CsvParseResult(ok=ok, needs_review=needs_review)


def _normalize_header(raw: str) -> str:
    return raw.replace("﻿", "").strip().lower()


def _build_header_map(fieldnames: list[str]) -> tuple[dict[str, str], list[str]]:
    """Map each canonical field this parser knows about to the actual
    header text used in this file, and list the display names of any
    *required* field with no matching header at all.

    `normalized_to_raw` below keeps the first raw header seen for a given
    normalized name, which matters when two *different* alias spellings are
    both present (e.g. a header row with both `date` and `due_date` --
    `date` wins, since it's listed first). It does NOT describe what
    happens for two columns with the exact same raw header text (e.g.
    `date,date,...`): an independent review found that `csv.DictReader`
    itself collapses same-named columns into one dict key holding the
    *last* column's value before this function ever sees the row, so a
    truly duplicate header silently reads as "last value wins" at the row
    level despite this function only ever recording one (identical-looking)
    raw header string for it. Not exploitable -- parsed output here is only
    ever a proposal pending human review -- but worth knowing if a future
    change relies on "first wins" for this specific case."""
    normalized_to_raw: dict[str, str] = {}
    for raw_header in fieldnames:
        normalized = _normalize_header(raw_header)
        if normalized and normalized not in normalized_to_raw:
            normalized_to_raw[normalized] = raw_header

    header_map: dict[str, str] = {}
    for field, aliases in _FIELD_ALIASES.items():
        for alias in aliases:
            if alias in normalized_to_raw:
                header_map[field] = normalized_to_raw[alias]
                break

    missing = [_FIELD_DISPLAY_NAMES[field] for field in _REQUIRED_FIELDS if field not in header_map]
    return header_map, missing


def _parse_row(
    row: dict[str, str], header_map: dict[str, str], *, as_of: date
) -> tuple[ParsedCashflowItem | None, str]:
    """Validate one data row. Returns `(item, "")` on success or
    `(None, reason)` on the first failure found -- field order below
    (date, amount, kind, label) is arbitrary but fixed, so the same bad row
    always reports the same reason rather than a nondeterministic pick."""
    date_raw = row.get(header_map["date"], "").strip()
    due_date, date_error = _parse_date(date_raw)
    if date_error:
        return None, date_error
    assert due_date is not None  # for type-checkers: date_error == "" implies a value

    if due_date < as_of:
        return None, f"transaction date {due_date.isoformat()} is before as_of ({as_of.isoformat()})"
    horizon_limit = as_of + _MAX_HORIZON
    if due_date > horizon_limit:
        return None, (
            f"transaction date {due_date.isoformat()} is more than 10 years after "
            f"as_of ({as_of.isoformat()}) -- likely a data error"
        )

    amount_raw = row.get(header_map["amount"], "").strip()
    amount_vnd, amount_error = _parse_amount(amount_raw)
    if amount_error:
        return None, amount_error

    kind_raw = row.get(header_map["kind"], "").strip()
    kind, kind_error = _parse_kind(kind_raw)
    if kind_error:
        return None, kind_error

    label_raw = row.get(header_map["label"], "").strip()
    category_raw = ""
    if "category" in header_map:
        category_raw = row.get(header_map["category"], "").strip()
    label = label_raw or category_raw
    if len(label) < _LABEL_MIN_LENGTH:
        return None, "missing description/label (and no category value to fall back to)"
    if len(label) > _LABEL_MAX_LENGTH:
        return None, f"description/label is {len(label)} characters, over the {_LABEL_MAX_LENGTH} limit"

    assert amount_vnd is not None
    assert kind is not None
    return (
        ParsedCashflowItem(
            kind=kind,
            amount_vnd=amount_vnd,
            due_date=due_date,
            label=label,
            recurrence="none",
            essential=False,
        ),
        "",
    )


def _parse_date(raw: str) -> tuple[date | None, str]:
    if not raw:
        return None, "missing date value"
    if _ISO_DATE_RE.match(raw):
        try:
            return date.fromisoformat(raw), ""
        except ValueError:
            return None, f"unparseable date: {raw!r} (looks like YYYY-MM-DD but is out of range)"
    match = _DMY_RE.match(raw)
    if match:
        day_str, month_str, year_str = match.groups()
        try:
            return date(int(year_str), int(month_str), int(day_str)), ""
        except ValueError:
            return None, f"unparseable date: {raw!r} (looks like DD/MM/YYYY but is out of range)"
    return None, f"unparseable date: {raw!r} (expected ISO YYYY-MM-DD or DD/MM/YYYY)"


def _parse_amount(raw: str) -> tuple[int | None, str]:
    if not raw:
        return None, "missing amount value"
    if not _AMOUNT_RE.match(raw):
        return None, (
            f"bad amount format: {raw!r} (expected a whole VND number, optionally "
            "comma-grouped in threes, no decimals or currency symbols)"
        )
    value = int(raw.replace(",", ""))
    if value <= 0:
        return None, (
            f"amount must be a positive integer VND value, got {value} "
            "(negative or zero amounts are rejected, never coerced to positive)"
        )
    if value > _MAX_AMOUNT_VND:
        return None, f"amount {value} exceeds the maximum allowed VND value ({_MAX_AMOUNT_VND})"
    return value, ""


def _parse_kind(raw: str) -> tuple[Literal["income", "expense"] | None, str]:
    normalized = raw.lower()
    if normalized in _KNOWN_KINDS:
        return normalized, ""  # type: ignore[return-value]  # narrowed by the `_KNOWN_KINDS` check above
    if not normalized:
        return None, "missing kind/type value (must be 'income' or 'expense'; never inferred from amount sign)"
    return None, f"kind/type must be 'income' or 'expense', got {raw!r}"
