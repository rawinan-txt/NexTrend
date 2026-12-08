"""Opportunity metrics: level, momentum, year-on-year, seasonality, status and ranking."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from nextrend.analytics import opportunity as op


def weekly(values, start=date(2022, 1, 2), partial_last=False):
    n = len(values)
    return [
        (start + timedelta(weeks=i), float(v), partial_last and i == n - 1)
        for i, v in enumerate(values)
    ]


def test_level_and_momentum_ignore_partial_week():
    s = weekly([10] * 12 + [20] * 4 + [999], partial_last=True)
    (st,) = op.compute_stats({"x": s})
    assert st.level == pytest.approx(20)
    assert st.baseline == pytest.approx(10)
    assert st.momentum == pytest.approx(1.0)


def test_momentum_is_none_when_baseline_tiny():
    (st,) = op.compute_stats({"x": weekly([0] * 12 + [5] * 4)})
    assert st.momentum is None


def test_status_quadrants():
    series = {
        "hot": weekly([50] * 16),
        "cooling": weekly([80] * 12 + [40] * 4),
        "rising": weekly([2] * 12 + [5] * 4),
        "niche": weekly([3] * 16),
        "dead": weekly([0] * 16),
    }
    got = {s.keyword: s.status for s in op.compute_stats(series)}
    assert got == {"hot": "hot", "cooling": "cooling", "rising": "rising", "niche": "niche",
                   "dead": "low_data"}  # fmt: skip


def test_seasonality_finds_peak_month():
    start = date(2022, 1, 2)
    s = []
    for i in range(52 * 3):
        d = start + timedelta(weeks=i)
        s.append((d, 40.0 if d.month == 4 else 10.0, False))
    (st,) = op.compute_stats({"songkran": s})
    assert st.peak_month == 4
    assert st.season[4] > 2


def test_flat_series_has_no_peak_month():
    (st,) = op.compute_stats({"flat": weekly([10] * 160)})
    assert st.peak_month is None


def test_yoy():
    s = weekly([10] * 52 + [10] * 48 + [20] * 4)
    (st,) = op.compute_stats({"x": s})
    assert st.yoy == pytest.approx(1.0)


def test_rank_orders_and_puts_low_data_last():
    series = {
        "big": weekly([100] * 16),
        "fast": weekly([2] * 12 + [8] * 4),
        "dead": weekly([0] * 16),
    }
    stats = op.compute_stats(series)
    assert [s.keyword for s in op.rank(stats, "momentum")] == ["fast", "big", "dead"]
    assert [s.keyword for s in op.rank(stats, "level")] == ["big", "fast", "dead"]


def test_short_series_skipped_and_meta_attached():
    meta = {"x": op.KeywordMeta(group_name="G", category="products")}
    stats = op.compute_stats({"x": weekly([5] * 8), "short": weekly([5] * 2)}, meta)
    assert [s.keyword for s in stats] == ["x"]
    assert stats[0].meta.group_name == "G"
