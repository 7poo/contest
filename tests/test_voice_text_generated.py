"""Generated (not hand-picked) amount sentences: guards the parser against fixes that only fit the
examples someone wrote down. The generator (``spoken_vnd.py``) follows Vietnamese reading rules and
shares no code with ``vi_text``; seeds are fixed so a failure is reproducible.
"""

import random

import pytest
from fintwin.voice import vi_text as vi
from spoken_vnd import NON_MONEY, TEMPLATES, money_sentence, say_below_1000

SEEDS = range(8)
PER_SEED = 400


@pytest.mark.parametrize("seed", SEEDS)
def test_generated_amounts_are_recovered_and_not_questioned(seed):
    rng = random.Random(seed)
    wrong, asked = [], []
    for _ in range(PER_SEED):
        text, n = money_sentence(rng)
        if vi.parse_amounts(text) != [n]:
            wrong.append((text, n, vi.parse_amounts(text)))
        if vi.unit_missing(text) or vi.tone_slip_amounts(text):
            asked.append(text)
    assert not wrong, wrong[:5]
    assert not asked, asked[:5]


@pytest.mark.parametrize("seed", SEEDS)
def test_generated_number_without_unit_is_questioned(seed):
    rng = random.Random(1000 + seed)
    for _ in range(100):
        n = rng.randint(100, 999)
        text = rng.choice(TEMPLATES).format(a=say_below_1000(n, rng, inner=False))
        assert vi.unit_missing(text), text


@pytest.mark.parametrize("text", NON_MONEY)
def test_numbers_that_are_not_money(text):
    assert vi.parse_amounts(text) in ([], [vi.AMBIG])  # never a definite amount
    assert not vi.unit_missing(text)


@pytest.mark.parametrize(("text", "expected"), [
    ("ghi lại khoản chi 2.500.000 hôm qua", [2_500_000]),
    ("chuyển 890.000 cho mẹ", [890_000]),
    ("công ty có 2.000 người", []),
    ("năm 2026", []),
])
def test_written_grouped_digits(text, expected):
    assert vi.parse_amounts(text) == expected


@pytest.mark.parametrize(("text", "heard", "alternative"), [
    ("sửa xe hết sáu mươi bà ngàn", [], [63_000]),  # held-out finding: "ba" heard as "bà"
    ("ghi lại khoản chi bốn cụ hôm qua", [], [4_000_000]),  # "củ" heard as "cụ"
    ("nạp sáu trăm cà", [], [600_000]),  # spoken "k" heard as "cà"
    ("biếu bà ba triệu", [3_000_000], []),  # "bà" is a person here: same amount either way
    ("bà cụ cho tôi ba củ", [3_000_000], []),
    ("mua cá ba trăm nghìn", [300_000], []),
])
def test_tone_slip_next_to_a_number_is_offered_not_applied(text, heard, alternative):
    assert vi.parse_amounts(text) == heard  # the main reading is never rewritten
    assert vi.tone_slip_amounts(text) == alternative


def test_tone_slip_never_fires_on_correct_generated_speech():
    rng = random.Random(77)
    hits = [t for t, _ in (money_sentence(rng) for _ in range(3000)) if vi.tone_slip_amounts(t)]
    assert not hits, hits[:5]
