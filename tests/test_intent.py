import re
from pathlib import Path

import pytest

from nextrend.analytics.intent import (
    DEMAND_LABELS,
    INTENT_LABELS,
    classify,
    load_ruleset,
)
from nextrend.analytics.text import normalize_query
from nextrend.config.settings import ConfigError

RS = load_ruleset(Path("config/intent_rules.toml"))


@pytest.mark.parametrize(
    "q, label",
    [
        # brief cases
        ("ผงมัทฉะ", "unknown"),  # no explicit buying evidence (D28)
        ("ซื้อผงมัทฉะ", "product_purchase"),
        ("ผงมัทฉะราคา", "product_purchase"),
        ("ร้านมัทฉะ", "brand_or_venue"),
        ("ชงมัทฉะ", "product_usage"),
        ("มัทฉะคือ", "information"),
        ("คลิปมัทฉะลาเต้", "media_entertainment"),
        ("มัทฉะลาเต้ v2 37 นาที", "unknown"),  # export-shaped tokens are not media (D27)
        ("มัทฉะสูตรคุณสมมติ", "named_entity_news"),
        ("มัทฉะ", "unknown"),
        # skincare / sunscreen
        ("ครีมกันแดด", "unknown"),
        ("ครีมกันแดด ราคา", "product_purchase"),
        ("ครีมกันแดดลดราคา", "product_purchase"),
        ("วิธีใช้ครีมกันแดด", "product_usage"),
        ("ครีมกันแดดคืออะไร", "information"),
        ("ประโยชน์ของครีมกันแดด", "information"),
        ("ข้อเสียครีมกันแดด", "information"),
        # travel
        ("ที่เที่ยวเชียงใหม่", "unknown"),
        ("จองที่พักเชียงใหม่", "local_service"),
        ("รับทำวีซ่า", "local_service"),
        ("เมนูแนะนำ ที่เที่ยวเชียงใหม่", "product_usage"),
        # local services
        ("ร้านทำเล็บใกล้ฉัน", "local_service"),
        ("ร้านตัดผม", "local_service"),
        ("ร้านนวด", "local_service"),
        ("ช่างซ่อมแอร์", "local_service"),
        ("ล้างรถ near me", "local_service"),
        ("บริการล้างแอร์", "local_service"),
        # electronics
        ("iphone 16 ราคา", "product_purchase"),
        ("หูฟังบลูทูธ ส่งฟรี", "product_purchase"),
        ("โน้ตบุ๊ก shopee", "product_purchase"),
        ("โทรศัพท์ ของแท้", "product_purchase"),
        ("ร้านโทรศัพท์ราคาถูก", "product_purchase"),
        # brand / venue
        ("ร้านเซเว่น", "brand_or_venue"),
        # D28/F1: ร้าน + venue-seeking or shop-noun compounds are never demand
        ("ร้านมัทฉะ แนะนำ", "brand_or_venue"),
        ("ร้าน ชาไข่มุก ทำเล", "brand_or_venue"),
        ("ร้านสะดวกซื้อ", "brand_or_venue"),
        ("ร้านขายยา", "brand_or_venue"),
        ("ร้านขายของชำ", "brand_or_venue"),
        ("ร้านค้า", "brand_or_venue"),
        ("ร้านกาแฟ เปิดกี่โมง", "brand_or_venue"),
        # ... while explicit purchase evidence still wins
        ("ร้านมัทฉะ ราคา", "product_purchase"),
        ("ร้านมัทฉะ shopee", "product_purchase"),
        ("สั่ง ชาไข่มุก จากร้าน", "product_purchase"),
        ("ร้านขายยา ราคา", "product_purchase"),
        ("ซื้อที่ร้านสะดวกซื้อ", "product_purchase"),
        ("ร้านมัทฉะ buy", "product_purchase"),
        ("ร้านสะดวกซื้อ ใกล้ฉัน", "local_service"),
        ("ทำเลทอง", "unknown"),
        ("ร้านกาแฟ", "brand_or_venue"),
        # English
        ("buy running shoes", "product_purchase"),
        ("laptop price", "product_purchase"),
        ("black friday sale", "product_purchase"),
        ("how to make cold brew", "product_usage"),
        ("banana bread recipe", "product_usage"),
        ("what is retinol", "information"),
        ("benefits of creatine", "information"),
        ("plumber near me", "local_service"),
        ("running shoes", "unknown"),
        # media
        ("ซีรีส์ ตอน 5", "media_entertainment"),
        ("drama ep 12", "media_entertainment"),
        ("ไลฟ์สด ขายของ", "media_entertainment"),
        ("tiktok คลิปครีมกันแดด", "media_entertainment"),
        ("tiktok ครีมกันแดด", "unknown"),
        ("ซื้อ tiktok shop", "product_purchase"),
        ("youtube video iphone", "media_entertainment"),
        ("คลิปเต็ม", "media_entertainment"),
        ("full movie", "media_entertainment"),
        ("ผ้าห่มเต็มเตียง", "unknown"),
        ("ราคาไอโฟนเต็ม", "product_purchase"),
        ("รองเท้าขนาด full size ราคา", "product_purchase"),
        ("ขนมถูกใจ", "unknown"),
        ("ราคาทองวันนี้", "information"),
        ("ราคาน้ำมันวันนี้", "information"),
        ("gold price", "information"),
        ("ค่าเงินเดือน", "unknown"),
        ("ค่าเงินเดือนครู", "unknown"),
        ("ค่าเงินบาท", "information"),
        ("ราคาน้ำมันพืช", "product_purchase"),
        ("ราคาน้ำมันหอมระเหย", "product_purchase"),
        ("ราคาหุ้นส่วน", "product_purchase"),
        ("ราคาหุ้นวันนี้", "information"),
        ("ซื้อทอง", "product_purchase"),
        ("ซื้อ ราคาทอง", "product_purchase"),
        ("ราคาไอโฟนวันนี้", "product_purchase"),
        ("ไอโฟนราคาวันนี้ ผ่อน", "product_purchase"),
        ("ครีมกันแดด ราคาวันนี้", "product_purchase"),
        ("ซื้อไอโฟนราคาดอลลาร์", "product_purchase"),
        ("ของถูก", "product_purchase"),
        ("หนังเต็มเรื่อง ดูฟรี", "media_entertainment"),
        ("ซับไทย", "media_entertainment"),
        # named entity (generic patterns only)
        ("คุณสมมติ ครีมกันแดด", "named_entity_news"),
        ("แม่ค้าออนไลน์ ซื้อ", "named_entity_news"),
        ("พี่ทดสอบ คือใคร", "named_entity_news"),
        ("ดราม่า ร้านอาหาร", "named_entity_news"),
        ("ข่าววันนี้", "named_entity_news"),
        ("แฉ", "named_entity_news"),
        ("อาจารย์ทดสอบ วิธีลดน้ำหนัก", "named_entity_news"),
    ],
)
def test_classify(q, label):
    assert classify(normalize_query(q), RS).label == label


def test_confidence_and_rule_id():
    hit = classify("ชงมัทฉะ", RS)
    assert hit.confidence == "rule" and hit.rule_id
    miss = classify("มัทฉะ", RS)
    assert (miss.label, miss.rule_id, miss.confidence) == ("unknown", None, "default")


def test_shop_alone_is_never_purchase():
    assert classify("ร้านมัทฉะ", RS).label != "product_purchase"


def test_demand_labels_exclude_information():
    assert set(DEMAND_LABELS) == {"product_purchase", "product_usage"}


def test_every_rule_label_is_known():
    assert {r.label for r in RS.rules} <= set(INTENT_LABELS)


def test_every_rule_regex_compiles():
    for r in RS.rules:
        re.compile(r.pattern)


def test_version_and_priority_order():
    assert RS.version == "2026-12-r2"
    pri = {r.label: r.priority for r in RS.rules}
    assert (
        pri["named_entity_news"]
        < pri["media_entertainment"]
        < min(pri[x] for x in ("local_service", "brand_or_venue", "product_purchase"))
    )


def _write(tmp_path, body):
    p = tmp_path / "r.toml"
    p.write_text(body, "utf-8")
    return p


def test_invalid_label_raises_config_error(tmp_path):
    p = _write(
        tmp_path,
        'version = "x"\n[[rules]]\nrule_id="a"\nlabel="nope"\npattern="a"\npriority=1\n',
    )
    with pytest.raises(ConfigError):
        load_ruleset(p)


def test_invalid_regex_raises_config_error(tmp_path):
    p = _write(
        tmp_path,
        'version = "x"\n[[rules]]\nrule_id="a"\nlabel="unknown"\npattern="("\npriority=1\n',
    )
    with pytest.raises(ConfigError):
        load_ruleset(p)


def test_missing_file_raises_config_error(tmp_path):
    with pytest.raises(ConfigError):
        load_ruleset(tmp_path / "missing.toml")


def test_effective_version_tracks_content_not_only_version(tmp_path):
    body = 'version = "v"\n[[rules]]\nrule_id = "a"\nlabel = "product_usage"\npriority = 1\npattern = "{p}"\n'
    p1, p2 = tmp_path / "1.toml", tmp_path / "2.toml"
    p1.write_text(body.format(p="x"), "utf-8")
    p2.write_text(body.format(p="y"), "utf-8")
    a, b = load_ruleset(p1), load_ruleset(p2)
    assert a.version == b.version == "v"
    assert a.effective_version != b.effective_version
    assert re.fullmatch(r"v\+[0-9a-f]{8}", a.effective_version)
    assert load_ruleset(p1).effective_version == a.effective_version  # deterministic
