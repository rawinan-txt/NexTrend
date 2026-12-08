"""Overlap-anchored stitching of two Google Trends exports (pure, no I/O).

Each export is normalised on its own, so two exports can be joined only through
periods they share. The result is relative to export a's scale. Checking that
keyword/geo/resolution/property metadata match is the caller's job; here we only
refuse when the period spacing differs.
"""

from __future__ import annotations

import itertools
import statistics
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date

from nextrend.analytics.series import Point

METHOD = "overlap-median-ratio"
VERSION = "1"

_MAX_RATIO_CV = 0.25
_MAX_SPACING_DIFF_DAYS = 3  # tolerates 28-31 day months, separates daily/weekly/monthly


class StitchRefused(ValueError):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _by_date(points: Sequence[Point]) -> dict:
    """Index by period; a complete point wins over an incomplete duplicate."""
    out: dict = {}
    for p in points:
        cur = out.get(p.period_start)
        if cur is None or (cur.incomplete and not p.incomplete):
            out[p.period_start] = p
    return out


def _spacing_days(dates: Sequence) -> float | None:
    ordered = sorted(dates)
    if len(ordered) < 2:
        return None
    return statistics.median((b - a).days for a, b in itertools.pairwise(ordered))


@dataclass(frozen=True)
class OverlapEvidence:
    """The numbers behind an overlap-median-ratio decision (b is rescaled by `ratio` onto a)."""

    n_shared_dates: int
    n_skipped_incomplete: int
    n_skipped_zero_or_missing: int
    n_ratios: int
    first: date | None
    last: date | None
    ratio: float | None  # median of a/b over the used weeks
    ratio_min: float | None
    ratio_max: float | None
    cv: float | None  # population stdev / mean of the ratios
    min_overlap: int
    max_cv: float = _MAX_RATIO_CV


def overlap_evidence(
    a: Sequence[Point], b: Sequence[Point], *, min_overlap: int = 8
) -> OverlapEvidence:
    """Compute the overlap statistics `stitch` decides on, without deciding."""
    ia, ib = _by_date(a), _by_date(b)
    shared = sorted(ia.keys() & ib.keys())
    ratios, inc, zero = [], 0, 0
    for d in shared:
        pa, pb = ia[d], ib[d]
        if pa.incomplete or pb.incomplete:
            inc += 1
        elif pa.value is not None and pb.value is not None and pa.value > 0 and pb.value > 0:
            ratios.append(pa.value / pb.value)
        else:
            zero += 1
    mean = statistics.fmean(ratios) if ratios else None
    return OverlapEvidence(
        n_shared_dates=len(shared),
        n_skipped_incomplete=inc,
        n_skipped_zero_or_missing=zero,
        n_ratios=len(ratios),
        first=shared[0] if shared else None,
        last=shared[-1] if shared else None,
        ratio=statistics.median(ratios) if ratios else None,
        ratio_min=min(ratios) if ratios else None,
        ratio_max=max(ratios) if ratios else None,
        cv=statistics.pstdev(ratios) / mean if mean else None,
        min_overlap=min_overlap,
    )


def stitch(a: Sequence[Point], b: Sequence[Point], *, min_overlap: int = 8) -> list[Point]:
    ia, ib = _by_date(a), _by_date(b)

    sa, sb = _spacing_days(list(ia)), _spacing_days(list(ib))
    if sa is not None and sb is not None and abs(sa - sb) > _MAX_SPACING_DIFF_DAYS:
        raise StitchRefused("resolution_mismatch")

    ev = overlap_evidence(a, b, min_overlap=min_overlap)
    if ev.n_ratios < min_overlap or ev.n_ratios == 0:
        raise StitchRefused("insufficient_overlap")
    if ev.cv is not None and ev.cv > _MAX_RATIO_CV:
        raise StitchRefused("inconsistent_ratio")
    ratio = ev.ratio

    out: list[Point] = []
    for d in sorted(ia.keys() | ib.keys()):
        pa, pb = ia.get(d), ib.get(d)
        if pa is not None and not (pa.incomplete and pb is not None and not pb.incomplete):
            out.append(pa)
            continue
        assert pb is not None
        if pb.value is None:
            out.append(pb)
        else:
            out.append(replace(pb, value=round(pb.value * ratio)))
    return out
