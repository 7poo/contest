"""Response composer: use a guarded model draft, or the fixed template.

The caller supplies the model's placeholder draft (this module never calls a
model) and the existing template reply. The draft is used only if the output
guard passes; otherwise the template is returned unchanged. Money values in the
final text always come from server facts via ``output_guard.fill``.

Nothing here logs the draft, the fallback or the user's text. ``ComposeResult``
keeps the text out of its ``repr``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from .facts import FactSet
from .output_guard import check_draft, fill
from .vi_format import Channel


@dataclass(frozen=True)
class ComposeResult:
    text: str = field(repr=False)
    used_fallback: bool
    violations: tuple[str, ...]


def compose(
    draft: str | None,
    *,
    fallback: str,
    facts: FactSet,
    user_text: str,
    channel: Channel,
    as_of: date | None,
    allowed_write_claims: frozenset[str],
    allowed_literals: frozenset[str] = frozenset(),
) -> ComposeResult:
    """Return the filled draft if it passes the guard, else ``fallback`` as is."""
    if draft is None or not draft.strip():
        return ComposeResult(text=fallback, used_fallback=True, violations=())
    guard = check_draft(
        draft,
        facts,
        user_text=user_text,
        channel=channel,
        allowed_write_claims=allowed_write_claims,
        allowed_literals=allowed_literals,
        as_of=as_of,
    )
    if not guard.ok:
        return ComposeResult(text=fallback, used_fallback=True, violations=guard.violations)
    text = fill(draft, facts, channel, as_of, guard=guard)
    return ComposeResult(text=text, used_fallback=False, violations=())
