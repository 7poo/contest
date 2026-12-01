import pytest
from voice_call.facts import compact_facts
from voice_call.personas import PERSONAS, classify
from voice_call.prompts import opening_message, system_prompt, user_message
from voice_call.text import SentenceChunker, prenormalize, split_sentences, vnd_words

FACTS = {"month": "2026-10", "income": 20_000_000, "total_spent": 18_000_000,
         "safe_to_spend": 12_000_000, "next_income": {"date": "2026-12-01", "amount": 20_000_000},
         "goals": [{"name": "Emergency fund", "target": 12_000_000, "funded": 2_000_000,
                    "remaining": 10_000_000, "deadline": "2027-08-01"}]}


def test_money_slang_is_spoken_correctly():
    assert prenormalize("Netflix 260k") == "Netflix 260 nghìn"
    assert prenormalize("1.150.000đ") == "1 triệu 150 nghìn đồng"
    assert prenormalize("trả góp 2,25 triệu/tháng") == "trả góp 2 triệu 250 nghìn mỗi tháng"
    assert prenormalize("2 lít") == "200 nghìn"
    assert vnd_words(18_000_000) == "18 triệu"


def test_speech_preserves_exact_vnd_and_full_calendar_dates():
    source = (
        "Ngày 05/12/2026: -9.007.199.254.740.993 đồng. "
        "Tới 2027-01-09 là 2,000001 triệu và phí 0 VND. Kỳ sau 09-02-2027."
    )
    expected = (
        "ngày 5 tháng 12 năm 2026: âm 9007199 tỷ 254 triệu 740 nghìn 993 đồng. "
        "Tới ngày 9 tháng 1 năm 2027 là 2 triệu 1 đồng và phí 0 đồng. "
        "Kỳ sau ngày 9 tháng 2 năm 2027."
    )
    assert prenormalize(source) == expected
    assert prenormalize(expected) == expected
    assert prenormalize("Ngày 05/12/2026, 4 triệu.") == "ngày 5 tháng 12 năm 2026, 4 triệu."


@pytest.mark.parametrize("text", ["25,5 đồng", "2.50.000 đồng", "Ngày 31/02/2026"])
def test_invalid_currency_and_date_are_rejected_before_synthesis(text):
    with pytest.raises(ValueError):
        prenormalize(text)


def test_first_sentence_is_released_early_and_numbers_are_not_split():
    c = SentenceChunker()
    out = list(c.feed("Ôi giời ơi con ơi, tháng này 1.150.000 đồng. Còn nữa"))
    assert out == ["Ôi giời ơi con ơi,"]                   # câu đầu nhả ngay ở dấu phẩy
    assert "1.150.000 đồng." in next(c.flush())           # không cắt giữa số
    assert split_sentences("Một. Hai ba bốn năm sáu bảy tám chín mười mười một.")[0] == "Một."


def test_facts_reach_llm_in_spoken_form_with_vietnamese_keys():
    s = compact_facts(FACTS)
    assert '"tong_chi_thang":"18 triệu"' in s          # LLM không phải tự đọc 18000000
    assert "ngày 1 tháng 12" in s and "quỹ khẩn cấp" in s
    assert "safe_to_spend" not in s and "con_thieu" in s


def test_single_short_system_prompt_per_persona():
    for key, p in PERSONAS.items():
        sp = system_prompt(key, FACTS, do_cay=3)
        assert p.style.split(",")[0].split("(")[0][:10] in sp
        assert len(sp) < 1800, (key, len(sp))          # giữ prompt ngắn để TTFT thấp
        assert p.greeting in opening_message(key)


def test_turn_notes_are_short():
    m = user_message("Thì con kiếm được thì con tiêu", interjected=True, opened_with="Ơ hay!")
    assert m.startswith("Thì con kiếm") and "chen ngang" in m and "Ơ hay!" in m
    assert len(m) < 160


def test_intent_classification_for_fillers():
    assert classify("thôi nói ngắn thôi", False, False) == "stop"
    assert classify("tính sai rồi", False, False) == "push"
    assert classify("con còn tiêu được bao nhiêu", False, False) == "ask"
    assert classify("trà sữa là đầu tư tinh thần", True, False) == "joke"
