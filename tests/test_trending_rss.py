"""Trending Now RSS collector. Synthetic feeds only, injected through `get` (no network)."""

from datetime import datetime, timedelta

import pytest

from nextrend.analytics.category import classify_topic, load_taxonomy
from nextrend.analytics.intent import load_ruleset
from nextrend.collectors import trending_rss as tr
from nextrend.dashboard import data as dd
from nextrend.storage.db import Database

T0 = datetime(2026, 12, 7, 2, 0)


def feed(*items: tuple[str, str]) -> bytes:
    body = "".join(
        f"<item><title>{t}</title><ht:approx_traffic>{a}</ht:approx_traffic>"
        "<pubDate>Sat, 6 Dec 2026 23:40:00 -0800</pubDate>"
        "<ht:news_item><ht:news_item_title>x</ht:news_item_title>"
        "<ht:news_item_source>Example News</ht:news_item_source></ht:news_item></item>"
        for t, a in items
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?><rss version="2.0" '
        'xmlns:ht="https://trends.google.com/trending/rss"><channel><title>Daily Search Trends'
        f"</title>{body}</channel></rss>"
    ).encode()


A = feed(("ทริปเชียงใหม่ ฤดูหนาว", "2,000+"), ("synthetic match vs example", "500+"))
B = feed(("synthetic match vs example", "1000+"), ("ราคาทอง วันนี้", "200+"))


@pytest.fixture
def db(tmp_path):
    with Database(tmp_path / "t.duckdb") as d:
        d.init_schema()
        yield d


def clock(*times):
    it = iter(times)
    return lambda: next(it)


def test_parse_keeps_published_values():
    items = tr.parse_feed(A)
    assert [i.position for i in items] == [1, 2]
    first = items[0]
    assert first.title == "ทริปเชียงใหม่ ฤดูหนาว" and first.approx_traffic == "2,000+"
    assert first.traffic_floor == 2000 and first.n_news == 1
    assert first.news_sources == ("Example News",)
    assert first.started_at == datetime(2026, 12, 7, 7, 40)  # -0800 converted to UTC


@pytest.mark.parametrize(
    "payload",
    [
        b'<?xml version="1.0"?><!DOCTYPE r [<!ENTITY x "y">]><rss><channel/></rss>',
        b"not xml",
        b'<rss version="2.0"><channel></channel></rss>',
        b"<feed/>",
    ],
)
def test_bad_payloads_are_refused(payload):
    with pytest.raises(tr.FeedError):
        tr.parse_feed(payload)


def test_traffic_floor_never_invents_numbers():
    assert tr.traffic_floor("20000+") == 20000
    assert tr.traffic_floor(None) is None and tr.traffic_floor("many") is None


def test_fetch_stores_snapshot_and_skips_identical_payload(db):
    r1 = tr.fetch_trending(db, get=lambda u: (200, A), now=clock(T0))
    assert r1.status == "stored" and r1.n_items == 2
    r2 = tr.fetch_trending(db, get=lambda u: (200, A), now=clock(T0 + timedelta(minutes=11)))
    assert r2.status == "unchanged"
    assert db.conn.execute("SELECT count(*) FROM trending_snapshot").fetchone()[0] == 1
    assert db.conn.execute("SELECT count(*) FROM raw_api_response").fetchone()[0] == 1


def test_fetch_refuses_within_ten_minutes(db):
    tr.fetch_trending(db, get=lambda u: (200, A), now=clock(T0))
    called = []
    with pytest.raises(tr.TooSoon):
        tr.fetch_trending(
            db, get=lambda u: called.append(u) or (200, B), now=clock(T0 + timedelta(minutes=5))
        )
    assert not called  # no request is made at all


def test_failure_keeps_previous_data(db):
    tr.fetch_trending(db, get=lambda u: (200, A), now=clock(T0))

    def boom(url):
        raise tr.FeedError("Google Trends answered HTTP 503")

    with pytest.raises(tr.FeedError):
        tr.fetch_trending(db, get=boom, now=clock(T0 + timedelta(minutes=20)))
    assert db.conn.execute("SELECT count(*) FROM trending_item").fetchone()[0] == 2
    st = dd.trending_status(db)
    assert st.last_attempt_status == "failed" and "503" in st.last_error
    assert st.last_success == T0


def test_requests_only_the_thailand_feed(db):
    urls = []
    tr.fetch_trending(db, get=lambda u: urls.append(u) or (200, A), now=clock(T0))
    assert urls == ["https://trends.google.com/trending/rss?geo=TH"]


def test_trending_topics_deduplicate_across_snapshots(db):
    tr.fetch_trending(db, get=lambda u: (200, A), now=clock(T0))
    tr.fetch_trending(db, get=lambda u: (200, B), now=clock(T0 + timedelta(minutes=15)))
    latest = dd.trending_topics(db)
    assert [t.title for t in latest] == ["synthetic match vs example", "ราคาทอง วันนี้"]
    window = dd.trending_topics(db, since=T0 - timedelta(hours=1))
    assert len(window) == 3  # the shared topic appears once
    shared = next(t for t in window if t.title.startswith("synthetic"))
    assert shared.times_seen == 2 and shared.approx_traffic == "1000+" and shared.in_latest
    old = next(t for t in window if t.title.startswith("ทริป"))
    assert not old.in_latest
    obs = dd.topic_observations(db, shared.title_norm)
    assert [o.approx_traffic for o in obs] == ["500+", "1000+"]


def test_categories_are_candidates_or_unknown():
    from nextrend.analytics.text import normalize_query
    from nextrend.dashboard.ui import INTENT_RULES

    tax, intent = load_taxonomy(), load_ruleset(INTENT_RULES)

    def cats(t):
        return classify_topic(normalize_query(t), tax, intent)

    assert cats("โรงแรม เชียงใหม่").categories == ("travel",)
    assert cats("ราคาทอง วันนี้").categories == ("trends",)
    assert cats("ลงทะเบียน เงินดิจิทัล").categories == ("services",)
    assert set(cats("ครีมกันแดด ราคา").categories) == {"products"}
    assert cats("คำที่ไม่มีหมวด").categories == ("unknown",)
    assert cats("ทัวร์ญี่ปุ่น จองตั๋ว").categories == ("services", "travel")  # several candidates
    assert cats("คุณสมมติ ล่าสุด").person_flag  # generic honorific pattern, no name list
    vs = classify_topic(normalize_query("ทีมเอ พบ ทีมบี"), tax, intent, title="ทีมเอ พบ ทีมบี")
    assert vs.categories == ("trends",)  # Thai "vs" only as a separate word
    inside = classify_topic(normalize_query("ค้นพบใหม่"), tax, intent, title="ค้นพบใหม่")
    assert inside.categories == ("unknown",)
    assert cats("เลือกตั้งซ่อม").categories == ("trends",)  # by-election, not a repair service
    assert cats("laliga").categories == ("trends",)
