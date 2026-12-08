"""Read-only query layer for the dashboard (D37, D39).

No Streamlit import: everything here is plain data, unit-tested. Privacy rule: no function selects
related-query text (`google_trends_related_query.query`) or quality-row details; intent output is label
counts only.
"""

from __future__ import annotations

import itertools
import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta

import duckdb

from nextrend.analytics import store
from nextrend.analytics.intent import DEMAND_LABELS
from nextrend.analytics.series import Point, SeriesSummary, summarize
from nextrend.analytics.signals import SERIES_METHOD_VERSION
from nextrend.analytics.stitch import OverlapEvidence, StitchRefused, overlap_evidence
from nextrend.config.settings import Settings
from nextrend.storage.db import SCHEMA_VERSION, Database

INCOMPLETE = "possibly_incomplete_period"
_UNIT = {"weekly": ("week", 7), "daily": ("day", 1), "monthly": ("month", 30)}


class SchemaError(RuntimeError):
    """The file is a DuckDB database, but not one with the current NexTrend schema."""

    def __init__(self, message: str, version: int | None = None) -> None:
        super().__init__(message)
        self.version = version  # None: no NexTrend tables at all


def open_db(settings: Settings) -> Database | None:
    """Open the database read-only; None when it does not exist (nothing is created).

    Raises SchemaError when the file lacks the NexTrend tables or has another schema version, so
    pages can explain it instead of failing on their first query.
    """
    path = settings.database_path
    if not path.is_file():
        return None
    db = Database(path, read_only=True)
    try:
        version = db.schema_version()
    except duckdb.Error:
        version = None
    if version != SCHEMA_VERSION:
        db.close()
        found = "no NexTrend tables" if version is None else f"schema version {version}"
        raise SchemaError(
            f"{path} has {found}; this dashboard needs schema version {SCHEMA_VERSION}. "
            "Run `uv run nextrend init-db` with the same NEXTREND_DATA_DIR, then reload the page.",
            version,
        )
    return db


# ----------------------------------------------------------------------------- series
@dataclass(frozen=True)
class SeriesInfo:
    series_id: str
    keyword: str
    geo_code: str
    geo_confidence: str
    time_resolution: str
    search_property: str
    raw_file_id: str
    original_name: str
    imported_at: datetime
    period_first: date
    period_last: date
    n_points: int
    n_incomplete: int
    n_zero: int
    n_below_one: int


_SERIES_SQL = """
SELECT s.series_id, s.keyword, s.geo_code, s.geo_confidence, s.time_resolution, s.search_property,
       s.raw_file_id, r.original_name, r.first_seen_at,
       min(o.period_start), max(o.period_start), count(o.period_start),
       (SELECT count(*) FROM data_quality_result q
         WHERE q.check_name = ? AND q.entity_key LIKE s.series_id || '@%'),
       count(*) FILTER (WHERE o.value_index = 0),
       count(*) FILTER (WHERE o.is_below_one)
FROM google_trends_series s
JOIN raw_file r USING (raw_file_id)
JOIN google_trends_observation o USING (series_id)
GROUP BY ALL
"""


def list_series(db: Database) -> list[SeriesInfo]:
    rows = db.conn.execute(
        _SERIES_SQL + " ORDER BY s.keyword, r.first_seen_at, s.series_id", [INCOMPLETE]
    ).fetchall()
    return [SeriesInfo(*r) for r in rows]


def keywords(db: Database) -> list[str]:
    return sorted({s.keyword for s in list_series(db)})


def get_series_info(db: Database, series_id: str) -> SeriesInfo | None:
    return next((s for s in list_series(db) if s.series_id == series_id), None)


@dataclass(frozen=True)
class SeriesView:
    info: SeriesInfo
    points: list[Point]
    summary: SeriesSummary


def series_view(db: Database, series_id: str, start: date | None = None) -> SeriesView:
    """Points and statistics of one export; `start` (from `period_options`) limits both to a window."""
    info = get_series_info(db, series_id)
    if info is None:
        raise KeyError(series_id)
    points = store.series_points(db, series_id)
    if start is not None:
        points = [p for p in points if p.period_start >= start]
    return SeriesView(info=info, points=points, summary=summarize(points))


def _months_back(d: date, months: int) -> date:
    total = d.year * 12 + (d.month - 1) - months
    return date(total // 12, total % 12 + 1, 1)


def period_options(info: SeriesInfo) -> list[tuple[str, date]]:
    """Time windows the series can actually support: all of it, plus standard windows that fit."""
    unit, days = _UNIT.get(info.time_resolution, ("period", 7))
    out = [(f"All {info.n_points} {unit}s", info.period_first)]
    windows = {"week": (26, 12), "day": (90, 30), "month": (24, 12)}.get(unit, ())
    for n in windows:
        if info.n_points > n:
            if unit == "month":  # calendar months, not 30-day blocks
                start = _months_back(info.period_last, n - 1)
            else:
                start = info.period_last - timedelta(days=days * (n - 1))
            out.append((f"Last {n} {unit}s", start))
    return out


def unit_name(info: SeriesInfo) -> str:
    return _UNIT.get(info.time_resolution, ("period", 7))[0]


# ----------------------------------------------------------------------------- history
@dataclass(frozen=True)
class PairView:
    a: SeriesInfo  # reference scale
    b: SeriesInfo
    status: str  # stitched | refused
    reason: str | None
    evidence: OverlapEvidence | None
    points: list[Point]


def stitch_pair(db: Database, series_a: str, series_b: str) -> PairView:
    a, b = get_series_info(db, series_a), get_series_info(db, series_b)
    if a is None or b is None:
        raise KeyError(series_a if a is None else series_b)
    try:
        pts, ev = store.stitch_series_evidence(db, series_a, series_b)
    except StitchRefused as exc:
        # The overlap numbers still explain a refusal (e.g. 4 shared weeks < 8); no points are joined.
        ev = overlap_evidence(store.series_points(db, series_a), store.series_points(db, series_b))
        return PairView(a, b, "refused", exc.reason, ev, [])
    return PairView(a, b, "stitched", None, ev, pts)


def history_view(db: Database, keyword: str) -> list[PairView]:
    """Every pair of exports of `keyword` with identical geo/resolution/property, first-imported as A."""
    rows = [s for s in list_series(db) if s.keyword == keyword]
    out = []
    for a, b in itertools.combinations(rows, 2):  # already ordered by first_seen_at
        same = (a.geo_code, a.time_resolution, a.search_property) == (
            b.geo_code,
            b.time_resolution,
            b.search_property,
        )
        if same and a.raw_file_id != b.raw_file_id:
            out.append(stitch_pair(db, a.series_id, b.series_id))
    return out


# ----------------------------------------------------------------------------- signals
_DISPLAY = {
    "demand_rising": ("Rising interest (demand claim restricted)", True),
    "attention_spike": ("Recent spike in interest", False),
    "stable_interest": ("Stable interest", False),
    "declining_interest": ("Declining interest", False),
    "insufficient_evidence": ("Insufficient data", False),
}


def display_signal(kind: str) -> tuple[str, bool]:
    """Neutral, user-facing wording. Demand-based kinds are restricted while intent is unvalidated."""
    return _DISPLAY.get(kind, (kind.replace("_", " ").capitalize(), True))


@dataclass(frozen=True)
class SignalRow:
    keyword: str
    series_id: str
    original_name: str
    kind: str
    label: str
    restricted: bool
    caveats: tuple[str, ...]
    created_at: datetime
    ruleset_version: str


def signals(db: Database) -> list[SignalRow]:
    """The newest current-method signal per series."""
    rows = db.conn.execute(
        """
        SELECT t.keyword, t.series_id, r.original_name, t.kind, t.caveats_json, t.created_at,
               t.ruleset_version
        FROM trend_signal t
        JOIN google_trends_series s USING (series_id)
        JOIN raw_file r ON r.raw_file_id = s.raw_file_id
        WHERE t.series_method_version = ?
        QUALIFY row_number() OVER (PARTITION BY t.series_id ORDER BY t.created_at DESC) = 1
        ORDER BY t.keyword, r.first_seen_at
        """,
        [SERIES_METHOD_VERSION],
    ).fetchall()
    out = []
    for kw, sid, name, kind, caveats, created, rv in rows:
        label, restricted = display_signal(kind)
        out.append(
            SignalRow(
                kw, sid, name, kind, label, restricted, tuple(json.loads(caveats)), created, rv
            )
        )
    return out


def intent_label_counts(
    db: Database, keyword: str, ruleset_version: str, geo_code: str = "TH"
) -> dict[str, dict[str, int]]:
    """Label counts (never query text) for the newest related-query export of `keyword`."""
    latest = store.latest_related_file(db, keyword, geo_code)
    if latest is None:
        return {}
    rid = latest[0]
    out = {}
    for kind in ("top", "rising"):
        mix = store.intent_mix_for_file(db, rid, kind, ruleset_version)
        if mix:
            out[kind] = mix
    return out


WITHHELD = "unknown_or_restricted"


def shown_mix(mix: dict[str, int], *, demand_validated: bool) -> dict[str, int]:
    """Label counts safe to display.

    While product demand is not VALIDATED, demand-type labels (purchase, usage) are merged with
    `unknown` into one bucket, so no demand count or demand share can be read or derived (review I4).
    """
    if demand_validated:
        return dict(mix)
    out = {k: v for k, v in mix.items() if k != "unknown" and k not in DEMAND_LABELS}
    withheld = mix.get("unknown", 0) + sum(mix.get(k, 0) for k in DEMAND_LABELS)
    if withheld:
        out[WITHHELD] = withheld
    return out


def intent_coverage(mix: dict[str, int]) -> tuple[int, int]:
    """(labelled, unknown) query counts for one list's label mix."""
    unknown = mix.get("unknown", 0) + mix.get(WITHHELD, 0)
    return sum(mix.values()) - unknown, unknown


@dataclass(frozen=True)
class RelatedExport:
    raw_file_id: str
    original_name: str
    timeframe_label: str | None
    first_seen_at: datetime


def related_export(db: Database, keyword: str, geo_code: str = "TH") -> RelatedExport | None:
    """Provenance of the related-query file `intent_label_counts` reads (file metadata only)."""
    latest = store.latest_related_file(db, keyword, geo_code)
    if latest is None:
        return None
    rid, timeframe = latest
    name, seen = db.conn.execute(
        "SELECT original_name, first_seen_at FROM raw_file WHERE raw_file_id = ?", [rid]
    ).fetchone()
    return RelatedExport(rid, name, timeframe, seen)


# ----------------------------------------------------------------------------- sources & quality
@dataclass(frozen=True)
class SourceRow:
    source_id: str
    name: str
    access_method: str
    status: str
    geo_support: str
    age_support: str
    notes: str


def sources(db: Database) -> list[SourceRow]:
    rows = db.conn.execute(
        "SELECT source_id, name, access_method, status, geo_support, age_support, coalesce(notes, '') "
        "FROM dim_source ORDER BY CASE status WHEN 'manual' THEN 0 WHEN 'active' THEN 0 "
        "WHEN 'deferred' THEN 1 WHEN 'planned' THEN 2 ELSE 3 END, source_id"
    ).fetchall()
    return [SourceRow(*r) for r in rows]


_KIND = {"import_timeseries": "timeseries", "import_related_queries": "related_queries"}


@dataclass(frozen=True)
class RawFileRow:
    raw_file_id: str
    source_id: str
    original_name: str
    size_bytes: int
    first_seen_at: datetime
    kind: str
    run_status: str
    records_inserted: int


def raw_files(db: Database) -> list[RawFileRow]:
    rows = db.conn.execute(
        "SELECT r.raw_file_id, r.source_id, r.original_name, r.size_bytes, r.first_seen_at, "
        "i.run_type, i.status, coalesce(i.records_inserted, 0) "
        "FROM raw_file r LEFT JOIN ingestion_run i ON i.run_id = r.first_run_id "
        "ORDER BY r.first_seen_at"
    ).fetchall()
    return [
        RawFileRow(
            rid, src, name, size, seen, _KIND.get(rt or "", rt or "unknown"), st or "unknown", n
        )
        for rid, src, name, size, seen, rt, st, n in rows
    ]


@dataclass(frozen=True)
class QualitySummary:
    errors: int
    warnings: int
    info: int
    by_check: tuple[tuple[str, str, int], ...]  # (check_name, severity, count); no row details


def quality(db: Database) -> QualitySummary:
    rows = db.conn.execute(
        "SELECT check_name, severity, count(*) FROM data_quality_result GROUP BY ALL ORDER BY 2, 1"
    ).fetchall()
    sev = {s: sum(n for _, sv, n in rows if sv == s) for s in ("error", "warning", "info")}
    return QualitySummary(sev["error"], sev["warning"], sev["info"], tuple(rows))


# ----------------------------------------------------------------------------- overview
@dataclass(frozen=True)
class Overview:
    n_timeseries_files: int
    n_related_files: int
    keywords: list[str]
    latest_complete_date: date | None
    sources_by_status: dict[str, int]
    n_signals: int
    quality: QualitySummary


def latest_complete_date(db: Database) -> date | None:
    return db.conn.execute(
        """
        SELECT max(o.period_start) FROM google_trends_observation o
        WHERE NOT EXISTS (SELECT 1 FROM data_quality_result q WHERE q.check_name = ?
                          AND q.entity_key = o.series_id || '@' || CAST(o.period_start AS VARCHAR))
        """,
        [INCOMPLETE],
    ).fetchone()[0]


def overview(db: Database) -> Overview:
    files = raw_files(db)
    by_status: dict[str, int] = {}
    for s in sources(db):
        by_status[s.status] = by_status.get(s.status, 0) + 1
    return Overview(
        n_timeseries_files=sum(f.kind == "timeseries" for f in files),
        n_related_files=sum(f.kind == "related_queries" for f in files),
        keywords=keywords(db),
        latest_complete_date=latest_complete_date(db),
        sources_by_status=by_status,
        n_signals=len(signals(db)),
        quality=quality(db),
    )


# ----------------------------------------------------------------------------- live trending (v4)
TRENDING_SOURCE = "google_trends_trending_rss"


@dataclass(frozen=True)
class TrendingStatus:
    last_success: datetime | None  # fetched_at of the newest stored or unchanged fetch
    last_attempt: datetime | None
    last_attempt_status: str | None
    last_error: str | None
    n_snapshots: int


def trending_status(db: Database) -> TrendingStatus:
    ok = db.conn.execute(
        "SELECT max(started_at) FROM ingestion_run WHERE source_id = ? AND run_type = 'fetch' "
        "AND status IN ('succeeded', 'duplicate')",
        [TRENDING_SOURCE],
    ).fetchone()[0]
    last = db.conn.execute(
        "SELECT started_at, status, error_message FROM ingestion_run WHERE source_id = ? "
        "AND run_type = 'fetch' ORDER BY started_at DESC LIMIT 1",
        [TRENDING_SOURCE],
    ).fetchone()
    n = db.conn.execute(
        "SELECT count(*) FROM trending_snapshot WHERE source_id = ?", [TRENDING_SOURCE]
    ).fetchone()[0]
    return TrendingStatus(
        ok, last[0] if last else None, last[1] if last else None, last[2] if last else None, n
    )


@dataclass(frozen=True)
class TrendingTopic:
    title: str  # as published in the newest snapshot that contains it
    title_norm: str
    position: int  # feed position in the newest snapshot that contains it
    approx_traffic: str | None  # Google's bucket text in that snapshot
    traffic_floor: int | None
    started_at: datetime | None
    n_news: int
    news_sources: tuple[str, ...]
    first_seen: datetime
    last_seen: datetime
    times_seen: int  # snapshots in the window that list it
    in_latest: bool


def trending_topics(db: Database, since: datetime | None = None) -> list[TrendingTopic]:
    """Topics in the newest snapshot (since=None), or last seen in a snapshot fetched since `since`,
    de-duplicated by normalised title. The window only selects topics: times_seen and first_seen
    count every stored snapshot. Values are the source's own; nothing is re-scored."""
    latest = db.conn.execute(
        "SELECT snapshot_id, fetched_at FROM trending_snapshot WHERE source_id = ? "
        "ORDER BY fetched_at DESC LIMIT 1",
        [TRENDING_SOURCE],
    ).fetchone()
    if latest is None:
        return []
    window_start = latest[1] if since is None else min(since, latest[1])
    rows = db.conn.execute(
        """
        WITH items AS (  -- one row per (snapshot, topic), even if a title repeats in a snapshot
            SELECT i.*, s.fetched_at,
                   row_number() OVER (PARTITION BY i.snapshot_id, i.title_norm
                                      ORDER BY i.position) AS dup
            FROM trending_item i JOIN trending_snapshot s USING (snapshot_id)
            WHERE s.source_id = ?
        ), obs AS (
            SELECT *,
                   row_number() OVER (PARTITION BY title_norm ORDER BY fetched_at DESC) AS rn,
                   count(*) OVER (PARTITION BY title_norm) AS times_seen,
                   min(fetched_at) OVER (PARTITION BY title_norm) AS first_seen,
                   bool_or(snapshot_id = ?) OVER (PARTITION BY title_norm) AS in_latest
            FROM items WHERE dup = 1
        )
        SELECT title, title_norm, position, approx_traffic, traffic_floor, started_at, n_news,
               news_sources, first_seen, fetched_at, times_seen, in_latest
        FROM obs WHERE rn = 1 AND fetched_at >= ?
        ORDER BY in_latest DESC, fetched_at DESC, position
        """,
        [TRENDING_SOURCE, latest[0], window_start],
    ).fetchall()
    return [
        TrendingTopic(*r[:7], tuple(json.loads(r[7] or "[]")), *r[8:11], bool(r[11])) for r in rows
    ]


@dataclass(frozen=True)
class TrendingPeak:
    """The highest Google bucket a topic reached inside a window (no summing across snapshots)."""

    peak_floor: int | None  # lower bound of the highest bucket seen in the window
    peak_traffic: str | None  # that bucket as Google published it, e.g. "5,000+"
    peak_at: datetime  # first snapshot in the window that reported the peak
    n_in_window: int  # snapshots in the window that list the topic


def trending_peaks(db: Database, since: datetime | None = None) -> dict[str, TrendingPeak]:
    """Per topic, the maximum bucket lower bound over the snapshots in the window.

    The window is the newest snapshot only (since=None) or every snapshot fetched since `since`
    (always including the newest). Repeated snapshots are one observation each and are never
    added up: a topic listed in 30 snapshots at 500+ peaks at 500+, not 15,000.
    """
    latest = db.conn.execute(
        "SELECT fetched_at FROM trending_snapshot WHERE source_id = ? "
        "ORDER BY fetched_at DESC LIMIT 1",
        [TRENDING_SOURCE],
    ).fetchone()
    if latest is None:
        return {}
    window_start = latest[0] if since is None else min(since, latest[0])
    rows = db.conn.execute(
        """
        WITH items AS (
            SELECT i.title_norm, i.approx_traffic, i.traffic_floor, s.fetched_at,
                   row_number() OVER (PARTITION BY i.snapshot_id, i.title_norm
                                      ORDER BY i.position) AS dup
            FROM trending_item i JOIN trending_snapshot s USING (snapshot_id)
            WHERE s.source_id = ? AND s.fetched_at >= ?
        ), ranked AS (
            SELECT *,
                   row_number() OVER (PARTITION BY title_norm
                                      ORDER BY traffic_floor DESC NULLS LAST, fetched_at) AS pk,
                   count(*) OVER (PARTITION BY title_norm) AS n
            FROM items WHERE dup = 1
        )
        SELECT title_norm, traffic_floor, approx_traffic, fetched_at, n FROM ranked WHERE pk = 1
        """,
        [TRENDING_SOURCE, window_start],
    ).fetchall()
    return {r[0]: TrendingPeak(*r[1:]) for r in rows}


def trending_span(db: Database) -> tuple[datetime, datetime] | None:
    """Oldest and newest stored snapshot times (decides whether a 30-day view is offered)."""
    row = db.conn.execute(
        "SELECT min(fetched_at), max(fetched_at) FROM trending_snapshot WHERE source_id = ?",
        [TRENDING_SOURCE],
    ).fetchone()
    return None if row is None or row[0] is None else (row[0], row[1])


@dataclass(frozen=True)
class TrendingObservation:
    fetched_at: datetime
    position: int
    approx_traffic: str | None
    traffic_floor: int | None


def topic_observations(db: Database, title_norm: str) -> list[TrendingObservation]:
    rows = db.conn.execute(
        "SELECT s.fetched_at, i.position, i.approx_traffic, i.traffic_floor "
        "FROM trending_item i JOIN trending_snapshot s USING (snapshot_id) "
        "WHERE s.source_id = ? AND i.title_norm = ? ORDER BY s.fetched_at",
        [TRENDING_SOURCE, title_norm],
    ).fetchall()
    return [TrendingObservation(*r) for r in rows]
