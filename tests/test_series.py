import random
from datetime import date, timedelta

import pytest

from nextrend.analytics.series import (
    METHOD,
    VERSION,
    Point,
    mann_kendall,
    mann_kendall_corrected,
    summarize,
    variance_inflation,
)

START = date(2024, 1, 7)


def pts(values, *, below_one=(), incomplete=()):
    out = []
    for i, v in enumerate(values):
        out.append(
            Point(
                period_start=START + timedelta(weeks=i),
                value=None if i in below_one else v,
                below_one=i in below_one,
                incomplete=i in incomplete,
            )
        )
    return out


NOISE = [16, 17, 15, 18, 16, 17, 15, 16, 18, 16, 17, 15, 16, 17, 16, 15, 18, 16, 17]


def test_constants():
    assert METHOD == "series-stats"
    assert VERSION == "1"


def test_mann_kendall_strictly_increasing_12_points():
    s, p = mann_kendall([float(i) for i in range(12)])
    assert s == 66
    assert p < 0.001


def test_mann_kendall_known_small_example():
    # n=5 [1,2,3,4,5]: S=10, Var=50/3*... = 5*4*15/18 = 16.667, z=(10-1)/4.082
    s, p = mann_kendall([1, 2, 3, 4, 5])
    assert s == 10
    assert abs(p - 0.02745) < 5e-4


def test_mann_kendall_ties_reduce_variance_and_s_zero_gives_p_one():
    s, p = mann_kendall([5, 5, 5, 5, 5, 5])
    assert s == 0
    assert p == 1.0
    s2, p2 = mann_kendall([1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6])
    s3, p3 = mann_kendall([1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12])
    assert s2 == 60  # 66 pairs minus 6 tied pairs
    assert 0 < p2 < 0.001
    assert p2 > p3  # ties shrink Var(S) but also S; net effect is slightly weaker
    assert s3 == 66


def test_spike_plus_baseline_is_flat_and_spiked():
    values = [100, *NOISE]
    r = summarize(pts(values))
    assert r.spikes == (START,)
    assert r.baseline == 16
    assert r.direction == "flat"
    assert r.status == "ok"
    assert r.reasons == ()
    assert r.p_value is not None and r.p_value >= 0.05


def test_monotonic_rise_is_rising():
    r = summarize(pts([10 + 5 * i for i in range(11)] + [65]))
    assert r.direction == "rising"
    assert r.slope_per_period is not None and r.slope_per_period > 4
    assert r.p_value is not None and r.p_value < 0.05
    assert r.status == "ok"


def test_monotonic_fall_is_falling():
    r = summarize(pts([100 - 5 * i + (i % 2) for i in range(14)]))
    assert r.direction == "falling"
    assert r.slope_per_period < 0


def test_too_few_points_insufficient_but_reports_n_points():
    r = summarize(pts([10, 12, 11, 13, 12, 14, 13, 15, 14, 16]))
    assert r.status == "insufficient_evidence"
    assert "too_few_points" in r.reasons
    assert r.n_points == 10
    assert r.direction == "unknown"
    assert r.latest == 16


def test_all_zero_is_mostly_zero_and_reports_n_points():
    r = summarize(pts([0] * 20))
    assert r.status == "insufficient_evidence"
    assert "mostly_zero" in r.reasons
    assert r.n_points == 20


def test_mostly_zero_counts_below_one():
    values = [0, 5, 0, 8, 0, 6, 0, 7, 0, 9, 0, 4]
    r = summarize(pts(values, below_one={0, 2, 4, 6}))
    # 4 below_one + 2 zeros... half or more zero-like
    assert "mostly_zero" in r.reasons
    assert r.status == "insufficient_evidence"


def test_below_one_counts_as_half_for_statistics():
    r = summarize(pts([10] * 12, below_one={0, 1, 2, 3, 4, 5}))
    assert r.baseline == 5.25  # median of six 0.5 and six 10
    assert "mostly_zero" in r.reasons
    assert r.n_points == 12


def test_no_variation_flat_series():
    r = summarize(pts([20] * 15))
    assert r.status == "insufficient_evidence"
    assert r.reasons == ("no_variation",)
    assert r.n_points == 15
    assert r.spikes == ()


def test_mad_zero_but_significant_trend_is_not_no_variation():
    # median 10 with majority ties gives MAD 0, yet a late jump is a significant trend
    r = summarize(pts([10] * 9 + [12, 14, 16, 18, 20, 22]))
    assert "no_variation" not in r.reasons
    assert r.direction == "rising"


def test_incomplete_excluded_from_latest_and_count():
    r = summarize(pts([*NOISE, 99], incomplete={len(NOISE)}))
    assert r.latest == NOISE[-1]
    assert r.n_points == len(NOISE)


def test_empty_series():
    r = summarize([])
    assert r.n_points == 0
    assert r.baseline is None
    assert r.latest is None
    assert r.status == "insufficient_evidence"
    assert r.direction == "unknown"


def _ar1(seed, phi=0.8, n=52):
    rng = random.Random(seed)  # noqa: S311 - deterministic test data
    x, out = 0.0, []
    for _ in range(n):
        x = phi * x + rng.gauss(0, 1)
        out.append(x)
    return out


def test_autocorrelated_trendless_series_plain_mk_significant_corrected_not():
    raw = _ar1(3)
    values = [50 + round(10 * x) for x in raw]
    _, plain_p = mann_kendall(values)
    _, corrected_p = mann_kendall_corrected(values)
    assert plain_p < 0.05
    assert corrected_p >= 0.05
    r = summarize(pts(values))
    assert r.direction == "flat"
    assert r.p_value == pytest.approx(corrected_p)


def test_correction_never_shrinks_variance():
    assert variance_inflation([float(i) for i in range(12)]) == 1.0  # zero residuals
    assert variance_inflation(_ar1(3)) > 1.0
    for seed in range(5):
        _, p_plain = mann_kendall(_ar1(seed))
        _, p_corr = mann_kendall_corrected(_ar1(seed))
        assert p_corr >= p_plain


def test_strictly_increasing_still_significant_after_correction():
    _, p = mann_kendall_corrected([float(i) for i in range(12)])
    assert p < 0.001


def _decay_series(rate):
    pat = [19, 21, 20, 22, 18, 20]
    v = [pat[i % 6] for i in range(25)] + [100]
    k = 1
    while len(v) < 52:
        v.append(round(20 + 80 * rate**k + pat[len(v) % 6] - 20))
        k += 1
    return v


@pytest.mark.parametrize("rate", [0.85, 0.93])
def test_decaying_attention_spike_is_not_a_falling_trend(rate):
    values = _decay_series(rate)
    _, plain_p = mann_kendall(values)
    assert plain_p < 0.05  # the uncorrected test would call this a trend
    r = summarize(pts(values))
    assert not (r.status == "ok" and r.direction == "falling" and not r.spikes)
    assert r.direction != "falling"


def test_duplicate_periods_are_deduped():
    base = pts([10 + (i % 5) for i in range(12)])
    r = summarize(base + base)
    assert r.n_points == 12


def test_duplicate_period_prefers_complete_point():
    base = pts([10 + (i % 5) for i in range(12)])
    dup = Point(base[-1].period_start, 999, False, True)
    r = summarize([*base, dup])
    assert r.n_points == 12
    assert r.latest == base[-1].value


def test_robust_spread_is_scaled_mad():
    s = summarize(pts(NOISE))
    import statistics

    med = statistics.median(NOISE)
    mad = statistics.median(abs(v - med) for v in NOISE)
    assert s.robust_spread == pytest.approx(1.4826 * mad)
    assert summarize(pts([5] * 14)).robust_spread == 0
    assert summarize([]).robust_spread is None
