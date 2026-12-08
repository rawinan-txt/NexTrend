"""Streamlit pages rendered headlessly with AppTest against synthetic and empty data dirs."""

from __future__ import annotations

import html
import re
from pathlib import Path

import pytest
from google.protobuf import text_format

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest

from tests.dashboard_fixtures import KW, KW2, PLAIN_QUERY, PRIVATE_QUERY, build

APP = Path(__file__).resolve().parents[1] / "src" / "nextrend" / "dashboard" / "app.py"
PAGES = {
    "ranking": "views/ranking.py",
    "home": "views/home.py",
    "about": "views/about.py",
    "trend": "views/trend_explorer.py",
    "historical": "views/historical.py",
    "sources": "views/sources.py",
}
FORBIDDEN = (PRIVATE_QUERY, PLAIN_QUERY, PRIVATE_QUERY.replace(" ", ""))


@pytest.fixture
def synthetic(tmp_path, monkeypatch):
    settings = build(tmp_path)
    monkeypatch.setenv("NEXTREND_DATA_DIR", str(settings.data_dir))
    return settings


@pytest.fixture
def empty(tmp_path, monkeypatch):
    d = tmp_path / "empty"
    d.mkdir()
    monkeypatch.setenv("NEXTREND_DATA_DIR", str(d))
    return d


def run(page: str) -> AppTest:
    at = AppTest.from_file(str(APP), default_timeout=60).run()  # opens on the ranking page
    if page != "ranking":
        at.switch_page(PAGES[page]).run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def _walk(node):
    yield node
    for child in getattr(node, "children", {}).values():
        yield from _walk(child)


def _has_value(node) -> bool:
    try:
        return isinstance(node.value, str)
    except Exception:
        return False


def rendered_text(at: AppTest) -> str:
    """Every element's protobuf (markdown, captions, metrics, widgets, charts) plus table values."""
    parts = []
    for node in _walk(at._tree):
        proto = getattr(node, "proto", None)
        if proto is not None and hasattr(proto, "DESCRIPTOR"):
            parts.append(text_format.MessageToString(proto, as_utf8=True))
        for attr in ("value", "label"):
            v = getattr(node, attr, None) if attr != "value" or _has_value(node) else None
            if isinstance(v, str):
                parts.append(html.unescape(v))
    parts += [df.value.to_string() for df in at.dataframe]
    parts += [t.value.to_string() for t in at.table]
    text = "\n".join(parts)
    # also search the displayed form of markdown-escaped values (ui.md), so escaping hides nothing
    return text + "\n" + re.sub(r"\\(.)", r"\1", text)


def headings(at: AppTest) -> list[str]:
    return [h.value for h in (*at.title, *at.subheader)]


def frame(at: AppTest, column: str):
    return next(d.value for d in at.dataframe if column in d.value.columns)


def assert_private(at: AppTest) -> None:
    text = rendered_text(at)
    assert KW in text or "ยังไม่มีข้อมูลคีย์เวิร์ดที่นำเข้า" in text  # the walk sees Thai text
    for q in FORBIDDEN:
        assert q not in text


# ----------------------------------------------------------------------------- empty data dir
@pytest.mark.parametrize("page", [k for k in PAGES if k not in ("ranking", "home", "about")])
def test_every_page_shows_the_empty_state_without_a_database(empty, page):
    at = run(page)
    text = rendered_text(at)
    assert "ยังไม่มีข้อมูลคีย์เวิร์ดที่นำเข้า" in text and str(empty) not in text
    assert "nextrend trends import-timeseries" in text
    assert not at.get("plotly_chart")  # never a placeholder chart
    assert not (empty / "database").exists()  # opening read-only creates nothing


def test_sidebar_brand_without_local_paths(empty):
    at = run("ranking")  # sidebar is built by app.py on the default page
    side = "\n".join(m.value for m in (*at.sidebar.markdown, *at.sidebar.caption))
    assert "NexTrend" in side and "เฉพาะประเทศไทย" in side
    assert str(empty) not in side and ":\\" not in side


# ----------------------------------------------------------------------------- synthetic data
def test_home_with_imports_but_no_live_list(synthetic):
    at = run("home")
    text = rendered_text(at)
    assert "อันดับสิ่งที่กำลังฮิตในไทย" in headings(at)
    assert "ยังไม่มีข้อมูลเทรนด์" in text and str(synthetic.data_dir) not in text
    assert "sha256" not in text and "Timeseries files" not in text
    for q in FORBIDDEN:
        assert q not in text


def test_technical_counts_moved_to_sources(synthetic):
    at = run("sources")
    labels = {m.label: m.value for m in at.metric}
    assert labels["Timeseries files"] == "3" and labels["Related-query files"] == "1"
    assert labels["Tracked keywords"] == "2" and labels["Latest complete week"] == "2025-10-05"
    assert any(e.label == "Technical details" for e in at.expander)


def test_trend_explorer(synthetic):
    at = run("trend")
    assert "แนวโน้มย้อนหลัง" in headings(at)
    text = rendered_text(at)
    assert "ไม่ใช่จำนวนการค้นหา" in text and "ไม่ได้แปลว่าขายดี" in text  # plain Thai first
    assert "(ผลวิเคราะห์ทดลอง)" in text or "ยังมีไม่พอ" in text
    assert "Trend statistics" in text and "not evidence of sales" in text  # expert expander
    assert "Google Trends (manual CSV export)" in text and "sha256" in text
    assert "baseline (median)" in text
    assert at.selectbox[0].options == sorted([KW, KW2])
    assert_private(at)


def test_trend_explorer_downgrades_badge_for_short_series(synthetic):
    at = run("trend")
    at.selectbox[0].select(KW2).run()
    assert not at.exception
    text = rendered_text(at)
    assert "Insufficient data" in text
    assert [o for o in at.selectbox[-1].options] == ["All 6 weeks"]


def test_trend_explorer_period_choices_come_from_period_options(synthetic):
    at = run("trend")
    at.selectbox[0].select(KW).run()
    assert at.selectbox[1].label == "ไฟล์ข้อมูล"  # two exports of KW
    assert at.selectbox[2].options == ["All 30 weeks", "Last 26 weeks", "Last 12 weeks"]
    at.selectbox[2].select("Last 12 weeks").run()
    assert not at.exception
    rows = {r["Measure"]: r["Value"] for r in at.table[0].value.to_dict("records")}
    assert rows["Usable points"] == "12"


def test_historical_stitched_pair_and_swap(synthetic):
    at = run("historical")
    at.selectbox[0].select(KW).run()
    text = rendered_text(at)
    assert "Stitched history on synthetic_a.csv" in text
    assert "(overlap-median-ratio v1)" in text
    assert "values are comparable only after rescaling" in text
    assert "Validated" in text  # historical_stitching badge from the registry
    assert len(at.get("plotly_chart")) == 3  # two small multiples + stitched; never overlaid
    diag = {r["Measure"]: r["Value"] for r in at.table[0].value.to_dict("records")}
    assert diag["Shared periods"] == "20" and diag["Median ratio (reference / other)"] == "0.5000"
    at.toggle[0].set_value(True).run()
    assert not at.exception
    diag = {r["Measure"]: r["Value"] for r in at.table[0].value.to_dict("records")}
    assert diag["Median ratio (reference / other)"] == "2.0000"
    assert "Stitched history on synthetic_b.csv" in rendered_text(at)
    assert_private(at)


def test_historical_single_export_is_insufficient(synthetic):
    at = run("historical")
    at.selectbox[0].select(KW2).run()
    text = rendered_text(at)
    assert "Insufficient data" in text and "at least 8" in text
    assert not at.get("plotly_chart")


def test_sources_page(synthetic):
    at = run("sources")
    hs = set(headings(at))
    assert {"Feature status", "Sources", "Provenance", "Geographic coverage"} <= hs
    assert {"Completeness", "Quality checks", "Validation results", "Known limitations"} <= hs
    text = rendered_text(at)
    assert "No validation report in this data dir" in text
    assert "Deferred" in text and "Live-validated (manual export)" in text
    prov = at.dataframe[1].value
    assert len(prov) == 4 and all(len(s) == 12 for s in prov["sha256 prefix"])
    assert_private(at)


def test_sources_page_shows_validation_report(synthetic):
    (synthetic.data_dir / "live-validation-report.md").write_text(
        "# Report\n\nResult: 1 passed", encoding="utf-8"
    )
    at = run("sources")
    assert any("live-validation-report.md (modified" in e.label for e in at.expander)
    assert "Result: 1 passed" in rendered_text(at)


def test_dashboard_command_is_local_and_untracked():
    from nextrend.cli.main import dashboard_command

    cmd = dashboard_command(8501)
    assert "127.0.0.1" in cmd
    i = cmd.index("--browser.gatherUsageStats")
    assert cmd[i + 1] == "false"
    j = cmd.index("--client.toolbarMode")
    assert cmd[j + 1] == "viewer"  # no Deploy button


def test_icon_font_is_not_overridden_by_the_brand_font():
    from nextrend.dashboard import theme

    assert "stIconMaterial" in theme.css() and "Material Symbols Rounded" in theme.css()


def test_schema_less_database_shows_a_message_not_a_traceback(empty):
    import duckdb

    (empty / "database").mkdir()
    duckdb.connect(str(empty / "database" / "nextrend.duckdb")).close()
    for page in PAGES:
        at = run(page)
        assert "init-db" in rendered_text(at)


def test_malformed_registry_shows_a_message_not_a_traceback(synthetic, tmp_path, monkeypatch):
    from nextrend.dashboard import ui

    bad = tmp_path / "bad.toml"
    bad.write_text("[features.x\nstatus = 1", encoding="utf-8")
    real = ui.load_registry
    monkeypatch.setattr(ui, "load_registry", lambda: real(bad))
    at = run("sources")
    assert "feature status registry could not be loaded" in rendered_text(at)


def test_launcher_hides_error_details_from_the_browser():
    from nextrend.cli.main import dashboard_command

    cmd = dashboard_command(8501)
    assert cmd[cmd.index("--client.showErrorDetails") + 1] == "none"


def test_repo_streamlit_config_pins_safe_defaults():
    import tomllib

    cfg = tomllib.loads((APP.parents[3] / ".streamlit" / "config.toml").read_text("utf-8"))
    assert cfg["server"]["address"] == "127.0.0.1"
    assert cfg["browser"]["gatherUsageStats"] is False
    assert cfg["client"]["toolbarMode"] == "viewer"


def test_markdown_in_data_values_is_neutralised():
    from nextrend.dashboard import ui

    out = ui.md("![x](https://example.com/p.png) *b* ครีม")
    assert "![" not in out and "](" not in out and "ครีม" in out


# ----------------------------------------------------------------------------- trending home page
def _trending_dir(tmp_path, monkeypatch, feeds):
    from datetime import timedelta

    from nextrend.collectors import trending_rss as tr
    from nextrend.storage.db import Database, utcnow
    from tests.test_trending_rss import feed

    d = tmp_path / "live"
    (d / "database").mkdir(parents=True)
    with Database(d / "database" / "nextrend.duckdb") as db:
        db.init_schema()
        start = utcnow() - timedelta(hours=1)
        for i, items in enumerate(feeds):
            payload = feed(*items)
            tr.fetch_trending(
                db,
                get=lambda u, p=payload: (200, p),
                now=lambda i=i: start + timedelta(minutes=15 * i),
            )
    monkeypatch.setenv("NEXTREND_DATA_DIR", str(d))
    return d


def refresh_button(at: AppTest):
    return at.button(key="refresh")


def test_home_without_data_offers_refresh(empty):
    at = run("home")
    assert "อันดับสิ่งที่กำลังฮิตในไทย" in headings(at)
    assert refresh_button(at).label == "อัปเดตตอนนี้" and not refresh_button(at).disabled
    assert "ยังไม่มีข้อมูลเทรนด์" in rendered_text(at)
    assert not (empty / "database").exists()


def rows_text(at: AppTest) -> list[str]:
    return [m.value for m in at.markdown if 'class="nt-row"' in m.value]


def test_home_leaderboard_ranks_by_google_bucket_with_ties(tmp_path, monkeypatch):
    _trending_dir(
        tmp_path,
        monkeypatch,
        [
            [("โรงแรม เชียงใหม่", "2,000+"), ("คุณสมมติ ล่าสุด", "500+")],
            [
                ("ราคาทอง วันนี้", "1000+"),  # feed position 1, lower bucket
                ("โรงแรม เชียงใหม่", "5,000+"),
                ("ทีมเหย้า พบ ทีมเยือน", "1000+"),
                ("คำที่ไม่มีหมวด", ""),
            ],
        ],
    )
    at = run("home")
    assert "อันดับสิ่งที่กำลังฮิตในไทย" in headings(at)
    rows = rows_text(at)
    assert len(rows) == 3  # the topic without a bucket is never ranked
    assert "โรงแรม เชียงใหม่" in rows[0] and 'nt-rank">1<' in rows[0]  # rank by bucket, not feed
    assert "5,000+" in rows[0]
    assert all('nt-rank">2<' in r and "เท่ากัน" in r for r in rows[1:])  # 1000+ tie shares #2
    text = rendered_text(at)
    assert "จัดอันดับตาม: จำนวนการค้นหาโดยประมาณ ในรายการล่าสุดของ Google" in text
    assert "ไม่ใช่จำนวนจริง" in text and "ไม่ใช่ความนิยมทั้งประเทศหรือยอดขาย" in text
    assert "ไม่จัดอันดับ 1 หัวข้อ" in text  # explained in the method expander
    assert "คุณสมมติ" not in text  # person-pattern topic never shown
    cat = at.segmented_control(key="lb-cat")
    assert [o.split(" (")[0] for o in cat.options] == [
        "ทุกหมวด",
        "สินค้า",
        "บริการ",
        "กระแสทั่วไป",
        "ท่องเที่ยว",
    ]
    assert cat.options[0] == "ทุกหมวด (4)"  # counts in the tab labels
    assert "30 วัน" not in at.segmented_control(key="lb-period").options  # needs 4 weeks of data

    at.segmented_control(key="lb-period").set_value("24 ชั่วโมง").run()
    rows = rows_text(at)
    assert len(rows) == 3 and "5,000+" in rows[0]  # peak within the window, never summed
    assert "สูงสุดที่ Google รายงาน ในช่วง 24 ชั่วโมง" in rendered_text(at)
    assert "ซ่อน 1 หัวข้อที่ดูเหมือนชื่อบุคคล" in rendered_text(at)


def test_home_category_tabs_and_honest_coverage(tmp_path, monkeypatch):
    _trending_dir(
        tmp_path,
        monkeypatch,
        [[("โรงแรม เชียงใหม่", "2,000+"), ("ราคาทอง วันนี้", "1000+")]],
    )
    at = run("home")
    at.segmented_control(key="lb-cat").set_value("travel").run()
    rows = rows_text(at)
    assert len(rows) == 1 and "โรงแรม เชียงใหม่" in rows[0]
    assert "หมวดท่องเที่ยวมีเพียง 1 หัวข้อในช่วงนี้" in rendered_text(at)  # fewer than 10
    at.segmented_control(key="lb-cat").set_value("products").run()
    assert not rows_text(at)  # never padded
    text = rendered_text(at)
    assert "ยังไม่มีหัวข้อหมวดสินค้าในช่วงนี้" in text
    at.button(key="goto-trends").click().run()  # offers categories that have topics
    assert len(rows_text(at)) == 1 and "ราคาทอง วันนี้" in rows_text(at)[0]


def test_home_rank_details_dialog(tmp_path, monkeypatch):
    _trending_dir(tmp_path, monkeypatch, [[("ราคาทอง วันนี้", "1000+")], [("ราคาทอง วันนี้", "2,000+")]])
    at = run("home")
    at.button(key="open-0").click().run()
    assert not at.exception
    text = rendered_text(at)
    assert "อันดับ 1" in text and "จัดอันดับจาก" in text and "2,000+ ครั้ง" in text
    assert "พบครั้งแรก / ล่าสุด" in text and "รวม 2 ครั้งที่บันทึกไว้" in text
    assert "แหล่งข้อมูลไม่ได้บอกว่าทำไมหัวข้อนี้ถึงฮิต" in text  # no invented reason
    assert "ไม่มีข้อมูลอายุหรือเพศ" in text


def test_about_page_explains_the_data_in_thai(tmp_path, monkeypatch):
    _trending_dir(tmp_path, monkeypatch, [[("ราคาทอง วันนี้", "1000+")]])
    at = run("about")
    text = rendered_text(at)
    assert "เกี่ยวกับข้อมูล" in headings(at)
    assert "ไม่ใช่จำนวนจริง" in text and "อายุและเพศของผู้ค้นหา" in text


def test_home_refresh_button_is_rate_limited(tmp_path, monkeypatch):
    _trending_dir(tmp_path, monkeypatch, [[("ราคาทอง วันนี้", "200+")]])
    from datetime import timedelta

    import duckdb

    from nextrend.storage.db import utcnow

    path = tmp_path / "live" / "database" / "nextrend.duckdb"
    with duckdb.connect(str(path)) as c:  # pretend the last fetch was just now
        c.execute("UPDATE ingestion_run SET started_at = ?", [utcnow() - timedelta(minutes=2)])
    at = run("home")
    btn = refresh_button(at)
    assert btn.disabled and "นาที" in btn.label


def test_home_on_v3_database_offers_refresh(tmp_path, monkeypatch):
    from nextrend.storage.db import Database

    d = tmp_path / "old"
    (d / "database").mkdir(parents=True)
    with Database(d / "database" / "nextrend.duckdb") as db:
        db.init_schema()
        db.conn.execute("DROP TABLE trending_item")
        db.conn.execute("DROP TABLE trending_snapshot")
        db.conn.execute("DELETE FROM schema_version WHERE version = 4")
        db.conn.execute("INSERT OR IGNORE INTO schema_version VALUES (3, now())")
    monkeypatch.setenv("NEXTREND_DATA_DIR", str(d))
    at = run("home")
    assert refresh_button(at).label == "อัปเดตตอนนี้"
    assert "schema v3" in rendered_text(at)


def test_home_while_database_is_locked_shows_a_message(tmp_path, monkeypatch):
    import duckdb

    d = _trending_dir(tmp_path, monkeypatch, [[("ราคาทอง วันนี้", "200+")]])
    writer = duckdb.connect(str(d / "database" / "nextrend.duckdb"))  # holds the file read-write
    try:
        at = run("home")
        assert "ฐานข้อมูลกำลังถูกใช้งาน" in rendered_text(at)
    finally:
        writer.close()


def test_thai_time_helpers():
    from datetime import datetime

    from nextrend.dashboard import trending_view as tv

    assert tv.bangkok(datetime(2026, 12, 7, 17, 26)) == "8 ธ.ค. 2569 เวลา 00:26 น."  # UTC+7, BE


# ----------------------------------------------------------------------------- ranking (home)
def test_ranking_without_basket_data_shows_how_to_fetch(empty, monkeypatch):
    from nextrend.collectors import basket as bk

    monkeypatch.setattr(bk, "PUBLISHED_DIR", empty / "no-published-snapshot")
    at = run("ranking")
    text = rendered_text(at)
    assert "ช่วงนี้คนไทยสนใจอะไร?" in headings(at)
    assert "ยังไม่มีข้อมูลอันดับ" in text
    assert any("nextrend basket fetch" in c.value for c in at.code)
    assert not (empty / "database").exists()


def test_ranking_with_basket_data(tmp_path, monkeypatch):
    from datetime import date, timedelta

    import duckdb

    from nextrend.collectors import basket as bk
    from nextrend.storage.db import Database

    d = tmp_path / "rk"
    (d / "database").mkdir(parents=True)
    path = d / "database" / "nextrend.duckdb"
    with Database(path) as db:
        db.init_schema()
    b = bk.load_basket()
    terms = [k.text for k in b.keywords if k.text != b.anchor][:4]
    start = date(2023, 1, 1)
    pts = []
    for i in range(160):
        w = start + timedelta(weeks=i)
        pts.append(bk.Point(b.anchor, w, 50, False))
        for j, t in enumerate(terms):
            pts.append(bk.Point(t, w, 10 + j * 10 + (20 if i > 150 and j == 0 else 0), False))
    with duckdb.connect(str(path)) as conn:
        bk.ensure_tables(conn)
        bk.store_batch(conn, basket=b, prop="web", terms=terms, points=pts)
    monkeypatch.setenv("NEXTREND_DATA_DIR", str(d))
    at = run("ranking")
    text = rendered_text(at)
    assert "มาแรงที่สุด" in text and terms[0] in text
    assert at.dataframe, "the ranking table is shown"
