import pytest

from nextrend.analytics.text import normalize_query


@pytest.mark.parametrize(
    "raw, norm",
    [
        ("มั ท ฉะ", "มัทฉะ"),
        ("มั ท ฉะ ลา เต้", "มัทฉะลาเต้"),
        ("มั ท ฉะ ลา เต้ v2 37 นาที", "มัทฉะลาเต้ v2 37 นาที"),
        ("เมนู อ เม ซอน 2569", "เมนูอเมซอน 2569"),
        ("Matcha  LATTE", "matcha latte"),
        ("มัทฉะ after you", "มัทฉะ after you"),
    ],
)
def test_normalize_query(raw, norm):
    assert normalize_query(raw) == norm


def test_normalize_is_idempotent_and_nfc():
    s = "มั ท ฉะ"
    assert normalize_query(normalize_query(s)) == normalize_query(s)


def test_normalize_strips_edges_and_tabs():
    assert normalize_query("  \tSunscreen\n SPF50  ") == "sunscreen spf50"


@pytest.mark.parametrize("zw", [0x200B, 0x200C, 0x200D, 0xFEFF, 0x2060])
def test_zero_width_characters_are_stripped(zw):
    assert normalize_query(f"คุณ{chr(zw)}สมมติ") == "คุณสมมติ"
    assert normalize_query(f"ma{chr(zw)}tcha") == "matcha"


def test_zero_width_inside_honorific_still_matches_person_pattern():
    from pathlib import Path

    from nextrend.analytics.intent import classify, load_ruleset

    rs = load_ruleset(Path("config/intent_rules.toml"))
    q = "ค" + chr(0x200B) + "ุณสมมติ ครีมกันแดด"
    assert classify(normalize_query(q), rs).label == "named_entity_news"
