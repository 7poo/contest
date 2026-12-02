"""Vietnamese amount parsing / WER normalization: wrong here means wrong money and wrong scores."""

import csv
from pathlib import Path

import pytest
from fintwin.voice import vi_text as vi

BENCH = Path(__file__).resolve().parents[1] / "evals" / "asr_bench"


def _prompts():
    with open(BENCH / "finance_prompts.csv", encoding="utf-8") as f:
        return list(csv.DictReader(f))


@pytest.mark.parametrize("row", _prompts(), ids=lambda r: r["id"])
def test_reference_prompt_amounts(row):
    assert vi.parse_amounts(row["text"]) == vi.parse_expected(row["expected_vnd"])


@pytest.mark.parametrize(
    ("hyp", "expected"),
    [
        ("tôi mua điện thoại 25 triệu ngay được không", [25_000_000]),
        ("giá 25.500.000 đồng", [25_500_000]),
        ("25 triệu 500 nghìn", [25_500_000]),
        ("mua 2,5 triệu", [2_500_000]),
        ("2 phẩy 5 triệu", [2_500_000]),
        ("tôi chuyển 500k cho mẹ", [500_000]),
        ("15tr", [15_000_000]),
        ("2,500,000 đồng", [2_500_000]),
        ("tôi mua máy 2 5 triệu được không", [vi.AMBIG]),
        ("trả góp 12 tháng ngày 1 tháng 12", []),
        ("năm 2026 tôi tiết kiệm năm mươi triệu", [50_000_000]),
        ("hai mốt triệu", [21_000_000]),
        ("một triệu mốt", [1_100_000]),
        ("MŨ HAI MƯỜI LĂM TRIỆU À KHÔNG HAI PHẨY NĂM TRIỆU", [25_000_000, 2_500_000]),
        ("mười lăm triệu", [15_000_000]),
        ("TÔI CHUYỂN NĂM TRĂM CA CHO MẸ", [500_000]),  # spoken "k"
        ("hôm nay tôi làm hai ca", []),  # work shifts, not money
        ("ba trăm ca một ngày", [300_000]),
        # "lẻ/linh" joining scale groups (found by evals/asr_bench/scenarios.py)
        ("tiền cọc ba mươi triệu lẻ năm trăm nghìn", [30_500_000]),
        ("một tỷ linh hai trăm triệu", [1_200_000_000]),
        ("một triệu lẻ năm nghìn", [1_005_000]),
        ("phí ship một trăm linh năm nghìn", [105_000]),
        ("hai triệu lẻ năm", [2_000_000]),  # no smaller scale after "lẻ": do not guess
    ],
)
def test_hypothesis_formats(hyp, expected):
    assert vi.parse_amounts(hyp) == expected


@pytest.mark.parametrize(
    ("hyp", "missing"),
    [
        ("nạp điện thoại năm trăm", True),  # recognizer dropped the spoken "k"
        ("nạp điện thoại năm trăm cạn", True),  # ... or garbled it
        ("chuyển cho tôi hai trăm", True),
        ("nạp điện thoại năm trăm k", False),
        ("nạp điện thoại năm trăm ca", False),
        ("năm trăm nghìn", False),
        ("hai mươi lăm triệu năm trăm", False),  # tail after a scale
        ("ba mươi triệu lẻ năm trăm nghìn", False),
        ("công ty có ba trăm người", False),  # counted noun
        ("giảm giá năm mươi phần trăm", False),
        ("ngày hai mươi lăm tôi nhận lương", False),  # below 100: dates, ages, shifts
        ("tôi hai mươi lăm tuổi", False),
        ("năm 2026 tôi tiết kiệm năm mươi triệu", False),
        ("", False),
    ],
    ids=lambda v: v if isinstance(v, str) else None,
)
def test_unit_missing(hyp, missing):
    assert vi.unit_missing(hyp) is missing



@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("Giá 25 triệu.", "giá hai mươi lăm triệu"),
        ("hai mươi mốt", "21"),
        ("hai mươi tư", "24"),
        ("hóa đơn", "hoá đơn"),
        ("thủy", "thuỷ"),
        ("quý", "quý"),
        ("2010", "hai nghìn không trăm mười"),
        ("1.050.000", "một triệu không trăm năm mươi nghìn"),
        ("1.000.050", "một triệu không trăm năm mươi"),
        ("105", "một trăm linh năm"),
        ("2,5%", "hai phẩy năm phần trăm"),
        ("một ngàn", "một nghìn"),
    ],
)
def test_wer_normalization_is_symmetric(a, b):
    assert vi.normalize_for_wer(a) == vi.normalize_for_wer(b)


def test_ten_thousands_words():
    assert vi.int_to_words(25_500_000) == "hai mươi năm triệu năm trăm nghìn"
    assert vi.int_to_words(2_000_000_000) == "hai tỷ"
