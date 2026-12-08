"""Generic category rules: weak place-name evidence and ambiguous brand words (taxonomy c2)."""

import pytest

from nextrend.analytics.category import classify_topic, load_taxonomy
from nextrend.analytics.text import normalize_query
from nextrend.config.settings import ConfigError

TAX = load_taxonomy()


def cats(title: str) -> tuple[str, ...]:
    return classify_topic(normalize_query(title), TAX, title=title).categories


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("เที่ยว เชียงใหม่", ("travel",)),  # a travel word plus a place
        ("เชียงใหม่", ("travel",)),  # a place alone is still a weak travel candidate
        ("ประจวบ พบ ทีมเยือน", ("trends",)),  # a match: the place is a team, not travel
        ("หวยลาว งวดนี้", ("trends",)),  # lottery, not travel
        ("pixel legends", ("unknown",)),  # "pixel" alone is not a phone
        ("google pixel 10", ("products",)),
        ("weather tomorrow", ("trends",)),
        ("อาซิมา", ("unknown",)),  # "ซิม" inside a word is not a SIM card
        ("ซิมเทพ ราคา", ("services",)),
        ("anime tier list", ("trends",)),
        ("เวิลด์ทัวร์ 2027", ("trends",)),  # a concert tour is not travel
    ],
)
def test_generic_rules(title, expected):
    assert cats(title) == expected


def test_weak_must_be_boolean(tmp_path):
    p = tmp_path / "t.toml"
    p.write_text(
        'version = "x"\n[[rules]]\nrule_id = "a"\ncategory = "travel"\npattern = "x"\n'
        'weak = "yes"\n',
        "utf-8",
    )
    with pytest.raises(ConfigError, match="weak"):
        load_taxonomy(p)
