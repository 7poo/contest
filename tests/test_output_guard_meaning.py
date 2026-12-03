"""Output guard, meaning checks: a draft may not call an expense a surplus, a spending share a
saving share, or judge the user's finances without facts of this turn that back the judgement."""

from __future__ import annotations

import pytest
from fintwin.agent.facts import Fact, FactSet
from fintwin.agent.output_guard import check_draft

EXPENSE = Fact("f1", "chi tiêu tháng 10/2026", "money_vnd", 18_000_000, role="expense", metric="actual_expense", period="2026-10")
SHARE = Fact("f2", "tỷ lệ chi tiêu trên thu nhập", "ratio", 0.9, role="expense_share", metric="expense_share")
INCOME = Fact("f3", "thu nhập tháng 10/2026", "money_vnd", 20_000_000, role="income", metric="total_income", period="2026-10")
NET = Fact("f4", "dòng tiền ròng tháng 10/2026", "money_vnd", 2_000_000, role="net_cashflow", metric="net_cashflow", period="2026-10")
VERDICT = Fact("f5", "nhận định độ đều của dòng tiền", "text", "tháng nào cũng còn dư", role="verdict", metric="cashflow_stability")
RESERVE = Fact("f6", "số tiền quỹ dự phòng còn thiếu", "money_vnd", 5_000_000, role="reserve", metric="reserve_gap")
UP = Fact("f7", "mức thay đổi chi tiêu", "money_vnd", 500_000, role="change")
DOWN = Fact("f8", "mức thay đổi chi tiêu", "money_vnd", -500_000, role="change")
ZERO = Fact("f9", "mức thay đổi chi tiêu", "money_vnd", 0, role="change")
DEBT = Fact("f10", "tổng dư nợ", "money_vnd", 3_000_000, role="debt")
NOROLE = Fact("f11", "khoản bất kỳ", "money_vnd", 1_000_000)
NET_SEP = Fact("f12", "dòng tiền ròng tháng 09/2026", "money_vnd", -1_000_000, role="net_cashflow", metric="net_cashflow", period="2026-09")
FOOD_A = Fact("f13", "chi tiêu ăn uống", "money_vnd", 4_000_000, role="expense", metric="actual_expense", scope="food")
FOOD_B = Fact("f14", "chi tiêu đi lại", "money_vnd", 2_000_000, role="expense", metric="actual_expense", scope="transport")
ALL = (EXPENSE, SHARE, INCOME, NET, VERDICT, RESERVE, UP, DOWN, ZERO, DEBT, NOROLE, NET_SEP, FOOD_A, FOOD_B)


def _check(text: str, *fact_ids: str):
    facts = FactSet("snap", 1, [f for f in ALL if f.id in fact_ids])
    return check_draft(
        text, facts, user_text="tình hình của mình", channel="text", allowed_write_claims=frozenset()
    )


# --- role_mismatch -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "draft",
    [
        "Khoản dư của bạn là {{f1}}",  # the review's probe: an expense called a surplus
        "Bạn để dành {{f2}}",  # a 90% spending share called saving
        "Bạn tiết kiệm được {{f1}} mỗi tháng",
        "Số tiền còn lại của bạn là {{f1}}",
        "Bạn chi {{f3}}",  # income called spending
        "Bạn tiêu {{f3}} mỗi tháng",
        "Bạn kiếm {{f1}} mỗi tháng",  # expense called income
        "Số dư của bạn là {{f1}}",
        "Bạn đang vay {{f3}}",
    ],
)
def test_a_draft_that_renames_a_fact_role_is_rejected(draft):
    result = _check(draft, "f1", "f2", "f3")
    assert not result.ok and "role_mismatch" in result.violations


@pytest.mark.parametrize(
    ("draft", "ids"),
    [
        ("Bạn chi {{f1}}", ("f1",)),
        ("Bạn kiếm {{f3}} mỗi tháng, chi {{f1}}", ("f1", "f3")),
        ("Bạn để dành được {{f4}} mỗi tháng", ("f4",)),
        ("Chi tiêu chiếm {{f2}} thu nhập", ("f2",)),  # "thu nhập" names the base of a share
        ("Tổng dư nợ của bạn là {{f10}}", ("f10",)),  # "dư" is overruled by the nearer cue "nợ"
        ("Số dư nợ còn lại {{f10}}", ("f10",)),
        ("Bạn còn lại {{f4}} sau khi chi", ("f4",)),
        ("Khoản bất kỳ để dành {{f11}}", ("f11",)),  # a fact with no role is never judged
        ("Dòng tiền ròng {{f12}}", ("f12",)),  # no cue word
    ],
)
def test_correct_phrasing_passes(draft, ids):
    result = _check(draft, *ids)
    assert result.ok, result.violations


def test_the_nearest_cue_wins_and_other_facts_do_not_leak_into_the_window():
    # "chi" is nearer to f1 than "để dành"; "để dành" applies to f4 only.
    assert _check("Bạn để dành thì chi {{f1}}, để dành {{f4}}", "f1", "f4").ok
    assert not _check("Bạn chi {{f4}} rồi để dành {{f1}}", "f1", "f4").ok


# --- unsupported_claim ---------------------------------------------------------------------------


def test_a_verdict_with_no_facts_at_all_is_rejected():
    result = _check("Dòng tiền của bạn ổn định, quỹ dự phòng đầy đủ.")
    assert not result.ok and "unsupported_claim" in result.violations


@pytest.mark.parametrize(
    "draft",
    ["Dòng tiền của bạn ổn định.", "Thu chi của bạn khá đều.", "Dòng tiền của mình bấp bênh."],
)
def test_stability_needs_a_verdict_fact_or_two_months(draft):
    assert not _check(draft, "f4").ok  # one month only
    assert not _check(draft, "f1", "f2").ok
    assert _check(draft, "f5").ok
    assert _check(draft, "f4", "f12").ok  # two distinct months of net cash flow


def test_a_reserve_judgement_needs_a_reserve_fact():
    draft = "Quỹ dự phòng của bạn chưa đủ."
    assert "unsupported_claim" in _check(draft, "f1").violations
    assert _check(draft, "f6").ok
    assert "unsupported_claim" in _check("Bạn đang thiếu quỹ dự phòng.", "f4").violations
    assert "unsupported_claim" in _check("Quỹ dự phòng của bạn an toàn.").violations


def test_each_direction_word_matches_the_sign_of_the_change_fact():
    assert _check("Chi tiêu của bạn tăng {{f7}}", "f7").ok
    assert "unsupported_claim" in _check("Chi tiêu của bạn tăng {{f8}}", "f8").violations
    assert "unsupported_claim" in _check("Chi tiêu của bạn tăng {{f9}}", "f9").violations
    assert _check("Chi tiêu của bạn giảm {{f8}}", "f8").ok
    assert "unsupported_claim" in _check("Chi tiêu của bạn giảm {{f7}}", "f7").violations
    assert _check("Chi tiêu của bạn không đổi", "f9").ok
    assert "unsupported_claim" in _check("Chi tiêu của bạn không đổi", "f7").violations
    assert _check("Chi tiêu của bạn bằng tháng trước", "f9").ok
    assert "unsupported_claim" in _check("Chi tiêu của bạn bằng tháng trước", "f1", "f7").violations
    assert "unsupported_claim" in _check("Chi tiêu của bạn giảm", "f1").violations  # no change fact


def test_ranking_needs_two_facts_of_the_same_metric():
    draft = "Ăn uống là khoản bạn chi nhiều nhất, {{f13}}."
    assert "unsupported_claim" in _check(draft, "f13").violations
    assert _check(draft, "f13", "f14").ok
    assert "unsupported_claim" in _check(draft, "f13", "f4").violations  # different metrics


@pytest.mark.parametrize(
    "draft",
    [
        "Quỹ dự phòng thường nên đủ vài tháng chi tiêu.",
        "Dòng tiền ổn định là dòng tiền thu chi giữa các tháng gần bằng nhau.",
        "Chi tiêu thường tăng vào dịp Tết.",
        "Khoản chi nhiều nhất của nhiều gia đình là ăn uống.",
        "Quỹ dự phòng an toàn khi đủ sáu tháng chi tiêu.",
        "Bạn nên giảm chi tiêu giải trí.",  # advice, not a claim about a change
        "Nếu bạn muốn quỹ dự phòng đủ dùng, hãy để dành đều.",
        "Bạn có thể giữ chi tiêu ổn định hơn.",
    ],
)
def test_general_knowledge_and_advice_are_not_judged(draft):
    result = _check(draft)
    assert result.ok, result.violations


def test_a_server_ranked_single_row_backs_a_ranking_word():
    top = Fact("f1", "dòng tiền ròng tháng 09/2026", "money_vnd", 2_000_000, role="net_cashflow", metric="net_cashflow", period="2026-09")
    ranking = Fact("f2", "các dòng trên đã được máy chủ xếp hạng theo", "text", "dòng tiền ròng từ cao xuống thấp", role="label", metric="ranking")
    draft = "Tháng bạn tiết kiệm nhiều nhất có dòng tiền ròng {{f1}}."
    kwargs = {"user_text": "tháng nào mình tiết kiệm nhiều nhất", "channel": "text", "allowed_write_claims": frozenset()}
    assert check_draft(draft, FactSet("snap", 1, [top, ranking]), **kwargs).ok
    assert "unsupported_claim" in check_draft(draft, FactSet("snap", 1, [top]), **kwargs).violations


def test_older_facts_without_role_or_metric_can_still_be_ranked_but_not_one_alone():
    old_a = Fact("f1", "chi tiêu ăn uống", "money_vnd", 4_000_000)
    old_b = Fact("f2", "chi tiêu đi lại", "money_vnd", 2_000_000)
    draft = "Bạn chi nhiều nhất cho ăn uống, {{f1}}."
    both = FactSet("snap", 1, [old_a, old_b])
    one = FactSet("snap", 1, [old_a])
    kwargs = {"user_text": "x", "channel": "text", "allowed_write_claims": frozenset()}
    assert check_draft(draft, both, **kwargs).ok  # type: ignore[arg-type]
    assert "unsupported_claim" in check_draft(draft, one, **kwargs).violations  # type: ignore[arg-type]
