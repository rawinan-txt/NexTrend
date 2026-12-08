"""Live data validation: run real imports/collections and verify what landed in DuckDB.

Every check reads the database back. Nothing here fabricates data: with no real input, the
corresponding section is simply not run. The API key is used only as a search string to prove
that stored payloads do not contain it; it is never printed or written.
"""

from __future__ import annotations

import itertools
import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from nextrend.analytics import signals as signals_mod
from nextrend.analytics import store as analytics_store
from nextrend.analytics.intent import load_ruleset
from nextrend.analytics.stitch import StitchRefused
from nextrend.analytics.text import normalize_query
from nextrend.collectors.youtube.client import YouTubeApiError
from nextrend.collectors.youtube.quota import QuotaBudgetExceeded
from nextrend.collectors.youtube.service import YouTubeCollector
from nextrend.config.settings import Settings
from nextrend.ingestion.google_trends import import_related_queries, import_timeseries
from nextrend.ingestion.raw_store import sha256_file
from nextrend.storage.db import Database
from nextrend.validation.quality import CHECKS, run_checks


@dataclass(frozen=True)
class Check:
    """One verification. `result` is True/False, or "SKIPPED" when nothing could be verified.

    SKIPPED is never counted as a pass: a run with skips is INCOMPLETE and exits non-zero.
    """

    area: str
    name: str
    result: bool | str
    detail: str

    @property
    def status(self) -> str:
        if isinstance(self.result, str):
            return self.result
        return "PASS" if self.result else "FAIL"

    @property
    def passed(self) -> bool:
        return self.status == "PASS"


def _payloads(db: Database, run_ids: list[str], endpoint: str) -> list[dict]:
    rows = db.conn.execute(
        "SELECT payload FROM raw_api_response WHERE list_contains(?, run_id) AND endpoint = ?",
        [run_ids, endpoint],
    ).fetchall()
    return [json.loads(r[0]) for r in rows]


def _comment_ids(payloads: list[dict]) -> set[str]:
    ids: set[str] = set()
    for body in payloads:
        for thread in body.get("items", []):
            top = (thread.get("snippet") or {}).get("topLevelComment") or {}
            if top.get("id"):
                ids.add(top["id"])
            for reply in (thread.get("replies") or {}).get("comments", []):
                if reply.get("id"):
                    ids.add(reply["id"])
    return ids


def _author_keys(obj) -> int:
    """Count JSON keys starting with 'author' (values containing the word don't count)."""
    if isinstance(obj, dict):
        return sum(k.startswith("author") + _author_keys(v) for k, v in obj.items())
    if isinstance(obj, list):
        return sum(_author_keys(v) for v in obj)
    return 0


def _q1(db: Database, sql: str, params: list | None = None):
    return db.conn.execute(sql, params or []).fetchone()


# ----------------------------------------------------------------------------- Google Trends
def _provenance_checks(db: Database, settings: Settings, area: str, path: Path, raw_file_id: str):
    out = []
    row = _q1(
        db, "SELECT stored_path, first_run_id FROM raw_file WHERE raw_file_id = ?", [raw_file_id]
    )
    if row is None:
        return [Check(area, "raw file registered", False, "no raw_file row")]
    stored = settings.data_dir / row[0]
    same = stored.is_file() and sha256_file(stored) == sha256_file(path)
    out.append(
        Check(
            area,
            "raw file preserved byte-for-byte",
            same,
            f"{row[0]} sha256 {'matches' if same else 'DIFFERS / missing'}",
        )
    )
    run = _q1(db, "SELECT status, source_id FROM ingestion_run WHERE run_id = ?", [row[1]])
    ok = run is not None and run[1] == "google_trends_csv" and run[0] in ("succeeded", "partial")
    out.append(
        Check(
            area,
            "provenance: raw file → ingestion run",
            ok,
            f"first_run_id={row[1][:8]}… status={run[0] if run else None}",
        )
    )
    return out


def validate_trends_timeseries(
    db: Database, settings: Settings, path: Path, *, geo: str | None = None
) -> list[Check]:
    area = f"trends:{path.name}"
    first = import_timeseries(db, settings, path, geo=geo)
    if first.status == "duplicate":
        # Already imported in an earlier validation run: validate the stored data instead.
        ok, detail = True, "already imported earlier; validating stored rows"
    else:
        ok = first.status in ("succeeded", "partial") and first.inserted > 0
        detail = f"status={first.status} inserted={first.inserted} rejected={first.rejected}"
        if first.messages:
            detail += " | " + " ".join(first.messages)
        warn = db.conn.execute(
            "SELECT check_name, count(*) FROM data_quality_result WHERE run_id = ? "
            "AND severity = 'warning' GROUP BY 1 ORDER BY 1",
            [first.run_id],
        ).fetchall()
        if warn:
            detail += " | warnings: " + ", ".join(f"{name} x{n}" for name, n in warn)
    checks = [Check(area, "import status", ok, detail)]
    if not ok:
        return checks
    raw_id = first.raw_file_id
    n_series, n_obs, bad_geo, bad_range, res_kinds = _q1(
        db,
        """
        SELECT count(DISTINCT s.series_id), count(o.period_start),
               count(DISTINCT s.series_id) FILTER (WHERE s.geo_code <> 'TH' AND s.geo_code NOT LIKE 'TH-%'),
               count(*) FILTER (WHERE o.value_index < 0 OR o.value_index > 100
                                 OR (o.value_index IS NULL AND NOT o.is_below_one)),
               string_agg(DISTINCT s.time_resolution, ',')
        FROM google_trends_series s LEFT JOIN google_trends_observation o USING (series_id)
        WHERE s.raw_file_id = ?""",
        [raw_id],
    )
    checks.append(
        Check(
            area,
            "observations stored",
            n_obs > 0,
            f"{n_series} series, {n_obs} observations, resolution={res_kinds}",
        )
    )
    checks.append(Check(area, "Thailand geo", bad_geo == 0, f"{bad_geo} non-TH series"))
    checks.append(
        Check(
            area,
            "index values valid (0-100 or '<1')",
            bad_range == 0,
            f"{bad_range} invalid values",
        )
    )
    checks += _provenance_checks(db, settings, area, path, raw_id)

    second = import_timeseries(db, settings, path, geo=geo)
    n_obs2 = _q1(
        db,
        """SELECT count(*) FROM google_trends_observation o JOIN google_trends_series s
                        USING (series_id) WHERE s.raw_file_id = ?""",
        [raw_id],
    )[0]
    checks.append(
        Check(
            area,
            "re-import is duplicate",
            second.status == "duplicate" and second.inserted == 0 and n_obs2 == n_obs,
            f"second status={second.status}, observations {n_obs}→{n_obs2}",
        )
    )
    if first.status != "duplicate" and first.rejected:
        logged = _q1(
            db, "SELECT count(*) FROM data_quality_result WHERE run_id = ?", [first.run_id]
        )[0]
        checks.append(
            Check(
                area,
                "rejections recorded (not silent)",
                logged > 0,
                f"{first.rejected} rejected values, {logged} quality rows",
            )
        )
    return checks


def validate_trends_related(
    db: Database,
    settings: Settings,
    path: Path,
    *,
    keyword: str | None = None,
    geo: str | None = None,
) -> list[Check]:
    area = f"trends-related:{path.name}"
    first = import_related_queries(db, settings, path, keyword=keyword, geo=geo)
    ok = first.status == "duplicate" or (
        first.status in ("succeeded", "partial") and first.inserted > 0
    )
    detail = f"status={first.status} inserted={first.inserted} rejected={first.rejected}"
    if first.messages:
        detail += " | " + " ".join(first.messages)
    checks = [Check(area, "import status", ok, detail)]
    if not ok:
        return checks
    n, kinds, bad_geo, tf = _q1(
        db,
        """
        SELECT count(*), string_agg(DISTINCT list_kind, ','),
               count(*) FILTER (WHERE geo_code <> 'TH' AND geo_code NOT LIKE 'TH-%'),
               any_value(timeframe_label)
        FROM google_trends_related_query WHERE raw_file_id = ?""",
        [first.raw_file_id],
    )
    checks.append(Check(area, "rows stored", n > 0, f"{n} rows ({kinds}); timeframe={tf}"))
    checks.append(Check(area, "Thailand geo", bad_geo == 0, f"{bad_geo} non-TH rows"))
    checks += _provenance_checks(db, settings, area, path, first.raw_file_id)
    second = import_related_queries(db, settings, path, keyword=keyword, geo=geo)
    n2 = _q1(
        db,
        "SELECT count(*) FROM google_trends_related_query WHERE raw_file_id = ?",
        [first.raw_file_id],
    )[0]
    checks.append(
        Check(
            area,
            "re-import is duplicate",
            second.status == "duplicate" and n2 == n,
            f"second status={second.status}, rows {n}→{n2}",
        )
    )
    return checks


# ----------------------------------------------------------------------------- YouTube
def validate_youtube(
    db: Database,
    collector: YouTubeCollector,
    *,
    api_key: str,
    sleep: Callable[[float], None] = time.sleep,
    wait_seconds: float = 2.0,
    chart_size: int = 5,
) -> list[Check]:
    """~5 quota units: chart (1) + channels (1) + snapshot (1) + comments (2)."""
    area = "youtube"
    checks: list[Check] = []
    run_ids: list[str] = []
    try:
        chart = collector.chart(max_results=chart_size)
        run_ids.append(chart.run_id)
        ids = [
            r[0]
            for r in db.conn.execute(
                "SELECT video_id FROM youtube_discovery WHERE run_id = ? ORDER BY rank",
                [chart.run_id],
            ).fetchall()
        ]
        detail = f"status={chart.status} videos={len(ids)}"
        if chart.messages:
            detail += " | " + " ".join(chart.messages)
        checks.append(
            Check(
                area,
                "TH chart returned videos",
                chart.status in ("succeeded", "partial") and bool(ids),
                detail,
            )
        )
        if not ids:
            return checks
        region = _q1(
            db,
            "SELECT string_agg(DISTINCT region_code, ',') FROM youtube_discovery WHERE run_id = ?",
            [chart.run_id],
        )[0]
        checks.append(
            Check(
                area,
                "discovery provenance (method, regionCode=TH)",
                region == "TH",
                f"region_code={region}",
            )
        )
        bad_dates = _q1(
            db,
            "SELECT count(*) FROM youtube_video WHERE list_contains(?, video_id) "
            "AND published_at > first_seen_at",
            [ids],
        )[0]
        checks.append(
            Check(
                area,
                "publication date ≤ first collection date",
                bad_dates == 0,
                f"{bad_dates} violations",
            )
        )
        n_channels = _q1(
            db,
            "SELECT count(DISTINCT v.channel_id) FROM youtube_video v JOIN youtube_channel c "
            "USING (channel_id) WHERE list_contains(?, v.video_id)",
            [ids],
        )[0]
        checks.append(Check(area, "channels stored", n_channels > 0, f"{n_channels} channels"))

        sleep(wait_seconds)
        snap = collector.snapshot(ids)
        run_ids.append(snap.run_id)
        # Scoped to THIS validation's two runs, so earlier runs in the DB cannot help it pass.
        per_video = db.conn.execute(
            "SELECT video_id, count(*), count(DISTINCT collected_at), max(collected_at) "
            "FROM youtube_video_snapshot WHERE list_contains(?, video_id) "
            "AND list_contains(?, run_id) GROUP BY 1",
            [ids, [chart.run_id, snap.run_id]],
        ).fetchall()
        two = [r for r in per_video if r[1] == 2 and r[2] == 2]
        checks.append(
            Check(
                area,
                "second snapshot appended",
                snap.status in ("succeeded", "partial") and len(two) == len(per_video) > 0,
                f"{len(two)}/{len(per_video)} videos have ≥2 snapshots with distinct timestamps",
            )
        )
        n_videos = _q1(
            db, "SELECT count(*) FROM youtube_video WHERE list_contains(?, video_id)", [ids]
        )[0]
        checks.append(
            Check(
                area,
                "video dimension not duplicated",
                n_videos == len(set(ids)),
                f"{n_videos} rows for {len(set(ids))} ids",
            )
        )

        target = _q1(
            db,
            """SELECT video_id FROM youtube_video_snapshot
                             WHERE list_contains(?, video_id) AND comment_count > 0
                             ORDER BY collected_at DESC, comment_count DESC LIMIT 1""",
            [ids],
        )
        if target is None:
            checks.append(
                Check(
                    area,
                    "comments collected",
                    "SKIPPED",
                    "no chart video reports comments; comment path not exercised",
                )
            )
        else:
            vid = target[0]
            c1 = collector.comments(vid, max_pages=1)
            run_ids.append(c1.run_id)
            disabled = _q1(
                db,
                "SELECT count(*) FROM data_quality_result WHERE run_id = ? "
                "AND check_name = 'comments_disabled'",
                [c1.run_id],
            )[0]
            if disabled:
                checks.append(
                    Check(
                        area,
                        "comments collected",
                        "SKIPPED",
                        f"comments disabled on {vid}; comment path not exercised",
                    )
                )
            else:
                checks.append(
                    Check(
                        area,
                        "comments collected",
                        c1.status == "succeeded" and c1.inserted > 0,
                        f"run status={c1.status}, {c1.inserted} comments stored",
                    )
                )
                before = {
                    r[0]
                    for r in db.conn.execute(
                        "SELECT comment_id FROM youtube_comment WHERE video_id = ?", [vid]
                    ).fetchall()
                }
                c2 = collector.comments(vid, max_pages=1)
                run_ids.append(c2.run_id)
                c2_ids = _comment_ids(_payloads(db, [c2.run_id], "commentThreads.list"))
                after = _q1(db, "SELECT count(*) FROM youtube_comment WHERE video_id = ?", [vid])[0]
                overlap, expected = len(before & c2_ids), len(before | c2_ids)
                if c2.status != "succeeded":
                    result: bool | str = False
                elif overlap == 0:
                    result = "SKIPPED"
                else:
                    result = after == expected
                checks.append(
                    Check(
                        area,
                        "comment re-collection idempotent",
                        result,
                        f"{overlap} comments seen again; rows {len(before)}→{after} "
                        f"(expected {expected}); second run status={c2.status}",
                    )
                )
    except (YouTubeApiError, QuotaBudgetExceeded) as exc:
        checks.append(Check(area, "API call", False, str(exc)))
        return checks

    leaked = _q1(
        db,
        "SELECT count(*) FROM raw_api_response WHERE list_contains(?, run_id) "
        "AND (contains(payload, ?) OR contains(request_params, ?))",
        [run_ids, api_key, api_key],
    )[0]
    checks.append(
        Check(area, "raw responses free of API key", leaked == 0, f"{leaked} rows contain the key")
    )
    comment_payloads = _payloads(db, run_ids, "commentThreads.list")
    if comment_payloads:
        authors = sum(_author_keys(b) for b in comment_payloads)
        checks.append(
            Check(
                area,
                "comment author identity not stored",
                authors == 0,
                f"{authors} author* keys in {len(comment_payloads)} comment payloads",
            )
        )
    else:
        checks.append(
            Check(
                area,
                "comment author identity not stored",
                "SKIPPED",
                "no comment payloads stored in this run",
            )
        )
    raw_n = _q1(
        db, "SELECT count(*) FROM raw_api_response WHERE list_contains(?, run_id)", [run_ids]
    )[0]
    ledger_n = _q1(
        db, "SELECT count(*) FROM youtube_quota_ledger WHERE list_contains(?, run_id)", [run_ids]
    )[0]
    checks.append(
        Check(
            area,
            "every request recorded in quota ledger",
            ledger_n >= raw_n > 0,
            f"{ledger_n} ledger entries, {raw_n} stored responses",
        )
    )
    return checks


# ----------------------------------------------------------------------------- quality + report
def validate_quality(db: Database) -> list[Check]:
    summary = run_checks(db, run_id="validate-live")
    errors = {c.name for c in CHECKS if c.severity == "error"}
    failing = {k: v for k, v in summary.items() if k in errors and v}
    warnings = {k: v for k, v in summary.items() if k not in errors and v}
    detail = f"errors={failing or 'none'}; warnings={warnings or 'none'}"
    return [Check("quality", "cross-table checks have no errors", not failing, detail)]


# ----------------------------------------------------------------------------- analytics (M2)
_AREA_ANALYTICS = "analytics"
_STITCH_DOCUMENTED_REFUSALS = (
    "insufficient_overlap",
    "inconsistent_ratio",
    "resolution_mismatch",
    "unknown_series",
)
_N_POINTS = re.compile(r"n_points=(\d+)")


def _fmt(x: float | None) -> str:
    return "undefined" if x is None else f"{x:.3f}"


def _check_all_labelled(db: Database, ruleset) -> Check:
    name = "every related query labelled"
    total = _q1(db, "SELECT count(*) FROM google_trends_related_query")[0]
    if total == 0:
        return Check(_AREA_ANALYTICS, name, "SKIPPED", "no related-query rows; nothing to label")
    missing = _q1(
        db,
        "SELECT count(*) FROM google_trends_related_query r WHERE NOT EXISTS ("
        "SELECT 1 FROM search_intent_label l WHERE l.raw_file_id = r.raw_file_id "
        "AND l.list_kind = r.list_kind AND l.rank = r.rank AND l.ruleset_version = ?)",
        [ruleset.effective_version],
    )[0]
    return Check(
        _AREA_ANALYTICS,
        name,
        missing == 0,
        f"verifies that labels exist for ruleset {ruleset.effective_version} after the analyze step "
        f"(not an independent audit): {missing} of {total} related rows lack a label",
    )


def _stored_signals(db: Database, ruleset) -> list[tuple]:
    return db.conn.execute(
        "SELECT signal_id, series_id, raw_file_ids, evidence_json FROM trend_signal "
        "WHERE ruleset_version = ? AND series_method_version = ? ORDER BY signal_id",
        [ruleset.effective_version, signals_mod.SERIES_METHOD_VERSION],
    ).fetchall()


def _check_signal_traceability(db: Database, sigs: list[tuple]) -> Check:
    name = "signals trace to raw files"
    if not sigs:
        return Check(_AREA_ANALYTICS, name, "SKIPPED", "no signals stored")
    raw_ids = {r[0] for r in db.conn.execute("SELECT raw_file_id FROM raw_file").fetchall()}
    series_ids = {
        r[0] for r in db.conn.execute("SELECT series_id FROM google_trends_series").fetchall()
    }
    bad_raw = sum(1 for _, _, ids, _ in sigs if not ids or any(i not in raw_ids for i in ids))
    bad_series = sum(1 for _, sid, _, _ in sigs if sid not in series_ids)
    return Check(
        _AREA_ANALYTICS,
        name,
        bad_raw == 0 and bad_series == 0,
        f"{len(sigs)} signals; {bad_raw} reference a missing raw file; "
        f"{bad_series} reference a missing series",
    )


def _check_report_privacy(db: Database, ruleset) -> Check:
    name = "no related-query text in signals report"
    n_related = _q1(db, "SELECT count(*) FROM google_trends_related_query")[0]
    n_signals = _q1(
        db,
        "SELECT count(*) FROM trend_signal WHERE ruleset_version = ? AND series_method_version = ?",
        [ruleset.effective_version, signals_mod.SERIES_METHOD_VERSION],
    )[0]
    if n_related == 0 or n_signals == 0:
        return Check(
            _AREA_ANALYTICS,
            name,
            "SKIPPED",
            f"nothing to check ({n_related} related rows, {n_signals} signals)",
        )
    text = signals_mod.render_signals_report(db, ruleset).lower()
    keywords = [
        k.lower()
        for (k,) in db.conn.execute("SELECT DISTINCT keyword FROM trend_signal").fetchall()
    ]
    strings: set[str] = set()
    n_rows = 0
    for (query,) in db.conn.execute("SELECT query FROM google_trends_related_query").fetchall():
        n_rows += 1
        for cand in (query, normalize_query(query)):
            cand = (cand or "").strip().lower()
            if len(cand) >= 3:
                strings.add(cand)
    # A string that is part of a series keyword is legitimately in the report (the keyword is shown).
    exempt = {s for s in strings if any(s in k for k in keywords)}
    found = sum(1 for s in strings - exempt if s in text)
    return Check(
        _AREA_ANALYTICS,
        name,
        found == 0,
        f"{len(strings) - len(exempt)} distinct strings (raw and normalised, length >= 3) from "
        f"{n_rows} related rows checked against the report; {len(exempt)} skipped as part of a "
        f"series keyword; {found} found in the report",
    )


def _check_incomplete_excluded(db: Database, sigs: list[tuple]) -> Check:
    name = "incomplete points excluded"
    flagged: dict[str, set[str]] = {}
    for (key,) in db.conn.execute(
        "SELECT entity_key FROM data_quality_result WHERE check_name = 'possibly_incomplete_period'"
    ).fetchall():
        sid, _, day = (key or "").rpartition("@")
        flagged.setdefault(sid, set()).add(day)
    existing = {
        r[0] for r in db.conn.execute("SELECT series_id FROM google_trends_series").fetchall()
    }
    flagged = {sid: d for sid, d in flagged.items() if sid in existing}
    if not flagged:
        return Check(
            _AREA_ANALYTICS, name, "SKIPPED", "no series has possibly_incomplete_period flags"
        )
    by_series = {sid: ev for _, sid, _, ev in sigs}
    problems = []
    for sid, days in sorted(flagged.items()):
        expected = _q1(
            db,
            "SELECT count(DISTINCT o.period_start) FROM google_trends_observation o "
            "WHERE o.series_id = ? AND (o.value_index IS NOT NULL OR o.is_below_one) "
            "AND CAST(o.period_start AS VARCHAR) <> ALL(?)",
            [sid, sorted(days)],
        )[0]
        ev = by_series.get(sid)
        m = _N_POINTS.search(json.loads(ev)[1]) if ev else None
        if m is None:
            problems.append(f"{sid[:8]}: no stored signal")
        elif int(m.group(1)) != expected:
            problems.append(f"{sid[:8]}: stored n_points={m.group(1)}, expected {expected}")
    n_days = sum(len(d) for d in flagged.values())
    detail = f"{len(flagged)} series with {n_days} flagged points; "
    detail += (
        "stored n_points equals the independently counted usable points"
        if not problems
        else ("; ".join(problems))
    )
    return Check(_AREA_ANALYTICS, name, not problems, detail)


def _check_intent_evaluation(
    db: Database, ruleset, gold_path: Path | None, info: dict | None = None
) -> Check:
    name = "intent evaluation target (product demand precision >= 0.90)"
    if gold_path is None:
        return Check(_AREA_ANALYTICS, name, "SKIPPED", "no manually labelled gold set supplied")
    try:
        ev = analytics_store.evaluate_gold(db, ruleset, gold_path)
    except analytics_store.GoldError as exc:
        return Check(_AREA_ANALYTICS, name, False, f"gold file unusable: {exc}")
    if info is not None:
        info["annotators"] = ev.annotators
    detail = (
        f"precision={_fmt(ev.precision)} recall={_fmt(ev.recall)} "
        f"n_gold_positive={ev.n_gold_positive} n_predicted_positive={ev.n_predicted_positive} "
        f"n_evaluated={len(ev.matched)} (of {len(ev.gold)} gold rows) "
        f"source_exports={len(ev.sources)} "
        f"annotators={', '.join(ev.annotators) if ev.annotators else '(not stated)'}; "
        f"verdict: {ev.verdict}"
    )
    if not ev.human_verified:
        # D27 gate: the target only counts against human-verified gold labels.
        result: bool | str = "SKIPPED"
        detail += f"; gold labels not fully human-verified ({ev.n_unverified} AI/unattributed rows)"
    elif ev.verdict.startswith("INSUFFICIENT"):
        result = "SKIPPED"
    else:
        result = ev.verdict == "MET"
    return Check(_AREA_ANALYTICS, name, result, detail)


def _check_stitching(db: Database) -> Check:
    name = "historical stitching (overlap method)"
    groups: dict[tuple, list] = {}
    for s in analytics_store.all_series(db):
        groups.setdefault((s.keyword, s.geo_code, s.time_resolution, s.search_property), []).append(
            s
        )
    pairs = [
        (a, b)
        for members in groups.values()
        for a, b in itertools.combinations(members, 2)
        if a.raw_file_id != b.raw_file_id
    ]
    if not pairs:
        return Check(
            _AREA_ANALYTICS,
            name,
            "SKIPPED",
            "fewer than 2 exports of the same keyword/geo/resolution; historical stitching not "
            "exercised on genuine data",
        )
    outcomes, ok = [], True
    for a, b in pairs:
        label = f"{a.series_id[:8]}+{b.series_id[:8]}"
        try:
            pts, ev = analytics_store.stitch_series_evidence(db, a.series_id, b.series_id)
            outcomes.append(
                f"{label}: stitched ({len(pts)} points; overlap {ev.n_ratios}/{ev.n_shared_dates} periods "
                f"{ev.first}..{ev.last}; ratio={ev.ratio:.4f}; cv={ev.cv:.4f} <= {ev.max_cv})"
            )
        except Exception as exc:
            if not isinstance(exc, StitchRefused):
                ok = False
                outcomes.append(f"{label}: FAILED ({type(exc).__name__})")
                continue
            documented = exc.reason in _STITCH_DOCUMENTED_REFUSALS
            ok = ok and documented
            outcomes.append(
                f"{label}: refused ({exc.reason})"
                + ("" if documented else " [UNDOCUMENTED REASON]")
            )
    return Check(_AREA_ANALYTICS, name, ok, f"{len(pairs)} pairs: " + "; ".join(outcomes))


def validate_analytics(
    db: Database, *, rules_path: Path, gold_path: Path | None, info: dict | None = None
) -> list[Check]:
    """Run the `nextrend analyze` pipeline on the stored data, then verify its results.

    No query text is ever placed in a check detail.
    """
    ruleset = load_ruleset(rules_path)
    try:
        signals_mod.analyze_all(db, ruleset)  # classify_related + derive/store signals
    except Exception as exc:  # report, never hide
        return [
            Check(_AREA_ANALYTICS, "analysis pipeline runs", False, f"{type(exc).__name__} raised")
        ]
    sigs = _stored_signals(db, ruleset)
    return [
        _check_all_labelled(db, ruleset),
        _check_signal_traceability(db, sigs),
        _check_report_privacy(db, ruleset),
        _check_incomplete_excluded(db, sigs),
        _check_intent_evaluation(db, ruleset, gold_path, info),
        _check_stitching(db),
    ]


def render_report(checks: list[Check], *, data_label: str, inputs: dict[str, str]) -> str:
    counts = {s: sum(c.status == s for c in checks) for s in ("PASS", "FAIL", "SKIPPED")}
    verdict = "FAILED" if counts["FAIL"] else ("INCOMPLETE" if counts["SKIPPED"] else "COMPLETE")
    lines = [
        "# NexTrend — Live Data Validation Report",
        "",
        f"- **Data:** {data_label}",
        *[f"- **{k}:** {v}" for k, v in inputs.items()],
        f"- **Result:** {verdict}: {counts['PASS']} passed, {counts['FAIL']} failed, "
        f"{counts['SKIPPED']} skipped (skipped is not a pass)",
        "",
        "| area | check | result | detail |",
        "|---|---|---|---|",
    ]
    for c in checks:
        detail = c.detail.replace("|", "/").replace("\n", " ")
        shown = "**FAIL**" if c.status == "FAIL" else c.status
        lines.append(f"| {c.area} | {c.name} | {shown} | {detail} |")
    return "\n".join(lines) + "\n"
