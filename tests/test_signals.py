from datetime import date, timedelta

import pytest

from nextrend.analytics.series import Point, SeriesSummary
from nextrend.analytics.signals import (
    derive_signal,
    recent_periods,
    timeframe_matches,
)
from nextrend.analytics.stitch import StitchRefused
from nextrend.analytics.store import latest_related_file, series_points, stitch_series

START = date(2024, 1, 7)
REAL_MIX = {"media_entertainment": 14, "named_entity_news": 10, "product_usage": 1}
DEMAND_MIX = {"product_purchase": 6, "product_usage": 4, "media_entertainment": 2, "unknown": 30}


def summ(**kw):
    base = dict(
        n_points=40,
        baseline=20.0,
        latest=30,
        spikes=(),
        direction="rising",
        slope_per_period=0.5,
        p_value=0.001,
        status="ok",
        reasons=(),
        robust_spread=5.0,
    )
    base.update(kw)
    return SeriesSummary(**base)


def test_real_case_early_spike_with_media_mix_is_attention_spike():
    s = derive_signal(summ(spikes=(START,)), REAL_MIX, {})
    assert s.kind == "attention_spike"


def test_rising_demand_heavy_mix_is_demand_rising():
    assert derive_signal(summ(), DEMAND_MIX, {}).kind == "demand_rising"


def test_demand_share_boundary_is_simple_majority():
    assert derive_signal(summ(), {"product_purchase": 1, "media_entertainment": 1}, {}).kind == (
        "demand_rising"
    )
    assert derive_signal(summ(), {"product_purchase": 1, "media_entertainment": 2}, {}).kind == (
        "attention_spike"
    )


def test_significant_but_tiny_slope_fails_gate_and_is_stable():
    # |0.05| * 40 = 2 < robust_spread 5
    assert derive_signal(summ(slope_per_period=0.05), DEMAND_MIX, {}).kind == "stable_interest"


def test_gate_falls_back_to_one_index_point_when_spread_zero_or_none():
    assert (
        derive_signal(summ(robust_spread=0.0, slope_per_period=0.01), DEMAND_MIX, {}).kind
        == "stable_interest"
    )
    assert (
        derive_signal(summ(robust_spread=None, slope_per_period=0.05), DEMAND_MIX, {}).kind
        == "demand_rising"
    )


def test_insufficient_evidence_wins_over_everything():
    s = derive_signal(
        summ(status="insufficient_evidence", reasons=("too_few_points",), spikes=(START,)),
        DEMAND_MIX,
        {},
        recent_periods=(START,),
    )
    assert s.kind == "insufficient_evidence"


def test_recent_spike_counts_without_trend():
    recent = (START + timedelta(weeks=39),)
    s = derive_signal(
        summ(direction="flat", slope_per_period=None, spikes=recent),
        DEMAND_MIX,
        {},
        recent_periods=recent,
    )
    assert s.kind == "demand_rising"
    old = derive_signal(
        summ(direction="flat", slope_per_period=None, spikes=(START,)),
        DEMAND_MIX,
        {},
        recent_periods=recent,
    )
    assert old.kind == "stable_interest"


def test_no_classified_queries_is_attention_spike_with_caveat():
    s = derive_signal(summ(), {"unknown": 5}, {})
    assert s.kind == "attention_spike"
    assert "no classified related queries; cannot attribute to demand" in s.caveats


def test_gated_falling_is_declining():
    s = derive_signal(summ(direction="falling", slope_per_period=-0.5), DEMAND_MIX, {})
    assert s.kind == "declining_interest"


def test_mandatory_caveats_on_every_kind():
    for sm in (summ(), summ(status="insufficient_evidence", reasons=("too_few_points",))):
        c = derive_signal(sm, DEMAND_MIX, {}).caveats
        assert (
            "Google Trends values are relative indices (0-100 per export), not search volume" in c
        )
        assert "not evidence of sales" in c
        assert "intent labels are rule-based and provisional" in c


def test_evidence_has_numbers_and_counts_only():
    s = derive_signal(summ(), REAL_MIX, {"product_usage": 2}, series_id="S1", file_prefix="abc")
    text = "\n".join(s.evidence)
    assert "S1" in text and "abc" in text and "product_usage=1" in text
    assert "robust_spread" in text and "p_value" in text and "slope" in text


def test_series_points_respects_incomplete_and_below_one(tmp_path):
    from nextrend.storage.db import Database, utcnow

    db = Database(tmp_path / "t.duckdb")
    db.init_schema()
    c = db.conn
    c.execute(
        "INSERT INTO ingestion_run VALUES ('r','google_trends','x',?,NULL,'ok',NULL,0,0,0,NULL)",
        [utcnow()],
    )
    c.execute("INSERT INTO raw_file VALUES ('f','google_trends','a','p',1,'r',?)", [utcnow()])
    c.execute(
        "INSERT INTO google_trends_series VALUES ('s','f','r','k','TH',NULL,'file_header','weekly','web',NULL,?,?,?)",
        [START, START + timedelta(weeks=2), utcnow()],
    )
    for i, (v, raw, b) in enumerate([(10, "10", False), (None, "<1", True), (7, "7", False)]):
        c.execute(
            "INSERT INTO google_trends_observation VALUES ('s',?,?,?,?)",
            [START + timedelta(weeks=i), v, raw, b],
        )
    c.execute(
        "INSERT INTO data_quality_result VALUES ('q','r','google_trends','possibly_incomplete_period','warning','o',?,'m',?)",
        [f"s@{START + timedelta(weeks=2)}", utcnow()],
    )
    pts = series_points(db, "s")
    assert [(p.value, p.below_one, p.incomplete) for p in pts] == [
        (10, False, False),
        (None, True, False),
        (7, False, True),
    ]
    assert isinstance(pts[0], Point)


def _pts(n, **kw):
    return [Point(START + timedelta(weeks=i), 5, False, False) for i in range(n)]


def test_recent_window_sizes():
    assert len(recent_periods(_pts(40))) == 10
    assert recent_periods(_pts(40))[-1] == START + timedelta(weeks=39)
    assert len(recent_periods(_pts(15))) == 4
    assert len(recent_periods(_pts(16))) == 4
    assert len(recent_periods(_pts(20))) == 5


def test_recent_window_excludes_incomplete_last_and_dedupes():
    pts = _pts(20)
    pts[-1] = Point(pts[-1].period_start, 5, False, True)
    w = recent_periods(pts)
    assert START + timedelta(weeks=19) not in w and w[-1] == START + timedelta(weeks=18)


def test_recent_window_dedupes_duplicate_periods():
    # 16 unique weeks + 4 duplicates of weeks 12-15: with dedupe n=16 -> window 4;
    # without dedupe n=20 -> window 5 (and repeated dates).
    weeks = [START + timedelta(weeks=i) for i in range(16)]
    pts = _pts(16) + [Point(d, 6, False, False) for d in weeks[12:]]
    assert recent_periods(pts) == tuple(weeks[12:16])
    # an incomplete duplicate never displaces the complete point of the same period
    pts2 = [
        *_pts(16),
        Point(weeks[15], 9, False, True),
        *[Point(d, 6, False, False) for d in weeks[12:15]],
    ]
    assert recent_periods(pts2) == tuple(weeks[12:16])
    # incomplete first, complete second for the same period: the period still counts once
    pts3 = [Point(weeks[15], 9, False, True), *_pts(16)] + [
        Point(d, 6, False, False) for d in weeks[12:15]
    ]
    assert recent_periods(pts3) == tuple(weeks[12:16])


def test_rule_order_spike_beats_falling():
    recent = (START + timedelta(weeks=39),)
    falling = summ(direction="falling", slope_per_period=-0.5, spikes=recent)
    assert derive_signal(falling, REAL_MIX, {}, recent_periods=recent).kind == "attention_spike"
    assert derive_signal(falling, DEMAND_MIX, {}, recent_periods=recent).kind == "demand_rising"


def test_gate_equality_counts_and_falling_with_zero_spread():
    # |0.125| * 40 == 5.0 == spread
    assert derive_signal(summ(slope_per_period=0.125), DEMAND_MIX, {}).kind == "demand_rising"
    assert derive_signal(summ(slope_per_period=0.12), DEMAND_MIX, {}).kind == "stable_interest"
    zero = summ(direction="falling", slope_per_period=-0.05, robust_spread=0.0)
    assert derive_signal(zero, DEMAND_MIX, {}).kind == "declining_interest"  # 2 >= 1 point
    tiny = summ(direction="falling", slope_per_period=-0.01, robust_spread=0.0)
    assert derive_signal(tiny, DEMAND_MIX, {}).kind == "stable_interest"


def test_historical_spike_dates_in_evidence():
    s = derive_signal(summ(spikes=(START,)), REAL_MIX, {})
    assert f"historical spikes: {START.isoformat()}" in s.evidence
    assert "historical spikes: none" in derive_signal(summ(), REAL_MIX, {}).evidence


def test_timeframe_matches():
    first, last = date(2025, 1, 5), date(2025, 10, 5)
    assert timeframe_matches("2025-01-05 - 2025-10-05", first, last)
    assert not timeframe_matches("2020-01-01 - 2020-06-01", first, last)
    assert not timeframe_matches(None, first, last)
    assert not timeframe_matches("Past 12 months", first, last)
    assert not timeframe_matches("2025-01-05 - 2025-10-05", None, last)
    # unambiguous day > 12: single reading
    assert timeframe_matches("5/1/25 - 25/10/25", first, last)


def test_ambiguous_timeframe_requires_every_reading_to_match():
    # d/m: 5 Jan 2025 - 5 Jan 2026; m/d: 1 May 2025 - 1 May 2026
    may_series = (date(2025, 5, 1), date(2026, 5, 1))
    assert not timeframe_matches("5/1/25 - 5/1/26", *may_series)
    jan_series = (date(2025, 1, 5), date(2026, 1, 5))
    assert not timeframe_matches("5/1/25 - 5/1/26", *jan_series)
    # both readings coincide (same day and month) -> match
    assert timeframe_matches("5/5/25 - 5/5/26", date(2025, 5, 5), date(2026, 5, 5))


def test_thai_buddhist_era_timeframe_is_day_first():
    # Thai-UI exports write "d/m/yy" with Buddhist Era years: 68 = BE 2568 = CE 2025.
    dec_series = (date(2025, 11, 30), date(2026, 12, 6))
    assert timeframe_matches("6/12/68 - 6/12/69", *dec_series)
    # Thai locale is day-first, so the month-first reading (June) is not considered
    assert not timeframe_matches("6/12/68 - 6/12/69", date(2025, 6, 12), date(2026, 6, 12))
    # four-digit BE years
    assert timeframe_matches("6/12/2568 - 6/12/2569", *dec_series)
    # a Gregorian two-digit label is unchanged (still ambiguous -> no match unless both agree)
    assert not timeframe_matches("6/12/25 - 6/12/26", *dec_series)


def test_buddhist_era_two_digit_boundary_and_reversed_range():
    from nextrend.analytics.signals import _ce_year, _timeframe_range

    assert _ce_year("49") == (2049, False)
    assert _ce_year("50") == (2007, True)  # BE 2550
    # end before start (CE 2049 then BE 2550 = 2007) is rejected, so no reading -> caveat kept
    assert _timeframe_range("6/12/49 - 6/12/50") == []


def _db(tmp_path):
    from nextrend.storage.db import Database

    db = Database(tmp_path / "t.duckdb")
    db.init_schema()
    return db


def test_stitch_series_unknown_series(tmp_path):
    db = _db(tmp_path)
    with pytest.raises(StitchRefused) as e:
        stitch_series(db, "nope", "nada")
    assert e.value.reason == "unknown_series"


def test_latest_related_file_is_deterministic(tmp_path):
    from datetime import datetime

    db = _db(tmp_path)
    c = db.conn
    now = datetime(2025, 1, 1)
    c.execute(
        "INSERT INTO ingestion_run VALUES ('r','google_trends','x',?,NULL,'ok',NULL,0,0,0,NULL)",
        [now],
    )
    for rid in ("fa", "fb", "fc", "fd"):
        c.execute("INSERT INTO raw_file VALUES (?,'google_trends','a','p',1,'r',?)", [rid, now])

    def rel(rid, at, tf):
        c.execute(
            "INSERT INTO google_trends_related_query VALUES (?,'r','k','TH','file_header','top',1,?,'1','1',false,?,?)",
            [rid, f"q-{rid}", at, tf],
        )

    rel("fa", datetime(2025, 1, 1), "tfa")
    rel("fb", datetime(2025, 2, 1), "tfb")
    assert latest_related_file(db, "k", "TH") == ("fb", "tfb")
    # tie on imported_at: the higher id is inserted first, only the tie-break can pick "fc"-vs-"fd" order
    rel("fd", datetime(2025, 3, 1), "tfd")
    rel("fc", datetime(2025, 3, 1), "tfc")
    assert latest_related_file(db, "k", "TH") == ("fc", "tfc")
    assert latest_related_file(db, "k", "US") is None


def test_latest_related_file_tie_break_is_lowest_raw_file_id(tmp_path):
    """Many files tied on imported_at, inserted highest id first: without an explicit
    tie-break DuckDB's group order is arbitrary (observed: not the lowest id)."""
    from datetime import datetime

    db = _db(tmp_path)
    c = db.conn
    now = datetime(2025, 1, 1)
    c.execute(
        "INSERT INTO ingestion_run VALUES ('r','google_trends','x',?,NULL,'ok',NULL,0,0,0,NULL)",
        [now],
    )
    for i in reversed(range(300)):
        rid = f"f{i:03d}"
        c.execute("INSERT INTO raw_file VALUES (?,'google_trends','a','p',1,'r',?)", [rid, now])
        for q in range(3):
            c.execute(
                "INSERT INTO google_trends_related_query VALUES (?,'r','k','TH','file_header','top',?,?,'1','1',false,?,'tf')",
                [rid, q + 1, f"q{q}", now],
            )
    assert latest_related_file(db, "k", "TH") == ("f000", "tf")
