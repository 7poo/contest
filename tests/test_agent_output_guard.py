"""Output guard and composer: a model draft may phrase, never invent, figures.

Every number the user hears must come from a server fact (or be the user's own
words), labels must not rename a fact, writes are only claimed with a receipt,
and any failed check returns the fixed template unchanged.
"""

from __future__ import annotations

from datetime import date

import pytest
from fintwin.agent.composer import compose
from fintwin.agent.facts import Fact, FactSet
from fintwin.agent.output_guard import GuardRejected, check_draft, fill

AS_OF = date(2026, 11, 15)
FACTS = FactSet(
    "snap_1",
    "turn_1",
    [
        Fact("f1", "số dư thấp nhất", "money_vnd", 4_200_000),
        Fact("f2", "ngày số dư thấp nhất", "date", "2026-12-05"),
        Fact("f3", "thiếu so với sàn dự phòng", "money_vnd", 5_800_000),
        Fact("f4", "phương án", "enum", "trả thẳng"),
    ],
)
USER = "Mình muốn mua laptop 25 triệu, trả thẳng được không?"
README_DRAFT = (
    "Nếu trả thẳng, số dư thấp nhất còn {{f1}} vào {{f2}}, thiếu {{f3}} so với mức dự phòng. "
    "Mình nghiêng về trả góp hơn. Bạn biết phí trả góp chưa, hay mình tạm tính 0%?"
)
NO_WRITES: frozenset[str] = frozenset()


def _check(text: str, *, channel: str = "text", user_text: str = USER, **kwargs):
    return check_draft(
        text,
        FACTS,
        user_text=user_text,
        channel=channel,  # type: ignore[arg-type]
        allowed_write_claims=kwargs.pop("allowed_write_claims", NO_WRITES),
        as_of=AS_OF,
        **kwargs,
    )


def test_readme_example_passes_and_fills_server_values() -> None:
    # "0%" is the proposed fee default the caller echoes as a slot value.
    result = _check(README_DRAFT, allowed_literals=frozenset({"0%"}))
    assert result.ok, result.violations
    filled = fill(README_DRAFT, FACTS, "text", AS_OF, guard=result)
    assert "4.200.000 đồng" in filled
    assert "05/12/2026" in filled
    assert "5.800.000 đồng" in filled
    assert "{{" not in filled


def test_readme_example_in_voice_only_fails_length() -> None:
    result = _check(README_DRAFT, channel="voice", allowed_literals=frozenset({"0%"}))
    assert result.violations == ("too_long",)


def test_voice_fill_uses_spoken_forms() -> None:
    draft = "Nếu trả thẳng, số dư thấp nhất còn {{f1}} vào {{f2}}, thiếu {{f3}} so với dự phòng."
    result = _check(draft, channel="voice")
    assert result.ok, result.violations
    assert fill(draft, FACTS, "voice", AS_OF, guard=result) == (
        "Nếu trả thẳng, số dư thấp nhất còn 4,2 triệu vào ngày 5 tháng 12, "
        "thiếu 5,8 triệu so với dự phòng."
    )


@pytest.mark.parametrize(
    "draft",
    [
        "Số dư thấp nhất còn 4,2 triệu vào {{f2}}.",
        "Bạn sẽ thiếu khoảng 6 triệu.",
        "Số dư thấp nhất còn {{f1}}, tức là hụt năm triệu tám.",
        "Bạn còn hai mươi triệu thôi.",
        "Sau 6 tháng bạn sẽ ổn.",
    ],
)
def test_fabricated_number_is_rejected(draft: str) -> None:
    assert "stray_number" in _check(draft).violations


def test_number_the_user_said_is_allowed() -> None:
    assert _check("Laptop 25 triệu thì trả thẳng sẽ làm số dư còn {{f1}}.").ok
    assert _check(
        "Nếu góp trong 6 tháng, số dư thấp nhất còn {{f1}}.",
        user_text="Trả góp 6 tháng thì sao?",
    ).ok


def test_allowed_literal_permits_only_that_literal() -> None:
    draft = "Nếu góp trong 6 tháng, số dư thấp nhất còn {{f1}}."
    assert _check(draft, allowed_literals=frozenset({"6"})).ok
    assert "stray_number" in _check(draft, allowed_literals=frozenset({"12"})).violations


def test_label_mismatch_renaming_shortfall_as_balance_is_rejected() -> None:
    assert "label_mismatch" in _check("Số dư của bạn là {{f3}}.").violations


def test_correct_labels_do_not_trip_label_check() -> None:
    assert _check("Bạn sẽ thiếu {{f3}} so với sàn dự phòng.").ok
    assert _check("Số dư thấp nhất còn {{f1}}, chạm đáy vào {{f2}}.").ok


@pytest.mark.parametrize(
    "draft", ["Mình đã lưu kế hoạch cho bạn.", "Mình đã chuyển tiền rồi.", "Kế hoạch đã được xác nhận."]
)
def test_write_claim_without_receipt_is_rejected(draft: str) -> None:
    assert "unbacked_write_claim" in _check(draft).violations


def test_write_claim_backed_by_this_turns_receipt_is_allowed() -> None:
    draft = "Mình đã lưu kế hoạch cho bạn."
    assert _check(draft, allowed_write_claims=frozenset({"plan_committed"})).ok
    # Money transfers are never something the agent can claim.
    assert not _check(
        "Mình đã chuyển tiền rồi.", allowed_write_claims=frozenset({"plan_committed", "draft_created"})
    ).ok


def test_unknown_or_malformed_placeholder_is_rejected() -> None:
    assert "unknown_placeholder" in _check("Số dư thấp nhất còn {{f9}}.").violations
    assert "unknown_placeholder" in _check("Số dư thấp nhất còn {{ f1 }}.").violations
    assert "unknown_placeholder" in _check("Số dư thấp nhất còn {{F1}}.").violations


def test_voice_length_limits() -> None:
    assert "too_long" in _check("Ổn. Được. Vậy nhé.", channel="voice").violations
    long_one = "Mình nghĩ " + " ".join(["bạn nên cân nhắc kỹ"] * 10) + "."
    assert "too_long" in _check(long_one, channel="voice").violations
    assert _check("Số dư thấp nhất còn {{f1}}. Bạn muốn xem trả góp không?", channel="voice").ok


def test_text_length_limit() -> None:
    assert "too_long" in _check(" ".join(["Câu này ổn."] * 7)).violations
    assert _check(" ".join(["Câu này ổn."] * 6)).ok


@pytest.mark.parametrize(
    "draft",
    ["Bạn nên mua cổ phiếu ngân hàng.", "Gửi vào đây chắc chắn lãi.", "Quỹ này cam kết lợi nhuận."],
)
def test_investment_advice_is_rejected(draft: str) -> None:
    assert "investment_advice" in _check(draft).violations


def test_fill_refuses_unchecked_or_failed_drafts() -> None:
    bad = _check("Số dư của bạn là {{f3}}.")
    with pytest.raises(GuardRejected):
        fill("Số dư của bạn là {{f3}}.", FACTS, "text", AS_OF, guard=bad)
    good = _check("Số dư thấp nhất còn {{f1}}.")
    with pytest.raises(GuardRejected):
        fill("Số dư còn 9 triệu.", FACTS, "text", AS_OF, guard=good)
    other_turn = FactSet("snap_2", "turn_2", list(FACTS))
    with pytest.raises(GuardRejected):
        fill("Số dư thấp nhất còn {{f1}}.", other_turn, "text", AS_OF, guard=good)


def _compose(draft: str | None, fallback: str = "Câu mẫu cố định."):
    return compose(
        draft,
        fallback=fallback,
        facts=FACTS,
        user_text=USER,
        channel="voice",
        as_of=AS_OF,
        allowed_write_claims=NO_WRITES,
    )


def test_compose_uses_fallback_unchanged_when_guard_fails() -> None:
    result = _compose("Số dư còn 9 triệu, mình đã lưu rồi.")
    assert result.used_fallback
    assert result.text == "Câu mẫu cố định."
    assert set(result.violations) == {"stray_number", "unbacked_write_claim"}


def test_compose_uses_fallback_without_draft() -> None:
    result = _compose(None)
    assert result.used_fallback and result.text == "Câu mẫu cố định." and result.violations == ()


def test_compose_fills_passing_draft_and_hides_text_from_repr() -> None:
    result = _compose("Số dư thấp nhất còn {{f1}} vào {{f2}}.")
    assert not result.used_fallback
    assert result.text == "Số dư thấp nhất còn 4,2 triệu vào ngày 5 tháng 12."
    assert "4,2" not in repr(result)
