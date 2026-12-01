"""vi-VN rendering of server facts: the spoken form never changes the amount."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from fintwin.agent.facts import Fact, FactSet, render
from fintwin.agent.vi_format import format_date, format_ratio, format_vnd


@pytest.mark.parametrize(
    ("amount", "spoken"),
    [
        (25_000_000, "25 triệu"),
        (4_200_000, "4,2 triệu"),
        (25_500_000, "25,5 triệu"),
        (1_200_000_000, "1,2 tỷ"),
        (300_000, "300 nghìn"),
        (1_250_000, "1,25 triệu"),
        (999, "999 đồng"),
        (0, "0 đồng"),
    ],
)
def test_voice_money_uses_short_spoken_units(amount: int, spoken: str) -> None:
    assert format_vnd(amount, channel="voice") == spoken


def test_text_money_uses_thousands_separators() -> None:
    assert format_vnd(25_000_000, channel="text") == "25.000.000 đồng"
    assert format_vnd(-4_200_000, channel="text") == "-4.200.000 đồng"


def test_voice_negative_is_spoken() -> None:
    assert format_vnd(-4_200_000, channel="voice") == "âm 4,2 triệu"


@pytest.mark.parametrize("amount", [4_234_567, 1_000_500_000, 1_001])
def test_voice_never_rounds_an_amount_it_cannot_say_exactly(amount: int) -> None:
    # Falls back to the exact written amount rather than a rounded short form.
    assert format_vnd(amount, channel="voice") == format_vnd(amount, channel="text")


@pytest.mark.parametrize("bad", [True, 4_200_000.0, Decimal(4200000), "4200000"])
def test_money_rejects_non_int(bad: object) -> None:
    with pytest.raises(TypeError):
        format_vnd(bad, channel="text")  # type: ignore[arg-type]


def test_dates() -> None:
    d = date(2026, 12, 5)
    assert format_date(d, channel="text") == "05/12/2026"
    assert format_date(d, channel="voice") == "ngày 5 tháng 12"
    assert format_date(d, channel="voice", as_of=date(2026, 11, 15)) == "ngày 5 tháng 12"
    assert (
        format_date(date(2027, 1, 5), channel="voice", as_of=date(2026, 12, 1))
        == "ngày 5 tháng 1 năm 2027"
    )


def test_ratio() -> None:
    assert format_ratio(0.125) == "12,5%"
    assert format_ratio(Decimal("0.3")) == "30%"
    assert format_ratio(0.125, channel="voice") == "12,5 phần trăm"


def test_fact_validation_rejects_untyped_money_and_bad_ids() -> None:
    with pytest.raises(TypeError):
        Fact("f1", "số dư thấp nhất", "money_vnd", 4_200_000.0)
    with pytest.raises(TypeError):
        Fact("f1", "số dư thấp nhất", "money_vnd", True)
    with pytest.raises(ValueError):
        Fact("x1", "số dư thấp nhất", "money_vnd", 4_200_000)
    with pytest.raises(ValueError):
        FactSet("snap", "t1", [Fact("f1", "a", "count", 1), Fact("f1", "b", "count", 2)])


def test_fact_render_matches_channel() -> None:
    money = Fact("f1", "số dư thấp nhất", "money_vnd", 4_200_000)
    when = Fact("f2", "ngày số dư thấp nhất", "date", "2026-12-05")
    assert render(money, "text") == "4.200.000 đồng"
    assert render(money, "voice") == "4,2 triệu"
    assert render(when, "voice") == "ngày 5 tháng 12"
