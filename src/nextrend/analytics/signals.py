"""Product trend signals: separate genuine product demand from viral attention.

Pure decision rule (``derive_signal``) plus the orchestration that summarises every stored
series and persists one signal per series per (series method version, ruleset version).

Privacy (D29): evidence and caveats contain ids, numbers and intent-label counts only; no
related-query text is ever read into a signal.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta

from nextrend.analytics import series as series_mod
from nextrend.analytics import store
from nextrend.analytics.intent import DEMAND_LABELS, Ruleset
from nextrend.analytics.series import Point, SeriesSummary, summarize
from nextrend.storage.db import Database, utcnow

METHOD = "product-signals"
VERSION = "1"
SERIES_METHOD_VERSION = f"{series_mod.METHOD} v{series_mod.VERSION} / {METHOD} v{VERSION}"

# Simple-majority rule: demand_rising needs at least half of the classified rising queries
# (unknown excluded) to be product demand.
DEMAND_SHARE_MIN = 0.5

KINDS = (
    "demand_rising",
    "attention_spike",
    "stable_interest",
    "declining_interest",
    "insufficient_evidence",
)

CAVEATS = (
    "Google Trends values are relative indices (0-100 per export), not search volume",
    "not evidence of sales",
    "intent labels are rule-based and provisional",
)
CAVEAT_NO_LABELS = "no classified related queries; cannot attribute to demand"
CAVEAT_TIMEFRAME = "related queries cover a different timeframe"


@dataclass(frozen=True)
class Signal:
    keyword: str
    geo_code: str
    kind: str
    evidence: tuple[str, ...]
    caveats: tuple[str, ...]


def recent_window_size(n_points: int) -> int:
    return max(4, n_points // 4)


def recent_periods(points: Sequence[Point]) -> tuple[date, ...]:
    """Periods of the last max(4, n // 4) usable points (same usability rule as summarize)."""
    by_date: dict[date, Point] = {}
    for p in points:
        cur = by_date.get(p.period_start)
        if cur is None or (cur.incomplete and not p.incomplete):
            by_date[p.period_start] = p
    usable = sorted(
        p.period_start
        for p in by_date.values()
        if not p.incomplete and (p.value is not None or p.below_one)
    )
    return tuple(usable[-recent_window_size(len(usable)) :])


def demand_share(mix: dict[str, int]) -> float | None:
    known = {k: v for k, v in mix.items() if k != "unknown"}
    total = sum(known.values())
    if total == 0:
        return None
    return sum(v for k, v in known.items() if k in DEMAND_LABELS) / total


def _gated_direction(summary: SeriesSummary) -> str | None:
    """'rising'/'falling' only when the change across the window exceeds the series' own spread."""
    if summary.direction not in ("rising", "falling") or summary.slope_per_period is None:
        return None
    change = abs(summary.slope_per_period) * summary.n_points
    spread = summary.robust_spread
    threshold = spread if spread else 1.0
    return summary.direction if change >= threshold else None


def _fmt_mix(mix: dict[str, int]) -> str:
    return ", ".join(f"{k}={v}" for k, v in sorted(mix.items())) or "none"


def _num(x: float | None, digits: int = 3) -> str:
    return "n/a" if x is None else f"{x:.{digits}f}"


def derive_signal(
    summary: SeriesSummary,
    rising_mix: dict[str, int],
    top_mix: dict[str, int],
    *,
    recent_periods: Sequence[date] = (),
    keyword: str = "",
    geo_code: str = "",
    series_id: str = "",
    file_prefix: str = "",
    related_prefix: str = "",
    related_timeframe: str | None = None,
    extra_caveats: Sequence[str] = (),
) -> Signal:
    """Ordered decision rule (see module docstring); ``top_mix`` is reported only."""
    caveats = list(CAVEATS)
    share = demand_share(rising_mix)
    gated = _gated_direction(summary)
    recent_spike = bool(set(summary.spikes) & set(recent_periods))

    if summary.status != "ok":
        kind = "insufficient_evidence"
    elif recent_spike or gated == "rising":
        if share is not None and share >= DEMAND_SHARE_MIN:
            kind = "demand_rising"
        else:
            kind = "attention_spike"
            if share is None:
                caveats.append(CAVEAT_NO_LABELS)
    elif gated == "falling":
        kind = "declining_interest"
    else:
        kind = "stable_interest"
    caveats.extend(c for c in extra_caveats if c not in caveats)

    evidence = [
        f"series_id={series_id or 'n/a'}; raw_file_sha256={file_prefix or 'n/a'}",
        f"baseline={_num(summary.baseline, 1)}; latest={summary.latest}; n_points={summary.n_points}; "
        f"robust_spread={_num(summary.robust_spread, 2)}",
        f"direction={summary.direction}; p_value={_num(summary.p_value, 4)}; "
        f"theil_sen_slope={_num(summary.slope_per_period, 3)}; gated_trend={gated or 'none'}; "
        f"recent_spike={'yes' if recent_spike else 'no'}",
        f"rising labels: {_fmt_mix(rising_mix)}; demand_share="
        + ("n/a" if share is None else f"{share:.3f}"),
        f"top labels: {_fmt_mix(top_mix)} (reported only)",
        f"related_raw_file={related_prefix or 'n/a'}; related_timeframe={related_timeframe or 'n/a'}",
    ]
    evidence.append(
        "historical spikes: " + (", ".join(d.isoformat() for d in summary.spikes) or "none")
    )
    if summary.reasons:
        evidence.append("reasons: " + ", ".join(summary.reasons))
    return Signal(keyword, geo_code, kind, tuple(evidence), tuple(caveats))


# ----------------------------------------------------------------------------- timeframe
_DMY = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{2,4})")
_ISO = re.compile(r"(\d{4})-(\d{2})-(\d{2})")


def _ce_year(z: str) -> tuple[int, bool]:
    """(Gregorian year, is_buddhist_era) for a year field of a d/m/y label.

    Thai-UI Google Trends exports use Buddhist Era years (BE = CE + 543), e.g. "6/12/68" (BE 2568).
    Google Trends data starts in 2004, so a two-digit year >= 50 cannot be Gregorian 2050+ data and is
    read as BE 25yy (BE 2550 = CE 2007); a four-digit year >= 2400 is BE.
    """
    y = int(z)
    if len(z) <= 2:
        return (2500 + y - 543, True) if y >= 50 else (2000 + y, False)
    return (y - 543, True) if y >= 2400 else (y, False)


def _timeframe_range(label: str | None) -> list[tuple[date, date]]:
    """Candidate (start, end) readings of a related-query timeframe label ([] if unparsable)."""
    if not label:
        return []
    iso = _ISO.findall(label)
    if len(iso) == 2:
        a, b = (date(int(y), int(m), int(d)) for y, m, d in iso)
        return [(a, b)]
    parts = _DMY.findall(label)
    if len(parts) != 2:
        return []
    years = [_ce_year(z) for _, _, z in parts]
    # Buddhist Era years mean a Thai-locale export, which writes dates day-first.
    orders = (True,) if any(be for _, be in years) else (True, False)
    out = []
    for day_first in orders:
        try:
            ds = []
            for (x, y, _), (yr, _) in zip(parts, years, strict=True):
                d, m = (int(x), int(y)) if day_first else (int(y), int(x))
                ds.append(date(yr, m, d))
            if ds[0] <= ds[1]:  # a reversed range is nonsense, never a match
                out.append((ds[0], ds[1]))
        except ValueError:
            continue
    return out


def timeframe_matches(label: str | None, first: date | None, last: date | None) -> bool:
    """True only when EVERY plausible reading of the label matches the series period (+-31 days).

    An ambiguous d/m vs m/d label must not silently drop the caveat, so all() is used.
    """
    readings = _timeframe_range(label)
    if first is None or last is None or not readings:
        return False
    tol = timedelta(days=31)
    return all(abs(a - first) <= tol and abs(b - last) <= tol for a, b in readings)


# ----------------------------------------------------------------------------- orchestration
def analyze_all(db: Database, ruleset: Ruleset) -> int:
    """Classify, summarise every series and store one signal per series; return signals stored."""
    store.classify_related(db, ruleset)
    n = 0
    for s in store.all_series(db):
        points = store.series_points(db, s.series_id)
        summary = summarize(points)
        rel = store.latest_related_file(db, s.keyword, s.geo_code)
        rising: dict[str, int] = {}
        top: dict[str, int] = {}
        extra: list[str] = []
        rel_prefix = timeframe = None
        raw_ids = [s.raw_file_id]
        if rel is not None:
            rel_id, timeframe = rel
            rel_prefix = rel_id[:12]
            raw_ids.append(rel_id)
            rising = store.intent_mix_for_file(db, rel_id, "rising", ruleset.effective_version)
            top = store.intent_mix_for_file(db, rel_id, "top", ruleset.effective_version)
            if not timeframe_matches(timeframe, s.period_first, s.period_last):
                extra.append(CAVEAT_TIMEFRAME)
        sig = derive_signal(
            summary,
            rising,
            top,
            recent_periods=recent_periods(points),
            keyword=s.keyword,
            geo_code=s.geo_code,
            series_id=s.series_id,
            file_prefix=s.raw_file_id[:12],
            related_prefix=rel_prefix or "",
            related_timeframe=timeframe,
            extra_caveats=extra,
        )
        store.save_signal(
            db,
            series_id=s.series_id,
            raw_file_ids=raw_ids,
            signal=sig,
            series_method_version=SERIES_METHOD_VERSION,
            ruleset_version=ruleset.effective_version,
            created_at=utcnow(),
        )
        n += 1
    return n


def signal_row_to_text(
    kw: str, geo: str, kind: str, evidence_json: str, caveats_json: str
) -> list[str]:
    out = [f"### {kw} ({geo}): {kind}", ""]
    out += [f"- {e}" for e in json.loads(evidence_json)]
    out += ["", "Caveats:"] + [f"- {c}" for c in json.loads(caveats_json)] + [""]
    return out


def render_signals_report(db: Database, ruleset: Ruleset) -> str:
    """Markdown signals report (privacy: ids, numbers and label counts only, never query text)."""
    lines = [
        "# Product trend signals",
        "",
        f"Ruleset version: {ruleset.effective_version}; method: {SERIES_METHOD_VERSION}",
        "Method is data-driven per series (D30): baseline, spikes and trend are relative to each "
        "series' own median/MAD. A series counts as trending only if the Mann-Kendall direction "
        "(Yue-Wang corrected) is rising/falling AND |Theil-Sen slope| x n_points >= robust spread "
        "(1.4826 x MAD; 1 index point when the spread is 0). Demand rising needs a simple majority "
        "(>= 0.5) of classified rising related queries to be product demand.",
        "Google Trends values are relative indices, not search volume; signals are evidence of "
        "interest, not evidence of sales.",
        "Privacy: query text is never displayed (D29); only ids, numbers and label counts.",
        "",
    ]
    rows = db.conn.execute(
        "SELECT keyword, geo_code, series_id, kind, evidence_json, caveats_json "
        "FROM trend_signal WHERE ruleset_version = ? AND series_method_version = ? "
        "ORDER BY keyword, geo_code, series_id",
        [ruleset.effective_version, SERIES_METHOD_VERSION],
    ).fetchall()
    if not rows:
        lines.append("No signals for this ruleset. Run `nextrend analyze` first.")
    else:
        lines += ["| keyword | geo | series | signal | detail |", "|---|---|---|---|---|"]
        for kw, geo, sid, kind, ev, _ in rows:
            detail = json.loads(ev)[1].replace("|", "/")
            lines.append(f"| {kw} | {geo} | {sid[:12]} | {kind} | {detail} |")
        lines.append("")
        for kw, geo, _sid, kind, ev, cav in rows:
            lines += signal_row_to_text(kw, geo, kind, ev, cav)
    return "\n".join(lines)
