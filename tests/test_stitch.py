from datetime import date, timedelta

import pytest

from nextrend.analytics.series import Point
from nextrend.analytics.stitch import METHOD, StitchRefused, stitch

START = date(2023, 1, 1)
SHAPE = [10, 14, 12, 20, 25, 18, 30, 28, 22, 35, 40, 33, 38, 45, 42]


def weekly(values, offset=0, *, step=7, incomplete=()):
    return [
        Point(
            period_start=START + timedelta(days=step * (offset + i)),
            value=v,
            below_one=False,
            incomplete=(offset + i) in incomplete,
        )
        for i, v in enumerate(values)
    ]


def test_method_label():
    assert METHOD == "overlap-median-ratio"


def test_exact_double_scale_recovers_b_over_two():
    a = weekly(SHAPE[:12])  # weeks 0..11; overlap with b is weeks 4..11 (8)
    b = weekly([2 * v for v in SHAPE[4:]], offset=4)  # weeks 4..14, scaled x2
    out = stitch(a, b)
    assert [p.period_start for p in out] == sorted({p.period_start for p in out})
    assert len(out) == 15
    assert [p.value for p in out] == SHAPE


def test_takes_a_values_where_both_exist():
    a = weekly([10, 20, 30, 40, 50, 60, 70, 80, 90, 100])
    b = weekly([21, 39, 62, 81, 99, 122, 141, 160, 181, 199, 220], offset=0)
    out = stitch(a, b)
    assert [p.value for p in out[:10]] == [10, 20, 30, 40, 50, 60, 70, 80, 90, 100]
    assert len(out) == 11
    assert abs(out[10].value - 110) <= 2  # 220 rescaled by median ratio, about 0.5


def test_no_overlap_refused():
    a = weekly(SHAPE[:8])
    b = weekly(SHAPE[:8], offset=20)
    with pytest.raises(StitchRefused) as ei:
        stitch(a, b)
    assert ei.value.reason == "insufficient_overlap"


def test_overlap_below_min_refused_and_min_is_configurable():
    a = weekly(SHAPE[:10])
    b = weekly(SHAPE[5:], offset=5)  # overlap of 5
    with pytest.raises(StitchRefused):
        stitch(a, b)
    assert len(stitch(a, b, min_overlap=5)) == 15


def test_resolution_mismatch_refused():
    a = weekly(SHAPE[:12])  # weekly
    b = [Point(date(2023, 1 + i, 1), v, False, False) for i, v in enumerate(SHAPE[:12])]  # monthly
    with pytest.raises(StitchRefused) as ei:
        stitch(a, b)
    assert ei.value.reason == "resolution_mismatch"


def test_noisy_ratios_refused():
    a = weekly([10, 10, 10, 10, 10, 10, 10, 10, 10, 10])
    b = weekly([10, 30, 10, 40, 10, 50, 10, 30, 10, 40])
    with pytest.raises(StitchRefused) as ei:
        stitch(a, b)
    assert ei.value.reason == "inconsistent_ratio"


def test_zero_points_excluded_from_ratio():
    a = weekly([0, 10, 20, 30, 40, 50, 60, 70, 80, 90])
    b = weekly([0, 20, 40, 60, 80, 100, 120, 140, 160, 180])
    out = stitch(a, b)  # 9 usable overlaps, zero pair ignored
    assert [p.value for p in out] == [0, 10, 20, 30, 40, 50, 60, 70, 80, 90]


def test_incomplete_points_excluded_from_overlap():
    a = weekly(SHAPE[:10], incomplete={9})
    # a's partial last week would give a wildly different ratio; it must not count
    b = weekly([2 * v for v in SHAPE[:9]] + [2000, 2 * SHAPE[10]], offset=0)
    out = stitch(a, b, min_overlap=8)
    assert [p.value for p in out[:9]] == SHAPE[:9]


def test_output_sorted_no_duplicates_from_unsorted_input():
    a = list(reversed(weekly(SHAPE[:12])))
    b = list(reversed(weekly([2 * v for v in SHAPE[4:]], offset=4)))
    out = stitch(a, b)
    dates = [p.period_start for p in out]
    assert dates == sorted(dates)
    assert len(dates) == len(set(dates)) == 15


def test_stitch_refused_is_value_error():
    assert issubclass(StitchRefused, ValueError)
    assert StitchRefused("x").reason == "x"


def test_overlap_evidence_reports_the_numbers_stitch_uses():
    from nextrend.analytics.stitch import overlap_evidence

    a = weekly(SHAPE[:12])
    b = weekly([2 * v for v in SHAPE[4:]], offset=4, incomplete=(11,))
    b[2] = Point(b[2].period_start, 0, False, False)  # week 6: zero is excluded from ratios
    ev = overlap_evidence(a, b)
    assert ev.n_shared_dates == 8  # weeks 4..11
    assert ev.n_skipped_incomplete == 1  # week 11
    assert ev.n_skipped_zero_or_missing == 1  # week 6
    assert ev.n_ratios == 6
    assert ev.first == START + timedelta(weeks=4) and ev.last == START + timedelta(weeks=11)
    assert ev.ratio == 0.5 and ev.ratio_min == 0.5 and ev.ratio_max == 0.5
    assert ev.cv == 0.0
    assert ev.max_cv == 0.25 and ev.min_overlap == 8


def test_overlap_evidence_does_not_change_stitch_decisions():
    from nextrend.analytics.stitch import overlap_evidence

    a = weekly(SHAPE[:12])
    noisy = weekly([v * (1 + (0.6 if i % 2 else -0.4)) for i, v in enumerate(SHAPE[4:])], offset=4)
    ev = overlap_evidence(a, noisy)
    assert ev.cv > 0.25
    with pytest.raises(StitchRefused, match="inconsistent_ratio"):
        stitch(a, noisy)
