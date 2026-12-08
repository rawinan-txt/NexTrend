from datetime import date

import duckdb
import pytest

from nextrend.config.settings import Settings
from nextrend.dashboard import data as dd
from tests.dashboard_fixtures import KW, KW2, PLAIN_QUERY, PRIVATE_QUERY, build


@pytest.fixture
def settings(tmp_path):
    return build(tmp_path)


@pytest.fixture
def db(settings):
    database = dd.open_db(settings)
    yield database
    database.close()


def test_open_db_is_read_only(db):
    with pytest.raises(duckdb.Error):
        db.conn.execute("CREATE TABLE x (i INTEGER)")


def test_open_db_missing_returns_none_and_creates_nothing(tmp_path):
    s = Settings(data_dir=tmp_path / "nothing")
    assert dd.open_db(s) is None
    assert not (tmp_path / "nothing").exists()


def test_list_series_metadata(db):
    rows = dd.list_series(db)
    assert sorted({r.keyword for r in rows}) == sorted([KW, KW2])
    a = next(r for r in rows if r.original_name == "synthetic_a.csv")
    assert (a.geo_code, a.geo_confidence, a.time_resolution) == ("TH", "file_header", "weekly")
    assert a.n_points == 30 and a.period_first == date(2025, 1, 5)
    assert len(a.raw_file_id) == 64 and a.imported_at is not None
    assert dd.keywords(db) == sorted([KW, KW2])


def test_series_view_uses_series_statistics(db):
    a = next(r for r in dd.list_series(db) if r.original_name == "synthetic_a.csv")
    view = dd.series_view(db, a.series_id)
    assert len(view.points) == 30
    assert view.summary.n_points == 30 and view.summary.status == "ok"
    short = next(r for r in dd.list_series(db) if r.keyword == KW2)
    assert dd.series_view(db, short.series_id).summary.status == "insufficient_evidence"


def test_history_view_stitches_same_keyword_pairs_only(db):
    pairs = dd.history_view(db, KW)
    assert len(pairs) == 1
    p = pairs[0]
    assert p.status == "stitched" and p.reason is None
    assert p.evidence.n_ratios == 20 and p.evidence.ratio == pytest.approx(0.5)
    assert p.a.original_name == "synthetic_a.csv"  # first-imported export is the reference scale
    assert len(p.points) == 40
    assert dd.history_view(db, KW2) == []  # a single export: nothing to stitch


def test_stitch_pair_can_swap_reference(db):
    p = dd.history_view(db, KW)[0]
    swapped = dd.stitch_pair(db, p.b.series_id, p.a.series_id)
    assert swapped.evidence.ratio == pytest.approx(2.0)


def test_signals_use_neutral_wording_and_restrict_demand(db):
    rows = dd.signals(db)
    assert {r.keyword for r in rows} == {KW, KW2}
    for r in rows:
        assert "demand" not in r.label.lower() or r.restricted
    assert all(r.caveats for r in rows)
    assert dd.display_signal("demand_rising") == ("Rising interest (demand claim restricted)", True)
    assert dd.display_signal("stable_interest") == ("Stable interest", False)
    assert dd.display_signal("insufficient_evidence") == ("Insufficient data", False)


def test_intent_counts_are_counts_only(db):
    from nextrend.analytics.intent import load_ruleset
    from tests.dashboard_fixtures import RULES

    counts = dd.intent_label_counts(db, KW, load_ruleset(RULES).effective_version)
    assert sum(counts["top"].values()) == 2 and sum(counts["rising"].values()) == 1
    assert dd.intent_label_counts(db, KW2, load_ruleset(RULES).effective_version) == {}


def test_sources_files_and_quality(db):
    src = {s.source_id: s.status for s in dd.sources(db)}
    assert src["google_trends_csv"] == "manual" and src["youtube_data_api_v3"] == "deferred"
    files = dd.raw_files(db)
    assert len(files) == 4 and {f.kind for f in files} == {"timeseries", "related_queries"}
    assert all(f.run_status == "succeeded" for f in files)
    q = dd.quality(db)
    assert q.errors == 0


def test_overview_counts_and_latest_complete_date(db):
    o = dd.overview(db)
    assert o.n_timeseries_files == 3 and o.n_related_files == 1
    assert o.keywords == sorted([KW, KW2])
    assert o.latest_complete_date == date(2025, 10, 5)  # last week of export b
    assert o.n_signals == 3


def test_period_options_only_offer_supported_windows(db):
    a = next(r for r in dd.list_series(db) if r.original_name == "synthetic_a.csv")
    labels = [label for label, _ in dd.period_options(a)]
    assert labels == ["All 30 weeks", "Last 26 weeks", "Last 12 weeks"]
    short = next(r for r in dd.list_series(db) if r.keyword == KW2)
    assert [label for label, _ in dd.period_options(short)] == ["All 6 weeks"]


def test_no_query_text_anywhere_in_dashboard_data(db):
    from nextrend.analytics.intent import load_ruleset
    from tests.dashboard_fixtures import RULES

    rv = load_ruleset(RULES).effective_version
    blobs = [
        dd.overview(db),
        dd.list_series(db),
        dd.signals(db),
        dd.sources(db),
        dd.raw_files(db),
        dd.quality(db),
        dd.history_view(db, KW),
        dd.intent_label_counts(db, KW, rv),
    ]
    blobs += [dd.series_view(db, s.series_id) for s in dd.list_series(db)]
    text = repr(blobs)
    for q in (PRIVATE_QUERY, PLAIN_QUERY, PRIVATE_QUERY.replace(" ", "")):
        assert q not in text


def test_series_view_window_filters_points_and_statistics(db):
    a = next(r for r in dd.list_series(db) if r.original_name == "synthetic_a.csv")
    label, start = dd.period_options(a)[-1]  # last 12 weeks
    view = dd.series_view(db, a.series_id, start=start)
    assert label == "Last 12 weeks"
    assert len(view.points) == 12 and all(p.period_start >= start for p in view.points)
    assert view.summary.n_points == 12
    assert view.info == a  # metadata still describes the whole export


def test_refused_pair_still_reports_overlap_evidence(tmp_path):
    from nextrend.ingestion.google_trends import import_timeseries
    from nextrend.storage.db import Database
    from tests.dashboard_fixtures import _timeline

    settings = Settings(data_dir=tmp_path / "data")
    src = tmp_path / "src"
    src.mkdir()
    start = date(2025, 1, 5)
    a = _timeline(src / "short_a.csv", KW, start, [10 + i for i in range(10)])
    # starts 6 weeks later: only 4 shared weeks (< 8), so stitching must refuse
    b = _timeline(src / "short_b.csv", KW, date(2025, 2, 16), [20 + i for i in range(10)])
    with Database(settings.database_path) as w:
        w.init_schema()
        for f in (a, b):
            assert import_timeseries(w, settings, f, allow_synthetic=True).status == "succeeded"
    ro = dd.open_db(settings)
    try:
        (p,) = dd.history_view(ro, KW)
        assert p.status == "refused" and p.reason == "insufficient_overlap"
        assert p.points == []
        assert p.evidence is not None and p.evidence.n_shared_dates == 4
    finally:
        ro.close()


def test_intent_coverage_counts_labelled_and_unknown():
    assert dd.intent_coverage({"unknown": 3, "information": 1, "product_usage": 2}) == (3, 3)
    assert dd.intent_coverage({}) == (0, 0)


def test_related_export_names_the_file_without_query_text(db):
    exp = dd.related_export(db, KW)
    assert exp is not None
    assert exp.original_name == "synthetic_rel.csv" and len(exp.raw_file_id) == 64
    for q in (PRIVATE_QUERY, PLAIN_QUERY):
        assert q not in repr(exp)
    assert dd.related_export(db, KW2) is None


def test_open_db_rejects_a_database_without_the_nextrend_schema(tmp_path):
    s = Settings(data_dir=tmp_path / "data")
    s.database_path.parent.mkdir(parents=True)
    duckdb.connect(str(s.database_path)).close()  # a DuckDB file with no NexTrend tables
    with pytest.raises(dd.SchemaError, match="init-db"):
        dd.open_db(s)


def test_demand_labels_are_withheld_until_validated():
    mix = {"unknown": 5, "information": 2, "product_purchase": 1, "product_usage": 3}
    shown = dd.shown_mix(mix, demand_validated=False)
    assert "product_purchase" not in shown and "product_usage" not in shown
    assert shown == {"information": 2, dd.WITHHELD: 9}
    assert sum(shown.values()) == sum(mix.values())
    assert dd.shown_mix(mix, demand_validated=True) == mix


def test_monthly_windows_span_whole_months():
    from dataclasses import replace

    from nextrend.dashboard.data import SeriesInfo

    info = SeriesInfo(
        "s", "k", "TH", "file_header", "monthly", "web", "f" * 64, "m.csv", None,
        date(2020, 1, 1), date(2026, 11, 1), 83, 0, 0, 0,
    )  # fmt: skip
    opts = dict(dd.period_options(info))
    assert opts["Last 24 months"] == date(2024, 12, 1)
    assert opts["Last 12 months"] == date(2025, 12, 1)
    assert replace(info, time_resolution="weekly") is not None
