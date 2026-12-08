from datetime import date

import pytest

from nextrend.ingestion.google_trends import (
    SyntheticDataRefused,
    import_related_queries,
    import_timeseries,
)
from tests.conftest import FIXTURES


def _imp(db, settings, name, **kw):
    return import_timeseries(db, settings, FIXTURES / name, allow_synthetic=True, **kw)


def test_weekly_thailand_export_is_imported(db, settings):
    res = _imp(db, settings, "synthetic_multiTimeline_weekly_th.csv")
    assert res.status == "succeeded"
    assert res.inserted == 6
    series = db.conn.execute(
        "SELECT keyword, geo_code, geo_confidence, time_resolution, category_label "
        "FROM google_trends_series ORDER BY keyword"
    ).fetchall()
    assert series == [
        ("sunscreen", "TH", "file_header", "weekly", "All categories"),
        ("ครีมกันแดด", "TH", "file_header", "weekly", "All categories"),
    ]


def test_below_one_is_preserved_not_invented(db, settings):
    _imp(db, settings, "synthetic_multiTimeline_weekly_th.csv")
    row = db.conn.execute(
        "SELECT o.value_index, o.value_raw, o.is_below_one FROM google_trends_observation o "
        "JOIN google_trends_series s USING (series_id) "
        "WHERE s.keyword = 'sunscreen' AND o.period_start = DATE '2025-01-12'"
    ).fetchone()
    assert row == (None, "<1", True)


def test_thai_language_ui_export_is_supported(db, settings):
    res = _imp(db, settings, "synthetic_multiTimeline_monthly_thai_ui.csv")
    assert res.status == "succeeded"
    s = db.conn.execute(
        "SELECT keyword, geo_code, geo_label, time_resolution, period_first, period_last "
        "FROM google_trends_series"
    ).fetchone()
    assert s == ("เที่ยวเชียงใหม่", "TH", "ประเทศไทย", "monthly", date(2024, 11, 1), date(2025, 1, 1))


def test_reimport_same_file_is_idempotent(db, settings):
    first = _imp(db, settings, "synthetic_multiTimeline_weekly_th.csv")
    second = _imp(db, settings, "synthetic_multiTimeline_weekly_th.csv")
    assert first.inserted == 6
    assert second.status == "duplicate"
    assert second.inserted == 0
    assert db.conn.execute("SELECT count(*) FROM google_trends_observation").fetchone()[0] == 6
    assert db.conn.execute("SELECT count(*) FROM raw_file").fetchone()[0] == 1


def test_raw_file_is_preserved_byte_for_byte(db, settings):
    res = _imp(db, settings, "synthetic_multiTimeline_weekly_th.csv")
    stored = db.conn.execute(
        "SELECT stored_path FROM raw_file WHERE raw_file_id = ?", [res.raw_file_id]
    ).fetchone()[0]
    original = (FIXTURES / "synthetic_multiTimeline_weekly_th.csv").read_bytes()
    assert (settings.data_dir / stored).read_bytes() == original


def test_worldwide_export_is_rejected(db, settings):
    res = _imp(db, settings, "synthetic_multiTimeline_worldwide.csv")
    assert res.status == "failed"
    assert any("Thailand" in m for m in res.messages)
    assert db.conn.execute("SELECT count(*) FROM google_trends_observation").fetchone()[0] == 0


def test_missing_geo_requires_explicit_declaration(db, settings):
    res = _imp(db, settings, "synthetic_timeline_no_geo.csv")
    assert res.status == "failed"
    assert any("--geo" in m for m in res.messages)


def test_user_declared_geo_is_marked(db, settings):
    res = _imp(db, settings, "synthetic_timeline_no_geo.csv", geo="TH")
    assert res.status == "succeeded"
    s = db.conn.execute(
        "SELECT geo_code, geo_confidence, time_resolution FROM google_trends_series"
    ).fetchone()
    assert s == ("TH", "user_declared", "daily")


def test_non_thailand_declared_geo_is_rejected(db, settings):
    res = _imp(db, settings, "synthetic_timeline_no_geo.csv", geo="US")
    assert res.status == "failed"


def test_invalid_rows_are_rejected_and_recorded_not_silently_dropped(db, settings):
    res = _imp(db, settings, "synthetic_multiTimeline_bad_values.csv")
    assert res.status == "partial"
    # valid rows: 01-05=45, 01-26=20, 02-09=30
    assert res.inserted == 3
    assert res.rejected == 6  # abc, 150, not-a-date, -3, empty, duplicate 02-09
    checks = {
        r[0]
        for r in db.conn.execute(
            "SELECT check_name FROM data_quality_result WHERE run_id = ?", [res.run_id]
        ).fetchall()
    }
    assert {
        "invalid_numeric",
        "out_of_range",
        "invalid_date",
        "missing_value",
        "duplicate_record",
    } <= checks


def test_unsupported_structure_is_rejected_with_clear_message(db, settings):
    res = _imp(db, settings, "synthetic_unsupported.csv")
    assert res.status == "failed"
    assert any("Unsupported" in m for m in res.messages)
    run = db.conn.execute(
        "SELECT status, error_message FROM ingestion_run WHERE run_id = ?", [res.run_id]
    ).fetchone()
    assert run[0] == "failed" and "Unsupported" in run[1]


def test_synthetic_files_are_refused_by_default(db, settings):
    with pytest.raises(SyntheticDataRefused):
        import_timeseries(db, settings, FIXTURES / "synthetic_multiTimeline_weekly_th.csv")


def test_missing_file_raises_clear_error(db, settings, tmp_path):
    with pytest.raises(FileNotFoundError):
        import_timeseries(db, settings, tmp_path / "nope.csv")


def test_related_queries_top_and_rising(db, settings):
    res = import_related_queries(
        db,
        settings,
        FIXTURES / "synthetic_relatedQueries_th.csv",
        keyword="ครีมกันแดด",
        geo="TH",
        allow_synthetic=True,
    )
    assert res.status == "succeeded"
    rows = db.conn.execute(
        "SELECT list_kind, rank, query, value_raw, value_numeric, is_breakout "
        "FROM google_trends_related_query ORDER BY list_kind DESC, rank"
    ).fetchall()
    assert rows == [
        ("top", 1, "ครีมกันแดด หน้า", "100", 100, False),
        ("top", 2, "ครีมกันแดด ยี่ห้อไหนดี", "64", 64, False),
        ("rising", 1, "ครีมกันแดด สูตรใหม่", "Breakout", None, True),
        ("rising", 2, "กันแดด ทาตัว", "+250%", 250, False),
        ("rising", 3, "กันแดด เด็ก", "+1,200%", 1200, False),
    ]


def test_related_queries_reimport_is_idempotent(db, settings):
    kw = {"keyword": "ครีมกันแดด", "geo": "TH", "allow_synthetic": True}
    import_related_queries(db, settings, FIXTURES / "synthetic_relatedQueries_th.csv", **kw)
    again = import_related_queries(db, settings, FIXTURES / "synthetic_relatedQueries_th.csv", **kw)
    assert again.status == "duplicate"
    assert db.conn.execute("SELECT count(*) FROM google_trends_related_query").fetchone()[0] == 5


def test_related_queries_requires_thailand_geo(db, settings):
    res = import_related_queries(
        db,
        settings,
        FIXTURES / "synthetic_relatedQueries_th.csv",
        keyword="x",
        geo="SG",
        allow_synthetic=True,
    )
    assert res.status == "failed"


# --- regressions from independent review (Agent F) -------------------------------------
def test_non_thailand_label_is_rejected_even_with_province_geo(db, settings):
    res = _imp(db, settings, "synthetic_multiTimeline_worldwide.csv", geo="TH-10")
    assert res.status == "failed"
    assert db.conn.execute("SELECT count(*) FROM google_trends_series").fetchone()[0] == 0


def test_renamed_synthetic_fixture_is_refused_by_content_marker(db, settings, tmp_path):
    renamed = tmp_path / "multiTimeline.csv"
    renamed.write_bytes((FIXTURES / "synthetic_multiTimeline_weekly_th.csv").read_bytes())
    with pytest.raises(SyntheticDataRefused):
        import_timeseries(db, settings, renamed)


def test_related_duplicates_and_malformed_rows_are_recorded(db, settings, tmp_path):
    f = tmp_path / "synthetic_rq_dupes.csv"
    f.write_text("TOP\nquery,value\na,100\na,90\nlonely\n", encoding="utf-8")
    res = import_related_queries(db, settings, f, keyword="k", geo="TH", allow_synthetic=True)
    assert res.inserted == 1
    assert res.rejected == 2
    checks = {
        r[0]
        for r in db.conn.execute(
            "SELECT check_name FROM data_quality_result WHERE run_id = ?", [res.run_id]
        ).fetchall()
    }
    assert {"duplicate_record", "malformed_row"} <= checks


def test_related_file_with_no_valid_rows_fails(db, settings, tmp_path):
    f = tmp_path / "synthetic_rq_bad.csv"
    f.write_text("TOP\nquery,value\na,abc\n", encoding="utf-8")
    res = import_related_queries(db, settings, f, keyword="k", geo="TH", allow_synthetic=True)
    assert res.status == "failed"


def test_unexpected_crash_marks_run_failed(db, settings, monkeypatch):
    import nextrend.ingestion.google_trends as gt

    def boom(*a, **k):
        raise RuntimeError("simulated crash")

    monkeypatch.setattr(gt, "_read_rows", boom)
    with pytest.raises(RuntimeError):
        _imp(db, settings, "synthetic_multiTimeline_weekly_th.csv")
    assert db.conn.execute("SELECT status FROM ingestion_run").fetchone()[0] == "failed"


# --- layouts confirmed from genuine public exports (research, 2026-12-05) ---------------
def test_excel_resaved_preamble_with_trailing_commas(db, settings):
    res = _imp(db, settings, "synthetic_multiTimeline_excel_resaved.csv")
    assert res.status == "succeeded"
    assert db.conn.execute("SELECT category_label FROM google_trends_series").fetchone()[0] == (
        "All categories"
    )


def test_fullwidth_colon_category_line(db, settings):
    res = _imp(db, settings, "synthetic_multiTimeline_fullwidth_colon.csv")
    assert res.status == "succeeded"
    row = db.conn.execute("SELECT category_label, geo_code FROM google_trends_series").fetchone()
    assert row == ("ทุกหมวดหมู่", "TH")


def test_related_header_line_supplies_keyword_geo_and_timeframe(db, settings):
    res = import_related_queries(
        db,
        settings,
        FIXTURES / "synthetic_relatedQueries_with_header_th.csv",
        keyword=None,
        geo=None,
        allow_synthetic=True,
    )
    assert res.status == "succeeded"
    rows = db.conn.execute(
        "SELECT DISTINCT keyword, geo_code, geo_confidence, timeframe_label "
        "FROM google_trends_related_query"
    ).fetchall()
    assert rows == [("มัทฉะ", "TH", "file_header", "1/1/25 - 12/1/25")]


def test_related_header_non_thailand_is_rejected_even_with_geo_flag(db, settings):
    res = import_related_queries(
        db,
        settings,
        FIXTURES / "synthetic_relatedQueries_with_header_us.csv",
        keyword="matcha",
        geo="TH",
        allow_synthetic=True,
    )
    assert res.status == "failed"
    assert any("United States" in m for m in res.messages)


def test_related_header_keyword_conflict_is_rejected(db, settings):
    res = import_related_queries(
        db,
        settings,
        FIXTURES / "synthetic_relatedQueries_with_header_th.csv",
        keyword="something else",
        geo="TH",
        allow_synthetic=True,
    )
    assert res.status == "failed"


def test_related_without_header_still_requires_keyword_and_geo(db, settings):
    res = import_related_queries(
        db,
        settings,
        FIXTURES / "synthetic_relatedQueries_th.csv",
        keyword=None,
        geo=None,
        allow_synthetic=True,
    )
    assert res.status == "failed"


# --- related header edge cases (independent review, 2026-12-05) -------------------------
def _related_file(tmp_path, header_line, name="synthetic_rq.csv"):
    f = tmp_path / name
    f.write_text(f'Category: All categories\n"{header_line}"\n\nTOP\nq1,100\nq2,50\n', "utf-8")
    return f


def _rel(db, settings, f, **kw):
    return import_related_queries(db, settings, f, allow_synthetic=True, **kw)


def test_unparseable_header_never_falls_back_to_geo_flag(db, settings, tmp_path):
    f = _related_file(tmp_path, "kw: (Past 12 months, Georgia (country))")
    res = _rel(db, settings, f, keyword="kw", geo="TH")
    assert res.status == "failed"


def test_long_date_timeframe_with_commas_is_parsed(db, settings, tmp_path):
    f = _related_file(tmp_path, "kw: (Jan 1, 2024 - Dec 31, 2024, Thailand)")
    res = _rel(db, settings, f)
    assert res.status == "succeeded"
    tf = db.conn.execute(
        "SELECT DISTINCT timeframe_label FROM google_trends_related_query"
    ).fetchone()
    assert tf == ("Jan 1, 2024 - Dec 31, 2024",)


def test_past_n_timeframe_is_parsed(db, settings, tmp_path):
    res = _rel(db, settings, _related_file(tmp_path, "kw: (Past 12 months, Thailand)"))
    assert res.status == "succeeded"


def test_location_only_header_is_parsed(db, settings, tmp_path):
    res = _rel(db, settings, _related_file(tmp_path, "kw: (Thailand)"))
    assert res.status == "succeeded"


def test_province_location_is_not_relabelled_as_thailand(db, settings, tmp_path):
    f = _related_file(tmp_path, "kw: (1/1/25 - 12/1/25, Bangkok, Thailand)")
    assert _rel(db, settings, f).status == "failed"


def test_unknown_timeframe_format_fails_safe(db, settings, tmp_path):
    f = _related_file(tmp_path, "kw: (sometime, Thailand)")
    assert _rel(db, settings, f).status == "failed"


# --- found in live validation with a genuine export (2026-12-05) ------------------------
# The real multiTimeline.csv's last week (2026-11-29..12-05) was exported on 2026-12-05,
# so its value was likely partial; Google's CSV does not flag this.
def _copy_with_mtime(tmp_path, name, when):
    import os
    from datetime import UTC, datetime

    dest = tmp_path / name
    dest.write_bytes((FIXTURES / name).read_bytes())
    ts = datetime(*when, tzinfo=UTC).timestamp()
    os.utime(dest, (ts, ts))
    return dest


def _partial_flags(db, run_id):
    return db.conn.execute(
        "SELECT entity_key, severity FROM data_quality_result "
        "WHERE run_id = ? AND check_name = 'possibly_incomplete_period'",
        [run_id],
    ).fetchall()


def test_last_period_still_open_at_export_is_flagged(db, settings, tmp_path):
    # fixture's last week starts 2025-01-19 → ends 2025-01-26; exported mid-week
    f = _copy_with_mtime(tmp_path, "synthetic_multiTimeline_weekly_th.csv", (2025, 1, 22, 10))
    res = import_timeseries(db, settings, f, allow_synthetic=True)
    flags = _partial_flags(db, res.run_id)
    assert len(flags) == 2  # one per keyword series
    assert all(k.endswith("@2025-01-19") and sev == "warning" for k, sev in flags)
    assert res.status == "succeeded"  # a warning, not a rejection; the value is kept


def test_completed_last_period_is_not_flagged(db, settings, tmp_path):
    f = _copy_with_mtime(tmp_path, "synthetic_multiTimeline_weekly_th.csv", (2025, 2, 10, 10))
    res = import_timeseries(db, settings, f, allow_synthetic=True)
    assert _partial_flags(db, res.run_id) == []


def test_monthly_last_period_open_is_flagged(db, settings, tmp_path):
    # last month 2025-01 ends 2025-02-01
    f = _copy_with_mtime(tmp_path, "synthetic_multiTimeline_monthly_thai_ui.csv", (2025, 1, 20, 0))
    res = import_timeseries(db, settings, f, allow_synthetic=True)
    assert [k.split("@")[1] for k, _ in _partial_flags(db, res.run_id)] == ["2025-01-01"]


def test_related_quality_details_never_store_query_text(db, settings, tmp_path):
    f = tmp_path / "synthetic_rq_redact.csv"
    f.write_text("TOP\nquery,value\nลับ-ซ้ำ,100\nลับ-ซ้ำ,90\nลับ-เดี่ยว\nลับ-เลข,abc\n", "utf-8")
    res = import_related_queries(db, settings, f, keyword="k", geo="TH", allow_synthetic=True)
    rows = db.conn.execute(
        "SELECT check_name, message, entity_key FROM data_quality_result WHERE run_id = ?",
        [res.run_id],
    ).fetchall()
    assert {r[0] for r in rows} >= {"duplicate_record", "malformed_row", "invalid_numeric"}
    for r in rows:
        assert "ลับ" not in " ".join(map(str, r))
        assert "row " in r[1]
