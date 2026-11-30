"""IL03: minimal data ingestion (CSV only this slice; receipt/OCR vision is
explicitly deferred -- see `docs/release-plan-intelligence.md`'s "IL03" and
`docs/architecture-intelligence-layers.md` section 3).

This package turns untrusted CSV text into a *proposal*: a list of rows
shaped like `services/api/fintwin/app.py`'s `CashflowItemInput`, plus a list
of rows rejected with a specific reason. It never writes to the database and
never calls `POST /profile/drafts` itself -- the existing draft -> explicit
UI confirmation -> idempotent DB transaction -> receipt flow (AGENTS.md)
still applies in full; this module only produces input for the first step
of it. See `csv_parser.py`'s module docstring for the exact validation rules
and the income/expense convention this format uses.
"""

from .csv_parser import CsvParseResult, NeedsReviewRow, ParsedCashflowItem, parse_csv

__all__ = ["CsvParseResult", "NeedsReviewRow", "ParsedCashflowItem", "parse_csv"]
