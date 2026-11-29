"""Pure integer allocation for a structured bill split.

This module handles only validated structured fields. It never parses text,
transcripts, images, or names; participant and item identifiers are bounded
opaque codes supplied by the UI.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

MAX_BILL_VND = 100_000_000_000
_CODE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")


class BillSplitValidationError(ValueError):
    """Structured bill input cannot be reconciled safely."""


def build_bill_split_preview(
    *,
    participant_ids: Sequence[str],
    payer_participant_id: str,
    items: Sequence[Mapping[str, object]],
) -> dict[str, object]:
    """Return a deterministic, exact-VND allocation for a bill.

    For each item, integer remainders are assigned one VND at a time to
    lexicographically sorted owner IDs. The function rejects duplicate or
    unused participants/items and never turns an item into fractional VND.
    """
    if len(participant_ids) < 2 or len(participant_ids) > 32:
        raise BillSplitValidationError("participants must contain 2 to 32 entries")
    if any(not isinstance(value, str) or _CODE.fullmatch(value) is None for value in participant_ids):
        raise BillSplitValidationError("participant IDs must be bounded normalized codes")
    if len(set(participant_ids)) != len(participant_ids):
        raise BillSplitValidationError("participant IDs must be unique")
    participants = set(participant_ids)
    if payer_participant_id not in participants:
        raise BillSplitValidationError("payer_participant_id must identify a participant")
    if not items or len(items) > 50:
        raise BillSplitValidationError("items must contain 1 to 50 entries")

    item_ids: set[str] = set()
    used_participants: set[str] = set()
    participant_shares = dict.fromkeys(participant_ids, 0)
    preview_items: list[dict[str, object]] = []
    total_vnd = 0

    for item in items:
        item_id = item.get("item_id")
        amount_vnd = item.get("amount_vnd")
        owner_ids = item.get("owner_participant_ids")
        if not isinstance(item_id, str) or _CODE.fullmatch(item_id) is None:
            raise BillSplitValidationError("item IDs must be bounded normalized codes")
        if item_id in item_ids:
            raise BillSplitValidationError("item IDs must be unique")
        item_ids.add(item_id)
        if type(amount_vnd) is not int or not 0 < amount_vnd <= MAX_BILL_VND:
            raise BillSplitValidationError("item amount_vnd must be a positive integer VND amount")
        if (
            not isinstance(owner_ids, Sequence)
            or isinstance(owner_ids, (str, bytes))
            or not 1 <= len(owner_ids) <= 32
        ):
            raise BillSplitValidationError("each item needs 1 to 32 owner participant IDs")
        if any(not isinstance(value, str) or _CODE.fullmatch(value) is None for value in owner_ids):
            raise BillSplitValidationError("owner participant IDs must be bounded normalized codes")
        if len(set(owner_ids)) != len(owner_ids):
            raise BillSplitValidationError("owner participant IDs must be unique per item")
        if not set(owner_ids).issubset(participants):
            raise BillSplitValidationError("item owner must identify a declared participant")

        used_participants.update(owner_ids)
        total_vnd += amount_vnd
        if total_vnd > MAX_BILL_VND:
            raise BillSplitValidationError("bill total exceeds the supported VND ceiling")

        base_share, remainder = divmod(amount_vnd, len(owner_ids))
        item_shares = []
        for index, owner_id in enumerate(sorted(owner_ids)):
            share_vnd = base_share + int(index < remainder)
            participant_shares[owner_id] += share_vnd
            item_shares.append({"participant_id": owner_id, "share_vnd": share_vnd})
        preview_items.append(
            {"item_id": item_id, "amount_vnd": amount_vnd, "shares": item_shares}
        )

    if used_participants != participants:
        raise BillSplitValidationError("each participant must own at least one item share")

    payer_share_vnd = participant_shares[payer_participant_id]
    receivable_vnd = total_vnd - payer_share_vnd
    if receivable_vnd <= 0:
        raise BillSplitValidationError("bill split must assign a positive share to another participant")
    if payer_share_vnd < 0 or payer_share_vnd + receivable_vnd != total_vnd:
        raise BillSplitValidationError("bill shares do not reconcile to the item total")

    participants_preview = [
        {"participant_id": participant_id, "share_vnd": participant_shares[participant_id]}
        for participant_id in sorted(participants)
    ]
    if sum(int(item["share_vnd"]) for item in participants_preview) != total_vnd:
        raise BillSplitValidationError("participant shares do not reconcile to the bill total")

    return {
        "total_vnd": total_vnd,
        "payer_participant_id": payer_participant_id,
        "payer_share_vnd": payer_share_vnd,
        "receivable_vnd": receivable_vnd,
        "cash_movement_added": False,
        "participants": participants_preview,
        "items": preview_items,
    }
