"""Opportunity metrics for the keyword basket: level, momentum, year-on-year, seasonality, status.

All inputs are weekly Google Trends index values on the shared basket scale (anchor mean = 100).
Partial (still-running) weeks are ignored. Pure Python, no I/O, so every rule is unit-tested.

Definitions (shown to users on the dashboard):
- level      mean index of the last 4 complete weeks ("ความนิยมตอนนี้")
- momentum   level vs. the mean of the 12 weeks before that, as a fraction ("มาแรงแค่ไหน")
- yoy        level vs. the same 4 weeks one year earlier
- season     for each calendar month, the average ratio month-mean / year-mean over the full
             years available; the peak month is shown only if its ratio is >= 1.15
- status     hot      level >= median of all keywords and momentum >= -10%
             cooling  level >= median and momentum < -10%
             rising   level <  median and momentum >= +15%
             niche    level <  median and momentum <  +15%
             low_data too little search interest to say anything
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date
from statistics import mean, median

RECENT_WEEKS = 4
BASELINE_WEEKS = 12
SPARK_WEEKS = 52
LOW_DATA_LEVEL = 1.0  # index units; below this in both windows there is nothing to rank
SEASON_PEAK_RATIO = 1.15
HOT_FLOOR = -0.10
RISING_FLOOR = 0.15

STATUS_TH = {
    "hot": "ฮิตอยู่",
    "rising": "กำลังมา",
    "cooling": "เริ่มซา",
    "niche": "ตลาดเงียบ",
    "low_data": "ข้อมูลน้อย",
}
STATUS_HINT = {
    "hot": "คนสนใจเยอะและยังไม่ลดลง: ตลาดใหญ่ แต่คู่แข่งน่าจะเยอะ",
    "rising": "ยังไม่ใหญ่ แต่โตเร็ว: โอกาสเข้าก่อนกระแสพีค",
    "cooling": "เคยฮิตมาก แต่ความสนใจกำลังลดลง: ระวังสต็อกค้าง",
    "niche": "คนสนใจไม่มากและนิ่ง: เหมาะกับคนอยากสวนกระแส/ทำตลาดเฉพาะกลุ่ม",
    "low_data": "คนค้นหาน้อยเกินไปจนสรุปอะไรไม่ได้",
}
MONTH_TH = ("", "ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.",
            "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค.")  # fmt: skip


@dataclass(frozen=True)
class KeywordMeta:
    group_id: str = ""
    group_name: str = ""
    category: str = ""
    category_name: str = ""
    gender: str = "all"
    ages: tuple[str, ...] = ()


@dataclass(frozen=True)
class KeywordStat:
    keyword: str
    meta: KeywordMeta
    level: float
    baseline: float
    momentum: float | None
    yoy: float | None
    season: dict[int, float]
    peak_month: int | None
    status: str
    spark: list[float] = field(default_factory=list)
    last_week: date | None = None

    def season_for(self, month: int) -> float | None:
        return self.season.get(month)


def _complete(series: Iterable[tuple[date, float, bool]]) -> list[tuple[date, float]]:
    return sorted((w, v) for w, v, partial in series if not partial)


def _mean(values: list[float]) -> float:
    return mean(values) if values else 0.0


def change(new: float, old: float) -> float | None:
    """Relative change, or None when the old value is too small to divide by."""
    if old < LOW_DATA_LEVEL / 2:
        return None
    return (new - old) / old


def seasonality(points: list[tuple[date, float]]) -> dict[int, float]:
    """Average month/year ratio per calendar month, using only years with all 12 months."""
    by_year_month: dict[int, dict[int, list[float]]] = defaultdict(lambda: defaultdict(list))
    for w, v in points:
        by_year_month[w.year][w.month].append(v)
    ratios: dict[int, list[float]] = defaultdict(list)
    for months in by_year_month.values():
        if len(months) < 12:
            continue
        month_means = {m: mean(vs) for m, vs in months.items()}
        year_mean = mean(month_means.values())
        if year_mean <= 0:
            continue
        for m, mm in month_means.items():
            ratios[m].append(mm / year_mean)
    return {m: mean(rs) for m, rs in sorted(ratios.items())}


def peak_month(season: Mapping[int, float]) -> int | None:
    if not season:
        return None
    m, ratio = max(season.items(), key=lambda kv: kv[1])
    return m if ratio >= SEASON_PEAK_RATIO else None


def classify(level: float, baseline: float, momentum: float | None, level_median: float) -> str:
    if level < LOW_DATA_LEVEL and baseline < LOW_DATA_LEVEL:
        return "low_data"
    mom = momentum if momentum is not None else 0.0
    if level >= level_median:
        return "hot" if mom >= HOT_FLOOR else "cooling"
    return "rising" if mom >= RISING_FLOOR else "niche"


def compute_stats(
    series: Mapping[str, Iterable[tuple[date, float, bool]]],
    meta: Mapping[str, KeywordMeta] | None = None,
) -> list[KeywordStat]:
    """Metrics for every keyword that has at least RECENT_WEEKS complete weeks."""
    meta = meta or {}
    pre: list[tuple[str, list[tuple[date, float]], float, float]] = []
    for kw, s in series.items():
        pts = _complete(s)
        if len(pts) < RECENT_WEEKS:
            continue
        vals = [v for _, v in pts]
        level = _mean(vals[-RECENT_WEEKS:])
        baseline = _mean(vals[-(RECENT_WEEKS + BASELINE_WEEKS) : -RECENT_WEEKS])
        pre.append((kw, pts, level, baseline))
    if not pre:
        return []
    ranked_levels = [lv for _, _, lv, base in pre if lv >= LOW_DATA_LEVEL or base >= LOW_DATA_LEVEL]
    level_median = median(ranked_levels) if ranked_levels else 0.0
    out: list[KeywordStat] = []
    for kw, pts, level, baseline in pre:
        vals = [v for _, v in pts]
        last = pts[-1][0]
        year_ago = [v for w, v in pts if 0 <= (last - w).days - 364 < RECENT_WEEKS * 7]
        yoy = change(level, _mean(year_ago)) if len(year_ago) >= 2 else None
        momentum = change(level, baseline)
        season = seasonality(pts)
        out.append(
            KeywordStat(
                keyword=kw,
                meta=meta.get(kw, KeywordMeta()),
                level=level,
                baseline=baseline,
                momentum=momentum,
                yoy=yoy,
                season=season,
                peak_month=peak_month(season),
                status=classify(level, baseline, momentum, level_median),
                spark=vals[-SPARK_WEEKS:],
                last_week=last,
            )
        )
    return out


def rank(stats: Iterable[KeywordStat], by: str = "momentum") -> list[KeywordStat]:
    """Order for display. Low-data keywords always go last."""

    def key(s: KeywordStat) -> tuple:
        low = s.status == "low_data"
        if by == "level":
            return (low, -s.level)
        if by == "season":
            return (low, -(s.season.get(_next_month(s.last_week), 0.0)), -s.level)
        mom = s.momentum if s.momentum is not None else float("-inf")
        return (low, -mom, -s.level)

    return sorted(stats, key=key)


def _next_month(d: date | None) -> int:
    if d is None:
        return 1
    return d.month % 12 + 1
