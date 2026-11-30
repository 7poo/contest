"""IL03: tests for the CSV ingestion parser (CSV only this slice -- OCR/
receipt-vision is explicitly deferred, see
`services/api/fintwin/ingestion/csv_parser.py`'s module docstring).

Documents and locks in the one real design decision this parser makes that
the task description left open: income vs. expense is read from an
explicit `kind`/`type` column, never inferred from the amount's sign. A
negative (or zero) amount is rejected outright regardless of what `kind`
says -- see `csv_parser.py`'s own module docstring ("Income vs. expense
convention") for the full reasoning, including why this follows
`CashflowItemInput`'s unsigned-amount-plus-kind-column convention rather
than `finance.CashItem`'s signed-amount convention.
`test_negative_amount_is_rejected_even_with_explicit_kind` below is the
test that locks this in.

Also includes a parity check against the real `CashflowItemInput` in
`services/api/fintwin/app.py`: `csv_parser.py`'s module docstring explains
why it does not import that class directly (a real circular-import risk
with the future `POST /ingestion/csv-drafts` route, plus `app.py`'s
module-level `app = create_app()` booting a real DB engine as an import
side effect -- confirmed empirically while building this, not assumed) --
so instead, this file imports it once, here, and round-trips every "ok"
row this parser produces through the real class, so any future drift
between the two fails a test immediately instead of silently diverging.
Setting `FINTWIN_DB_PATH` to an in-memory SQLite URL *before* that one
import keeps the resulting side effect off the shared `fintwin.db` file
even when this test file runs on its own (`pytest tests/test_ingestion.py`,
exactly this slice's own verification command) rather than as part of the
full suite, where `tests/test_api.py` would trigger the same import
(against the real on-disk fallback file) first regardless of anything
done here.
"""

import os

# Must run before `from fintwin.app import ...` below -- see module
# docstring. `setdefault` so this never overrides an explicit
# FINTWIN_DATABASE_URL/FINTWIN_POSTGRES_URL a CI runner might have set
# (`_database_url()` in app.py checks those first anyway, so this only
# takes effect in the plain-SQLite-fallback case this is aimed at).
os.environ.setdefault("FINTWIN_DB_PATH", ":memory:")

from datetime import date

import pytest
from fintwin.app import MAX_VND, CashflowItemInput, ProfileDraftRequest
from fintwin.ingestion.csv_parser import (
    CsvParseResult,
    NeedsReviewRow,
    ParsedCashflowItem,
    parse_csv,
)

AS_OF = date(2026, 1, 1)


def _minimal_profile_draft_request(items: list[ParsedCashflowItem]) -> ProfileDraftRequest:
    """Wraps parsed items in the real `ProfileDraftRequest` (not just the
    per-item `CashflowItemInput`) so a round-trip test actually exercises
    `_bounded_calendar()` -- the model-validator that enforces the 10-year
    horizon. `CashflowItemInput` alone has no `due_date` upper bound at all
    (confirmed by an independent review: `CashflowItemInput(due_date=date(2080,1,1),
    ...)` validates with no error), so a round-trip through only that class
    cannot catch `_MAX_HORIZON` drift between this parser and `app.py` --
    this is the fix for that gap."""
    return ProfileDraftRequest(
        balance_vnd=0,
        reserve_vnd=0,
        as_of=AS_OF,
        items=[item.as_cashflow_item_dict() for item in items],
        goals=[],
        base_snapshot_id="test-snapshot",
        base_version=1,
    )


# --- Clean input, and parity with the real CashflowItemInput --------------


def test_clean_csv_parses_all_rows_into_ok_with_correct_fields():
    csv_text = (
        "date,amount,description,kind\n"
        "2026-01-05,150000,Coffee with friends,expense\n"
        "2026-01-10,20000000,Monthly salary,income\n"
        "05/02/2026,1,Tiny expense edge case,expense\n"  # DD/MM/YYYY form
    )
    result = parse_csv(csv_text, as_of=AS_OF)

    assert isinstance(result, CsvParseResult)
    assert result.needs_review == []
    assert result.ok == [
        ParsedCashflowItem(
            kind="expense",
            amount_vnd=150_000,
            due_date=date(2026, 1, 5),
            label="Coffee with friends",
            recurrence="none",
            essential=False,
        ),
        ParsedCashflowItem(
            kind="income",
            amount_vnd=20_000_000,
            due_date=date(2026, 1, 10),
            label="Monthly salary",
            recurrence="none",
            essential=False,
        ),
        ParsedCashflowItem(
            kind="expense",
            amount_vnd=1,
            due_date=date(2026, 2, 5),  # DD/MM/YYYY: day=05, month=02 -- not May 2nd
            label="Tiny expense edge case",
            recurrence="none",
            essential=False,
        ),
    ]


def test_ok_rows_round_trip_through_the_real_cashflow_item_input():
    """Parity check, not a new copy of validation logic: every row this
    parser calls "ok" must also validate cleanly against the real
    `CashflowItemInput` (`services/api/fintwin/app.py`) -- the model this
    parser mirrors but deliberately does not import at module scope (see
    both module docstrings)."""
    csv_text = "date,amount,description,kind\n2026-01-05,150000,Coffee,expense\n2026-01-10,20000000,Salary,income\n"
    result = parse_csv(csv_text, as_of=AS_OF)
    assert len(result.ok) == 2

    for item in result.ok:
        validated = CashflowItemInput(**item.as_cashflow_item_dict())
        assert validated.kind == item.kind
        assert validated.amount_vnd == item.amount_vnd
        assert validated.due_date == item.due_date
        assert validated.label == item.label
        assert validated.recurrence == "none"
        assert validated.essential is False

    # Also round-trip through ProfileDraftRequest, not just CashflowItemInput
    # alone -- see _minimal_profile_draft_request's docstring for why.
    _minimal_profile_draft_request(result.ok)


def test_ok_row_at_the_horizon_boundary_round_trips_through_profile_draft_request():
    """Dedicated drift check for `_MAX_HORIZON`: an independent review found
    that the general-case round-trip test above uses dates so close to
    `as_of` that a real `MAX_HORIZON` change in `app.py` wouldn't move them
    out of range, so that test alone could not catch horizon drift even
    with `ProfileDraftRequest` added. This test instead parses a row dated
    exactly on `csv_parser.py`'s own accepted boundary (`as_of` + 10 years)
    and proves it still round-trips through the real `ProfileDraftRequest`
    without raising -- if a future session changes `MAX_HORIZON` in `app.py`
    without updating `csv_parser._MAX_HORIZON` to match, this boundary row
    would either (a) already have been rejected by `parse_csv()` itself if
    the real horizon shrank below it (never reaching this assertion), or
    (b) still be accepted by `parse_csv()` but then raise here when it no
    longer fits the real, now-different `_bounded_calendar()` bound --
    either way, drift at the boundary is no longer silent."""
    # `_MAX_HORIZON` is a fixed `timedelta(days=365*10)`, not calendar-aware,
    # so AS_OF + 10 years is NOT 2036-01-01 -- two leap years (2028, 2032)
    # fall inside this span, so the fixed 3650-day offset lands two days
    # earlier. Computed directly rather than assumed, to avoid repeating
    # that exact mistake here: `date(2026, 1, 1) + timedelta(days=3650)`.
    boundary_date = date(2035, 12, 30)
    csv_text = f"date,amount,description,kind\n{boundary_date.isoformat()},100000,Boundary row,expense\n"
    result = parse_csv(csv_text, as_of=AS_OF)
    assert result.needs_review == []
    assert len(result.ok) == 1
    assert result.ok[0].due_date == boundary_date

    _minimal_profile_draft_request(result.ok)  # must not raise


def test_ok_row_at_the_amount_and_label_boundary_round_trips():
    """Dedicated drift check for `MAX_VND` and the label length bound,
    parallel to the horizon boundary test above -- uses values sitting
    exactly on `csv_parser.py`'s own accepted limits (`MAX_VND`, a 100-char
    label) rather than comfortably inside them, so a future drift in either
    real bound is caught even if it doesn't happen to invalidate the other
    tests' comfortably-mid-range sample values."""
    hundred_char_label = "x" * 100
    csv_text = (
        f"date,amount,description,kind\n2026-01-05,{MAX_VND},{hundred_char_label},income\n"
    )
    result = parse_csv(csv_text, as_of=AS_OF)
    assert result.needs_review == []
    assert len(result.ok) == 1
    assert result.ok[0].amount_vnd == MAX_VND
    assert result.ok[0].label == hundred_char_label

    validated = CashflowItemInput(**result.ok[0].as_cashflow_item_dict())
    assert validated.amount_vnd == MAX_VND
    assert validated.label == hundred_char_label


# --- The kind/sign convention, locked in by test ---------------------------


def test_negative_amount_is_rejected_even_with_explicit_kind():
    """The core documented convention: `kind` comes only from an explicit
    column, never from the amount's sign. Here `kind=expense` and "negative
    amount" would *agree* under a sign-inference reading -- and it is still
    rejected, not silently accepted or coerced to +150000."""
    csv_text = "date,amount,description,kind\n2026-01-05,-150000,Refund maybe,expense\n"
    result = parse_csv(csv_text, as_of=AS_OF)

    assert result.ok == []
    assert len(result.needs_review) == 1
    row = result.needs_review[0]
    assert isinstance(row, NeedsReviewRow)
    assert row.line_number == 2
    assert "positive integer" in row.reason
    assert "-150000" in row.reason
    assert "never coerced" in row.reason


def test_zero_amount_is_rejected():
    csv_text = "date,amount,description,kind\n2026-01-05,0,Nothing happened,expense\n"
    result = parse_csv(csv_text, as_of=AS_OF)
    assert result.ok == []
    assert "positive integer" in result.needs_review[0].reason


@pytest.mark.parametrize("kind_value", ["Income", "EXPENSE", " expense ", "InCoMe"])
def test_kind_matching_is_case_and_whitespace_insensitive(kind_value):
    csv_text = f"date,amount,description,kind\n2026-01-05,150000,Something,{kind_value}\n"
    result = parse_csv(csv_text, as_of=AS_OF)
    assert result.needs_review == []
    assert result.ok[0].kind == kind_value.strip().lower()


def test_missing_kind_value_is_rejected_not_inferred():
    csv_text = "date,amount,description,kind\n2026-01-05,150000,Something,\n"
    result = parse_csv(csv_text, as_of=AS_OF)
    assert result.ok == []
    assert "never inferred from amount sign" in result.needs_review[0].reason


def test_unrecognized_kind_value_is_rejected():
    csv_text = "date,amount,description,kind\n2026-01-05,150000,Something,deposit\n"
    result = parse_csv(csv_text, as_of=AS_OF)
    assert result.ok == []
    assert "'deposit'" in result.needs_review[0].reason


# --- Date parsing ------------------------------------------------------------


def test_unparseable_date_is_rejected():
    csv_text = "date,amount,description,kind\nnot-a-date,150000,Mystery charge,expense\n"
    result = parse_csv(csv_text, as_of=AS_OF)
    assert result.ok == []
    assert "unparseable date" in result.needs_review[0].reason


def test_date_before_as_of_is_rejected():
    csv_text = "date,amount,description,kind\n2025-12-31,150000,Too early,expense\n"
    result = parse_csv(csv_text, as_of=AS_OF)
    assert result.ok == []
    assert "before as_of" in result.needs_review[0].reason


def test_date_far_enough_in_the_future_is_rejected_as_a_data_error():
    csv_text = "date,amount,description,kind\n2099-01-01,150000,Clearly wrong,expense\n"
    result = parse_csv(csv_text, as_of=AS_OF)
    assert result.ok == []
    assert "likely a data error" in result.needs_review[0].reason


def test_compact_iso_and_week_date_forms_are_not_accepted():
    """`date.fromisoformat()` on this Python version also accepts a
    compact `YYYYMMDD` form and ISO week-date strings -- more than this
    parser documents elsewhere (plain `YYYY-MM-DD` or `DD/MM/YYYY`). This
    asserts the narrower, documented surface is actually enforced, not
    silently widened by whichever Python patch version runs it."""
    csv_text = "date,amount,description,kind\n20260105,150000,Compact form,expense\n"
    result = parse_csv(csv_text, as_of=AS_OF)
    assert result.ok == []
    assert "unparseable date" in result.needs_review[0].reason


# --- Amount parsing ----------------------------------------------------------


def test_bad_amount_format_is_rejected():
    csv_text = "date,amount,description,kind\n2026-01-05,abc,Garbled amount,expense\n"
    result = parse_csv(csv_text, as_of=AS_OF)
    assert result.ok == []
    assert "bad amount format" in result.needs_review[0].reason


def test_decimal_amount_is_rejected_not_rounded():
    csv_text = "date,amount,description,kind\n2026-01-05,150000.50,Has cents,expense\n"
    result = parse_csv(csv_text, as_of=AS_OF)
    assert result.ok == []
    assert "bad amount format" in result.needs_review[0].reason


def test_comma_grouped_amount_is_accepted():
    csv_text = 'date,amount,description,kind\n2026-01-05,"1,250,000",Big ticket,expense\n'
    result = parse_csv(csv_text, as_of=AS_OF)
    assert result.needs_review == []
    assert result.ok[0].amount_vnd == 1_250_000


# --- Missing/required columns -----------------------------------------------


def test_missing_required_column_entirely_is_rejected_as_a_single_whole_file_error():
    csv_text = "date,amount,description\n2026-01-05,150000,Coffee\n"
    result = parse_csv(csv_text, as_of=AS_OF)
    assert result.ok == []
    assert len(result.needs_review) == 1
    row = result.needs_review[0]
    assert row.line_number is None
    assert row.raw == {}
    assert "missing required column" in row.reason
    assert "kind" in row.reason


def test_multiple_missing_columns_are_all_named_in_one_combined_error():
    csv_text = "description,kind\nCoffee,expense\n"
    result = parse_csv(csv_text, as_of=AS_OF)
    assert result.ok == []
    reason = result.needs_review[0].reason
    assert "date" in reason
    assert "amount" in reason


def test_empty_csv_text_is_reported_as_missing_header_not_a_crash():
    result = parse_csv("", as_of=AS_OF)
    assert result.ok == []
    assert len(result.needs_review) == 1
    assert result.needs_review[0].line_number is None


# --- Label / description, with the optional category fallback --------------


def test_blank_label_falls_back_to_category():
    csv_text = "date,amount,description,kind,category\n2026-01-05,150000,,expense,groceries\n"
    result = parse_csv(csv_text, as_of=AS_OF)
    assert result.needs_review == []
    assert result.ok[0].label == "groceries"


def test_blank_label_and_blank_category_is_rejected():
    csv_text = "date,amount,description,kind,category\n2026-01-05,150000,,expense,\n"
    result = parse_csv(csv_text, as_of=AS_OF)
    assert result.ok == []
    assert "missing description/label" in result.needs_review[0].reason


def test_overlong_label_is_rejected_not_truncated():
    long_label = "x" * 101
    csv_text = f"date,amount,description,kind\n2026-01-05,150000,{long_label},expense\n"
    result = parse_csv(csv_text, as_of=AS_OF)
    assert result.ok == []
    assert "over the 100 limit" in result.needs_review[0].reason


# --- Row/line bookkeeping, blank lines, headers -----------------------------


def test_line_numbers_count_the_header_as_line_1_and_account_for_blank_lines():
    """A truly empty physical line is silently skipped *inside*
    `csv.DictReader`'s own iterator (verified directly against this
    project's interpreter before relying on it, not assumed) -- it never
    reaches this parser's loop as a row at all. `line_number` must still
    land on 4 here (not 3), i.e. it has to come from the reader's own
    physical line tracking, not a per-yielded-row counter."""
    csv_text = (
        "date,amount,description,kind\n"  # line 1 (header)
        "2026-01-05,150000,Fine,expense\n"  # line 2 (ok)
        "\n"  # line 3, truly blank -- skipped inside DictReader itself
        "2026-01-06,bad,Broken,expense\n"  # line 4 (needs_review)
    )
    result = parse_csv(csv_text, as_of=AS_OF)
    assert len(result.ok) == 1
    assert len(result.needs_review) == 1
    assert result.needs_review[0].line_number == 4


def test_fully_blank_row_with_commas_is_skipped_not_reported_either_way():
    csv_text = "date,amount,description,kind\n2026-01-05,150000,Fine,expense\n,,,\n"
    result = parse_csv(csv_text, as_of=AS_OF)
    assert len(result.ok) == 1
    assert result.needs_review == []


def test_header_matching_is_case_insensitive_and_strips_bom():
    csv_text = "﻿DATE,Amount,Description,Kind\n2026-01-05,150000,Coffee,expense\n"
    result = parse_csv(csv_text, as_of=AS_OF)
    assert result.needs_review == []
    assert result.ok[0].amount_vnd == 150_000


def test_unrecognized_extra_column_is_ignored_not_an_error():
    csv_text = "date,amount,description,kind,bank_ref\n2026-01-05,150000,Coffee,expense,REF123\n"
    result = parse_csv(csv_text, as_of=AS_OF)
    assert result.needs_review == []
    assert len(result.ok) == 1


def test_raw_values_are_preserved_verbatim_for_a_rejected_row():
    csv_text = "date,amount,description,kind\n2026-01-05,-5,Oops,expense\n"
    result = parse_csv(csv_text, as_of=AS_OF)
    assert result.needs_review[0].raw == {
        "date": "2026-01-05",
        "amount": "-5",
        "description": "Oops",
        "kind": "expense",
    }
