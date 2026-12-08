"""Single-series statistics for Google Trends points (pure functions, no I/O).

Baseline and spikes are relative to the series' own median/MAD; direction comes
from a Mann-Kendall trend test (D30) with the Theil-Sen slope as magnitude.
"""

from __future__ import annotations

import math
import statistics
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

METHOD = "series-stats"
VERSION = "1"

_ALPHA = 0.05
_MAD_SCALE = 1.4826
_BELOW_ONE_VALUE = 0.5


@dataclass(frozen=True)
class Point:
    period_start: date
    value: int | None
    below_one: bool
    incomplete: bool


@dataclass(frozen=True)
class SeriesSummary:
    n_points: int
    baseline: float | None
    latest: int | None
    spikes: tuple[date, ...]
    direction: str  # rising | falling | flat | unknown
    slope_per_period: float | None
    p_value: float | None
    status: str  # ok | insufficient_evidence
    reasons: tuple[str, ...]
    robust_spread: float | None = None  # 1.4826 * MAD of usable values (effect-size gate, D30)


def _mk_s_and_var(values: Sequence[float]) -> tuple[int, float]:
    n = len(values)
    s = 0
    for i in range(n - 1):
        for j in range(i + 1, n):
            diff = values[j] - values[i]
            s += (diff > 0) - (diff < 0)
    tie_term = sum(t * (t - 1) * (2 * t + 5) for t in Counter(values).values() if t > 1)
    return s, (n * (n - 1) * (2 * n + 5) - tie_term) / 18


def _p_from(s: int, var: float) -> float:
    if s == 0 or var <= 0:
        return 1.0
    z = (s - 1) / math.sqrt(var) if s > 0 else (s + 1) / math.sqrt(var)
    return math.erfc(abs(z) / math.sqrt(2))


def mann_kendall(values: Sequence[float]) -> tuple[int, float]:
    """Plain Mann-Kendall: (S, two-sided p), tie-corrected, continuity-corrected."""
    s, var = _mk_s_and_var(values)
    return s, _p_from(s, var)


def _ranks(values: Sequence[float]) -> list[float]:
    order = sorted(range(len(values)), key=values.__getitem__)
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return ranks


def variance_inflation(values: Sequence[float]) -> float:
    """Yue-Wang (2004) n/n*, floored at 1 so the correction never shrinks Var(S).

    Detrend with Theil-Sen, take lag-k autocorrelations of the residual ranks, keep
    lags beyond the 95% bound 1.96/sqrt(n).
    """
    n = len(values)
    if n < 4:
        return 1.0
    slope = theil_sen_slope(values)
    ranks = _ranks([v - slope * i for i, v in enumerate(values)])
    mean = sum(ranks) / n
    denom = sum((r - mean) ** 2 for r in ranks)
    if denom == 0:
        return 1.0
    bound = 1.96 / math.sqrt(n)
    total = 0.0
    for k in range(1, n - 2):
        r_k = sum((ranks[i] - mean) * (ranks[i + k] - mean) for i in range(n - k)) / denom
        if abs(r_k) > bound:
            total += (n - k) * (n - k - 1) * (n - k - 2) * r_k
    return max(1.0, 1 + 2 * total / (n * (n - 1) * (n - 2)))


def mann_kendall_corrected(values: Sequence[float]) -> tuple[int, float]:
    """Mann-Kendall with Yue-Wang serial-correlation variance correction (D30 follow-up)."""
    s, var = _mk_s_and_var(values)
    return s, _p_from(s, var * variance_inflation(values))


def theil_sen_slope(values: Sequence[float]) -> float:
    slopes = [
        (values[j] - values[i]) / (j - i)
        for i in range(len(values) - 1)
        for j in range(i + 1, len(values))
    ]
    return statistics.median(slopes)


def summarize(
    points: Sequence[Point], *, min_points: int = 12, spike_k: float = 3.5
) -> SeriesSummary:
    # One point per period: a complete point beats an incomplete one, else the first seen.
    by_date: dict[date, Point] = {}
    for p in points:
        cur = by_date.get(p.period_start)
        if cur is None or (cur.incomplete and not p.incomplete):
            by_date[p.period_start] = p
    usable = sorted(
        (p for p in by_date.values() if not p.incomplete and (p.value is not None or p.below_one)),
        key=lambda p: p.period_start,
    )
    n = len(usable)
    if n == 0:
        return SeriesSummary(
            0, None, None, (), "unknown", None, None, "insufficient_evidence", ("too_few_points",)
        )

    values = [
        _BELOW_ONE_VALUE if p.below_one or p.value is None else float(p.value) for p in usable
    ]
    last = usable[-1]
    latest = 0 if last.below_one or last.value is None else last.value
    median = statistics.median(values)
    mad = statistics.median(abs(v - median) for v in values)

    spikes: tuple[date, ...] = ()
    if mad > 0:
        scale = _MAD_SCALE * mad
        spikes = tuple(
            p.period_start
            for p, v in zip(usable, values, strict=True)
            if (v - median) / scale >= spike_k
        )

    reasons: list[str] = []
    slope: float | None = None
    p_value: float | None = None
    direction = "unknown"
    significant = False

    if n < min_points:
        reasons.append("too_few_points")
    else:
        s, p_value = mann_kendall_corrected(values)
        slope = theil_sen_slope(values)
        significant = p_value < _ALPHA
        direction = ("rising" if s > 0 else "falling") if significant else "flat"

    zero_like = sum(1 for p in usable if p.below_one or p.value == 0)
    if zero_like * 2 >= n:
        reasons.append("mostly_zero")
    if n >= min_points and mad == 0 and not significant:
        reasons.append("no_variation")

    return SeriesSummary(
        n_points=n,
        baseline=float(median),
        latest=latest,
        spikes=spikes,
        direction=direction,
        slope_per_period=slope,
        p_value=p_value,
        status="insufficient_evidence" if reasons else "ok",
        reasons=tuple(reasons),
        robust_spread=_MAD_SCALE * mad,
    )
