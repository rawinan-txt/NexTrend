"""NexTrend command-line interface.

Exit codes: 0 = success, 1 = data/import failure, 2 = usage, configuration or safety error.
"""

from __future__ import annotations

import argparse
import contextlib
import logging
import sys
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from pathlib import Path

import duckdb

from nextrend import __version__
from nextrend.collectors.basket import BasketError
from nextrend.collectors.youtube.quota import QuotaBudgetExceeded
from nextrend.config.settings import ConfigError, Settings
from nextrend.config.taxonomy import TaxonomyError, load_seeds, resolve_seed_file, sync_seeds
from nextrend.ingestion.google_trends import (
    SEARCH_PROPERTIES,
    SyntheticDataRefused,
    import_related_queries,
    import_timeseries,
)
from nextrend.storage.db import Database, utcnow
from nextrend.validation.quality import build_report, run_checks

DEFAULT_INTENT_RULES = Path(__file__).resolve().parents[3] / "config" / "intent_rules.toml"


class CliError(Exception):
    """User-facing error → exit code 2."""


# ----------------------------------------------------------------------------- helpers
def _print_table(headers: Sequence[str], rows: Sequence[Sequence[object]]) -> None:
    if not rows:
        print("  (none)")
        return
    cells = [[("" if v is None else str(v)) for v in r] for r in rows]
    widths = [max(len(h), *(len(r[i]) for r in cells)) for i, h in enumerate(headers)]
    print("  " + "  ".join(h.ljust(w) for h, w in zip(headers, widths, strict=True)))
    print("  " + "  ".join("-" * w for w in widths))
    for r in cells:
        print("  " + "  ".join(v.ljust(w) for v, w in zip(r, widths, strict=True)))


def _open_db(settings: Settings) -> Database:
    if not settings.database_path.is_file():
        raise CliError(
            f"Database not found at {settings.database_path}. Run `nextrend init-db` first."
        )
    db = Database(settings.database_path)
    db.init_schema()  # idempotent; keeps source registry current
    return db


def _youtube_collector(settings: Settings, db: Database):
    # Imported lazily so offline commands never touch the HTTP stack.
    from nextrend.collectors.youtube.client import YouTubeClient
    from nextrend.collectors.youtube.service import YouTubeCollector

    settings.require_youtube_enabled()
    client = YouTubeClient(settings.require_youtube_key(), _ledger(settings, db))
    return YouTubeCollector(db, client)


def _ledger(settings: Settings, db: Database):
    from nextrend.collectors.youtube.quota import QuotaLedger

    return QuotaLedger(
        db,
        unit_budget=settings.youtube_daily_unit_budget,
        search_budget=settings.youtube_daily_search_budget,
        search_model=settings.youtube_search_quota_model,
    )


def _report_result(res) -> int:
    print(
        f"run {res.run_id}: {res.status} — seen {res.seen}, inserted {res.inserted}, "
        f"rejected {res.rejected}"
    )
    for m in res.messages:
        print(f"  • {m}")
    if res.rejected:
        print("  → details: `nextrend quality-report`")
    return 1 if res.status == "failed" else 0


# ----------------------------------------------------------------------------- commands
def cmd_init_db(args, settings: Settings) -> int:
    with Database(settings.database_path) as db:
        db.init_schema()
        print(f"Database ready at {settings.database_path} (schema v{db.schema_version()})")
    return 0


def cmd_config_check(args, settings: Settings) -> int:
    print("NexTrend configuration")
    for k, v in settings.describe().items():
        print(f"  {k}: {v}")
    print(f"  database_initialised: {settings.database_path.is_file()}")
    print(f"  seed_file: {resolve_seed_file()}")
    if not settings.youtube_enabled:
        print(
            "\nYouTube integration: deferred from the MVP and disabled (unverified against the "
            "live API). Set NEXTREND_ENABLE_YOUTUBE=1 to use it experimentally."
        )
    elif not settings.has_youtube_credentials:
        print("\nYouTube enabled but YOUTUBE_API_KEY is not set; YouTube commands will refuse.")
    print("Offline commands (Google Trends CSV import, runs, quality-report, coverage) work.")
    return 0


def cmd_seeds_sync(args, settings: Settings) -> int:
    path = resolve_seed_file(args.file)
    with _open_db(settings) as db:
        n = sync_seeds(db, load_seeds(path))
    print(f"Synced {n} seed topics from {path} (origin='seed', analyst-defined).")
    return 0


def cmd_seeds_list(args, settings: Settings) -> int:
    seeds = load_seeds(resolve_seed_file(args.file))
    _print_table(
        ["id", "category", "query (primary alias)", "aliases"],
        [
            (s.id, s.category, s.primary_query, ", ".join(s.aliases_th + s.aliases_en))
            for s in seeds
        ],
    )
    return 0


def cmd_trends_timeseries(args, settings: Settings) -> int:
    with _open_db(settings) as db:
        return _report_result(
            import_timeseries(
                db, settings, Path(args.file), geo=args.geo, search_property=args.property
            )
        )


def cmd_trends_related(args, settings: Settings) -> int:
    with _open_db(settings) as db:
        return _report_result(
            import_related_queries(
                db, settings, Path(args.file), keyword=args.keyword, geo=args.geo
            )
        )


def cmd_yt_discover(args, settings: Settings) -> int:
    with _open_db(settings) as db:
        col = _youtube_collector(settings, db)
        if (
            args.topic
            and not db.conn.execute(
                "SELECT 1 FROM dim_topic WHERE topic_id = ?", [args.topic]
            ).fetchone()
        ):
            raise CliError(
                f"Unknown topic {args.topic!r}. Run `nextrend seeds sync` or check the id."
            )
        after = (
            datetime.strptime(args.published_after, "%Y-%m-%d") if args.published_after else None
        )
        return _report_result(
            col.discover(
                args.query,
                max_results=args.max,
                topic_id=args.topic,
                published_after=after,
                order=args.order,
            )
        )


def cmd_yt_discover_seeds(args, settings: Settings) -> int:
    seeds = load_seeds(resolve_seed_file(args.file))
    if args.category:
        seeds = [s for s in seeds if s.category == args.category]
    worst = 0
    with _open_db(settings) as db:
        sync_seeds(db, seeds)
        col = _youtube_collector(settings, db)
        for s in seeds:
            print(f"[{s.category}] {s.id}: {s.primary_query}")
            try:
                worst = max(
                    worst,
                    _report_result(
                        col.discover(s.primary_query, max_results=args.max_per_query, topic_id=s.id)
                    ),
                )
            except QuotaBudgetExceeded as exc:
                print(f"  stopped: {exc}")
                break
    return worst


def cmd_yt_chart(args, settings: Settings) -> int:
    with _open_db(settings) as db:
        return _report_result(
            _youtube_collector(settings, db).chart(
                max_results=args.max, video_category_id=args.category_id
            )
        )


def cmd_yt_snapshot(args, settings: Settings) -> int:
    with _open_db(settings) as db:
        return _report_result(_youtube_collector(settings, db).snapshot(args.video_id or None))


def cmd_yt_comments(args, settings: Settings) -> int:
    with _open_db(settings) as db:
        col = _youtube_collector(settings, db)
        worst = 0
        for vid in dict.fromkeys(args.video_id):
            try:
                worst = max(worst, _report_result(col.comments(vid, max_pages=args.max_pages)))
            except QuotaBudgetExceeded as exc:
                print(f"stopped before {vid}: {exc}")
                return max(worst, 1)
        return worst


def cmd_yt_quota(args, settings: Settings) -> int:
    with _open_db(settings) as db:
        led = _ledger(settings, db)
        print(f"YouTube quota (Pacific-time day; model={settings.youtube_search_quota_model})")
        _print_table(
            ["bucket", "used", "budget", "remaining"],
            [(b, v["used"], v["budget"], v["remaining"]) for b, v in led.summary().items()],
        )
    return 0


def cmd_yt_purge(args, settings: Settings) -> int:
    from nextrend.collectors.youtube.service import purge_youtube

    days = args.days if args.days is not None else settings.youtube_retention_days
    if not 1 <= days <= 30:
        raise CliError("--days must be between 1 and 30 (YouTube API Services storage limit).")
    with _open_db(settings) as db:  # no API access needed
        counts = purge_youtube(db, now=utcnow(), retention_days=days, dry_run=args.dry_run)
    verb = "Would delete" if args.dry_run else "Deleted"
    print(f"{verb} YouTube rows not refreshed within {days} days:")
    _print_table(["table", "rows"], sorted(counts.items()))
    return 0


def cmd_runs(args, settings: Settings) -> int:
    with _open_db(settings) as db:
        rows = db.conn.execute(
            "SELECT started_at, source_id, run_type, status, records_seen, records_inserted, "
            "records_rejected, left(coalesce(error_message, ''), 60), run_id "
            "FROM ingestion_run ORDER BY started_at DESC LIMIT ?",
            [args.limit],
        ).fetchall()
    print("Ingestion history (UTC, newest first)")
    _print_table(
        ["started_at", "source", "type", "status", "seen", "ins", "rej", "error", "run_id"],
        [(str(r[0])[:19], *r[1:]) for r in rows],
    )
    return 0


def cmd_quality(args, settings: Settings) -> int:
    with _open_db(settings) as db:
        summary = run_checks(db, run_id="quality-report")
        report = build_report(db, check_summary=summary)
    if args.output:
        Path(args.output).write_text(report, encoding="utf-8")
        print(f"Report written to {args.output}")
    else:
        print(report)
    return 0


def cmd_coverage(args, settings: Settings) -> int:
    with _open_db(settings) as db:
        q = db.conn.execute
        print(
            "Sources (honest status: manual = implemented and live-validated; deferred = "
            "implemented, disabled, unverified; planned/restricted = not connected)"
        )
        _print_table(
            ["source", "status", "runs", "last_run (UTC)"],
            q("""SELECT s.source_id, s.status, count(r.run_id), max(r.started_at)
                 FROM dim_source s LEFT JOIN ingestion_run r USING (source_id)
                 GROUP BY ALL ORDER BY s.status, s.source_id""").fetchall(),
        )
        print("\nGoogle Trends series (each export independently normalised — not comparable)")
        _print_table(
            ["geo", "resolution", "property", "series", "observations", "first", "last"],
            q("""SELECT s.geo_code, s.time_resolution, s.search_property, count(DISTINCT s.series_id),
                        count(o.period_start), min(s.period_first), max(s.period_last)
                 FROM google_trends_series s LEFT JOIN google_trends_observation o USING (series_id)
                 GROUP BY ALL ORDER BY 1, 2""").fetchall(),
        )
        rq = q("SELECT list_kind, count(*) FROM google_trends_related_query GROUP BY 1").fetchall()
        print(f"  related queries: {dict(rq) or 'none'}")
        print("\nYouTube (cumulative counters per snapshot; no history before first snapshot)")
        _print_table(
            ["videos", "channels", "snapshots", "comments", "first_collected", "last_collected"],
            [
                q("""SELECT (SELECT count(*) FROM youtube_video), (SELECT count(*) FROM youtube_channel),
                         count(*), (SELECT count(*) FROM youtube_comment),
                         min(collected_at), max(collected_at) FROM youtube_video_snapshot""").fetchone()
            ],
        )
        _print_table(
            ["discovery method", "videos"],
            q(
                "SELECT method, count(DISTINCT video_id) FROM youtube_discovery GROUP BY 1"
            ).fetchall(),
        )
        stale = q(
            "SELECT count(*) FROM youtube_video_snapshot WHERE collected_at < ?",
            [utcnow() - timedelta(days=settings.youtube_retention_days)],
        ).fetchone()[0]
        if stale:
            print(
                f"\n⚠ {stale} YouTube snapshots are older than the {settings.youtube_retention_days}-day "
                "retention window. Review `nextrend youtube purge --dry-run`."
            )
    return 0


def cmd_validate_live(args, settings: Settings) -> int:
    import dataclasses

    from nextrend.validation import live

    if not (args.trends_csv or args.related_csv or args.youtube or args.analytics):
        raise CliError(
            "Nothing to validate. Pass --trends-csv FILE (genuine Thailand export), "
            "and/or --related-csv FILE, and/or --analytics (M2 analytics checks on the data in "
            "the validation database). (--youtube is for the deferred YouTube integration only: "
            "needs NEXTREND_ENABLE_YOUTUBE=1 and YOUTUBE_API_KEY.)"
        )
    if args.youtube:
        settings.require_youtube_enabled()
        settings.require_youtube_key()
    from nextrend.ingestion.google_trends import ensure_importable

    for f in args.trends_csv + args.related_csv:  # fail fast: touch nothing if any input is bad
        ensure_importable(Path(f))
    vdir = Path(args.data_dir) if args.data_dir else settings.data_dir / "validation"
    if vdir.resolve() == settings.data_dir.resolve():
        raise CliError("--data-dir must be a separate validation directory, not the main data dir.")
    vsettings = dataclasses.replace(settings, data_dir=vdir.resolve())
    checks: list = []
    inputs: dict[str, str] = {"validation database": str(vsettings.database_path)}
    with Database(vsettings.database_path) as db:
        db.init_schema()
        for f in args.trends_csv:
            checks += live.validate_trends_timeseries(db, vsettings, Path(f), geo=args.geo)
        for f in args.related_csv:
            checks += live.validate_trends_related(
                db, vsettings, Path(f), keyword=args.keyword, geo=args.geo
            )
        if args.youtube:
            checks += live.validate_youtube(
                db, _youtube_collector(vsettings, db), api_key=settings.require_youtube_key()
            )
            inputs["youtube quota (validation DB ledger only)"] = (
                f"{_ledger(vsettings, db).summary()}. Google counts quota per Cloud project, so "
                "these units also reduce what is left for the main database today."
            )
        if args.analytics:
            if db.conn.execute("SELECT count(*) FROM google_trends_series").fetchone()[0] == 0:
                raise CliError(
                    "--analytics needs Trends data in the validation database; none found. "
                    "Pass --trends-csv (and --related-csv) with genuine exports."
                )
            rules_path, ruleset = _load_rules(args)
            info: dict = {}
            checks += live.validate_analytics(
                db, rules_path=rules_path, gold_path=args.gold, info=info
            )
            inputs["ruleset version"] = f"{ruleset.effective_version} ({rules_path})"
            if args.gold:
                annotators = info.get("annotators")
                inputs["gold file"] = (
                    f"{Path(args.gold).name} (annotators: "
                    f"{', '.join(annotators) if annotators else 'not stated'})"
                )
            else:
                inputs["gold file"] = "none supplied"
        checks += live.validate_quality(db)
    sources = []
    if args.trends_csv or args.related_csv:
        sources.append("genuine Google Trends export(s) supplied by the user")
        inputs["trends files"] = ", ".join(Path(f).name for f in args.trends_csv + args.related_csv)
    if args.analytics:
        sources.append(
            "analytics checks run on the data in the validation database, which is genuine only "
            "if it came from genuine exports"
        )
    if args.youtube:
        sources.append("live YouTube Data API v3 responses")
    inputs["caveat"] = (
        "Genuineness of input files is attested by the operator; NexTrend refuses only files "
        "carrying the synthetic-fixture name or content marker."
    )
    real = args.trends_csv or args.related_csv or args.youtube
    label = ("REAL — " if real else "") + "; ".join(sources)
    report = live.render_report(checks, data_label=label, inputs=inputs)
    out = Path(args.report) if args.report else vdir / "live-validation-report.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(report, encoding="utf-8")
    print(report)
    print(f"Report written to {out}")
    return 0 if all(c.passed for c in checks) else 1


# ----------------------------------------------------------------------------- intent
def _resolve_rules_file(path: Path | None) -> Path:
    if path:
        return path
    local = Path.cwd() / "config" / "intent_rules.toml"
    return local if local.is_file() else DEFAULT_INTENT_RULES


def _load_rules(args):
    from nextrend.analytics.intent import load_ruleset

    path = _resolve_rules_file(args.rules)
    return path, load_ruleset(path)


def cmd_intent_classify(args, settings: Settings) -> int:
    from nextrend.analytics import store

    path, ruleset = _load_rules(args)
    with _open_db(settings) as db:
        n = store.classify_related(db, ruleset)
        total = db.conn.execute(
            "SELECT count(*) FROM search_intent_label WHERE ruleset_version = ?",
            [ruleset.effective_version],
        ).fetchone()[0]
    print(
        f"Ruleset {ruleset.effective_version} ({path}): inserted {n} labels ({total} total for this version)."
    )
    return 0


def _pct(x: float) -> str:
    return f"{x:.3f}"


def cmd_intent_report(args, settings: Settings) -> int:
    from nextrend.analytics import store
    from nextrend.analytics.intent import DEMAND_LABELS, INTENT_LABELS

    _, ruleset = _load_rules(args)
    lines = [
        "# Search-intent report",
        "",
        f"Ruleset version: {ruleset.effective_version}",
        "Labels are rule-based and provisional; Google Trends values are relative indices, "
        "not search volume.",
        "Note: query text is never displayed in reports (privacy, D29); see the local database for "
        "raw rows. Counts and demand share only.",
        "",
    ]
    with _open_db(settings) as db:
        groups = store.report_groups(db, ruleset.effective_version, args.keyword)
        if not groups:
            lines.append(
                "No labels for this ruleset"
                + (f" and keyword {args.keyword!r}" if args.keyword else "")
                + ". Run `nextrend intent classify` first."
            )
        for kw, geo, kind in groups:
            mix = store.intent_mix(
                db,
                keyword=kw,
                geo_code=geo,
                list_kind=kind,
                ruleset_version=ruleset.effective_version,
            )
            denom = sum(n for lab, n in mix.items() if lab != "unknown")
            demand = sum(n for lab, n in mix.items() if lab in DEMAND_LABELS)
            share = f"{demand / denom:.1%} ({demand}/{denom})" if denom else "n/a"
            lines += [f"## {kw} | {geo} | {kind}", ""]
            lines += [f"- {lab}: {mix[lab]}" for lab in INTENT_LABELS if lab in mix]
            lines += [f"- demand share (excl. unknown): {share}", ""]
            lines.append("")
    text = "\n".join(lines)
    print(text)
    if args.output:
        out = Path(args.output)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        print(f"Report written to {out}")
    return 0


def cmd_intent_evaluate(args, settings: Settings) -> int:
    """Compare gold labels with predictions.

    Predictions are recomputed in memory with the given ruleset from the stored related-query
    rows; they are independent of whatever is in ``search_intent_label``. Never prints query text.
    """
    from nextrend.analytics import store
    from nextrend.analytics.intent import DEMAND_LABELS, INTENT_LABELS

    _, ruleset = _load_rules(args)
    try:  # validate the gold file before touching the database
        gold_rows, gold_annotators, n_unverified = store.load_gold_detail(args.gold)
    except store.GoldError as exc:
        raise CliError(str(exc)) from exc
    with _open_db(settings) as db:
        ev = store.evaluate_loaded(db, ruleset, gold_rows, gold_annotators, n_unverified)
    gold, pred, matched, sources = ev.gold, ev.pred, ev.matched, ev.sources

    def ratio(num: int, den: int) -> str:
        return _pct(num / den) if den else "undefined"

    unmatched = len(gold) - len(matched)
    print(f"Ruleset version: {ruleset.effective_version}")
    print(
        f"Predictions are recomputed in memory with ruleset {ruleset.effective_version}, independent of "
        "stored labels."
    )
    print("Labels are rule-based and provisional. Evaluated against a manually labelled gold set.")
    print(
        f"Coverage: {len(matched)}/{len(gold)} gold rows matched; unmatched gold rows: {unmatched}"
    )
    if unmatched:
        print(
            f"WARNING: coverage is {len(matched) / len(gold):.1%}; {unmatched} gold rows have no "
            "matching related-query row and are excluded from every figure below."
        )
    print(f"Annotators: {', '.join(ev.annotators) if ev.annotators else '(not stated)'}")
    if ev.human_verified:
        print("labels: human-verified")
    else:
        print(
            f"labels: NOT human-verified ({ev.n_unverified} AI/unattributed rows; the D27 target "
            "check is not binding until a human labels the gold set)"
        )
    print(f"Source exports: {len(sources)}")
    for s in sources:
        print(f"  {s}")
    rows = []
    for lab in INTENT_LABELS:
        tp = sum(1 for k in matched if pred[k] == lab and gold[k] == lab)
        npred = sum(1 for k in matched if pred[k] == lab)
        ngold = sum(1 for k in matched if gold[k] == lab)
        rows.append((lab, ratio(tp, npred), ratio(tp, ngold), ngold))
    print("Per-label:")
    _print_table(["label", "precision", "recall", "support"], rows)
    print(
        f"Aggregate product demand ({' + '.join(sorted(DEMAND_LABELS))}): "
        f"precision={ratio(ev.n_tp, ev.n_predicted_positive)} "
        f"recall={ratio(ev.n_tp, ev.n_gold_positive)} n_gold_positive={ev.n_gold_positive} "
        f"n_predicted_positive={ev.n_predicted_positive} n_evaluated={len(matched)}"
    )
    print(f"Verdict vs D27 target (product demand precision >= 0.90): {ev.verdict}")
    return 0


def cmd_intent_gold_template(args, settings: Settings) -> int:
    """Write a blank gold CSV (with query text, for the human labeller) under the data dir.

    stdout carries counts and the path only; the query text never reaches a report (D29).
    """
    import csv

    from nextrend.analytics import store

    out = Path(args.output).resolve()
    if not out.is_relative_to(settings.data_dir.resolve()):
        raise CliError(
            "gold templates contain raw query text and must be written under the data directory"
        )
    existing: set = set()
    if args.existing and not args.all:
        try:
            existing = set(store.load_gold(args.existing)[0])
        except store.GoldError as exc:
            raise CliError(str(exc)) from exc
    with _open_db(settings) as db:
        rows = db.conn.execute(
            "SELECT raw_file_id, list_kind, rank, query FROM google_trends_related_query "
            "ORDER BY raw_file_id, list_kind, rank"
        ).fetchall()
    todo = [r for r in rows if (r[0], r[1], int(r[2])) not in existing]
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["raw_file_id", "list_kind", "rank", "query", "label", "annotator"])
        for f, k, n, q in todo:
            w.writerow([f, k, n, q, "", ""])
    print(
        f"Gold template: {len(todo)} rows written ({len(rows)} related rows, "
        f"{len(rows) - len(todo)} already in the existing gold file)."
    )
    print(f"Path: {out}")
    print("Fill in label and annotator (a human name). Query text is only in that file.")
    return 0


# ----------------------------------------------------------------------------- signals
def cmd_analyze(args, settings: Settings) -> int:
    from nextrend.analytics import signals

    path, ruleset = _load_rules(args)
    with _open_db(settings) as db:
        n = signals.analyze_all(db, ruleset)
    print(f"Ruleset {ruleset.effective_version} ({path}): stored {n} signals.")
    return 0


def cmd_signals(args, settings: Settings) -> int:
    from nextrend.analytics import signals

    _, ruleset = _load_rules(args)
    with _open_db(settings) as db:
        text = signals.render_signals_report(db, ruleset)
    print(text)
    if args.output:
        out = Path(args.output)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n", encoding="utf-8")
    return 0


def cmd_history(args, settings: Settings) -> int:
    from nextrend.analytics import series as series_mod
    from nextrend.analytics import stitch as stitch_mod
    from nextrend.analytics import store

    with _open_db(settings) as db:
        try:
            points, ev = store.stitch_series_evidence(db, args.series_a, args.series_b)
        except stitch_mod.StitchRefused as exc:
            print(f"Stitch refused: {exc.reason}")
            return 1
    summary = series_mod.summarize(points)
    dates = sorted(p.period_start for p in points)
    print(
        f"Stitched history, relative to series A's scale; method {stitch_mod.METHOD} "
        f"v{stitch_mod.VERSION}"
    )
    print(f"Points: {len(points)}; span: {dates[0]} to {dates[-1]}" if dates else "Points: 0")
    print(
        f"Overlap: {ev.n_shared_dates} shared periods ({ev.first} to {ev.last}), {ev.n_ratios} used for the "
        f"ratio; skipped: {ev.n_skipped_incomplete} incomplete, {ev.n_skipped_zero_or_missing} zero/missing; "
        f"minimum {ev.min_overlap}"
    )
    print(
        f"Scaling: B x ratio={ev.ratio:.4f} (median of A/B; range {ev.ratio_min:.4f}-{ev.ratio_max:.4f}); "
        f"cv={ev.cv:.4f} (refusal above {ev.max_cv}); A's values are kept where both exist"
    )
    print(
        f"Summary ({series_mod.METHOD} v{series_mod.VERSION}): status={summary.status}; "
        f"usable points={summary.n_points}; baseline={summary.baseline}; latest={summary.latest}; "
        f"direction={summary.direction}; slope={summary.slope_per_period}; "
        f"p_value={summary.p_value}; robust_spread={summary.robust_spread}; "
        f"spikes={len(summary.spikes)}"
    )
    if summary.reasons:
        print("Reasons: " + ", ".join(summary.reasons))
    print("Google Trends values are relative indices, not search volume.")
    return 0


# ----------------------------------------------------------------------------- keyword basket
def cmd_basket_fetch(args, settings: Settings) -> int:
    from nextrend.collectors import basket as bk

    basket = bk.load_basket(args.file)
    settings.database_path.parent.mkdir(parents=True, exist_ok=True)
    with Database(settings.database_path) as db:
        db.init_schema()
    print(
        f"ตะกร้าคีย์เวิร์ด {len(basket.keywords)} คำ (anchor: {basket.anchor}), "
        f"Google Trends {basket.geo}, {basket.timeframe}, property={args.property}"
    )
    res = bk.run_fetch(
        lambda: duckdb.connect(str(settings.database_path)),
        basket,
        bk.PytrendsFetcher(),
        prop=args.property,
        limit=args.limit,
        max_age_days=args.max_age_days,
        delay=(args.min_delay, args.max_delay),
        raw_dir=settings.raw_dir,
    )
    print(
        f"เสร็จรอบนี้: เก็บ {res.stored}/{res.planned} ชุด, ล้มเหลว {res.failed}, "
        f"ข้ามคำที่เพิ่งดึงไป {res.skipped_recent} คำ"
    )
    if res.rate_limited:
        print("Google จำกัดความถี่ (429): รอสัก 30-60 นาทีแล้วรันคำสั่งเดิมอีกครั้ง ระบบจะทำต่อจากที่ค้าง")
        return 3
    return 0 if res.failed == 0 else 1


def cmd_basket_show(args, settings: Settings) -> int:
    from nextrend.analytics import opportunity as op
    from nextrend.collectors import basket as bk

    basket = bk.load_basket(args.file)
    meta = {
        k.text: op.KeywordMeta(
            k.group_id, k.group_name, k.category, k.category_name, k.gender, k.ages
        )
        for k in basket.keywords
    }
    with _open_db(settings) as db:
        series = bk.latest_series(db.conn, args.property)
    stats = [s for s in op.compute_stats(series, meta) if s.keyword in meta]
    if args.category:
        stats = [s for s in stats if s.meta.category == args.category]
    if not stats:
        print("ยังไม่มีข้อมูล รัน `nextrend basket fetch` ก่อน")
        return 0
    rows = []
    for i, s in enumerate(op.rank(stats, args.sort)[: args.top], 1):
        mom = "" if s.momentum is None else f"{s.momentum:+.0%}"
        peak = op.MONTH_TH[s.peak_month] if s.peak_month else "-"
        rows.append([str(i), s.keyword, s.meta.category_name, f"{s.level:.1f}", mom,
                     op.STATUS_TH[s.status], peak])  # fmt: skip
    _print_table(["#", "keyword", "หมวด", "ความนิยม", "โมเมนตัม", "สถานะ", "พีค"], rows)
    return 0


def cmd_basket_publish(args, settings: Settings) -> int:
    from nextrend.collectors import basket as bk

    out = args.out or bk.PUBLISHED_DIR
    with Database(settings.database_path) as db:
        db.init_schema()
        n_b, n_r = bk.publish(db.conn, out)
    print(f"เขียนไฟล์ข้อมูลเผยแพร่แล้ว: {n_b} ชุด, {n_r} แถว -> {out}")
    return 0


def cmd_basket_load_published(args, settings: Settings) -> int:
    from nextrend.collectors import basket as bk

    src = args.src or bk.PUBLISHED_DIR
    if not bk.has_published(src):
        print(f"ยังไม่มีไฟล์ข้อมูลเผยแพร่ที่ {src} (ข้าม)")
        return 0
    settings.database_path.parent.mkdir(parents=True, exist_ok=True)
    with Database(settings.database_path) as db:
        db.init_schema()
        added = bk.load_published(db.conn, src)
    print(f"นำเข้าข้อมูลเผยแพร่: เพิ่ม {added} ชุดใหม่")
    return 0


# ----------------------------------------------------------------------------- parser
def cmd_trending_fetch(args, settings: Settings) -> int:
    from nextrend.collectors import trending_rss as tr

    settings.database_path.parent.mkdir(parents=True, exist_ok=True)
    with Database(settings.database_path) as db:
        db.init_schema()  # additive migration to schema v4 on first use
    try:
        # the database is not held during the HTTP request (dashboard sessions stay readable)
        res = tr.fetch_with_short_locks(lambda: Database(settings.database_path))
    except tr.TooSoon as exc:
        print(f"not refreshed: {exc}")
        return 3
    except tr.FeedError as exc:
        print(
            f"error: refresh failed ({exc}); previously stored trends are unchanged.",
            file=sys.stderr,
        )
        return 2
    if res.status == "unchanged":
        print(
            f"Google Trends Trending Now (TH): {res.n_items} items, unchanged since the last snapshot."
        )
    else:
        print(
            f"Google Trends Trending Now (TH): stored {res.n_items} items (snapshot {res.snapshot_id[:8]})."
        )
    return 0


def cmd_trending_show(args, settings: Settings) -> int:
    with _open_db(settings) as db:
        row = db.conn.execute(
            "SELECT snapshot_id, fetched_at FROM trending_snapshot ORDER BY fetched_at DESC LIMIT 1"
        ).fetchone()
        if not row:
            print("No trending snapshot yet. Run `nextrend trending fetch`.")
            return 0
        items = db.conn.execute(
            "SELECT position, title, approx_traffic, started_at FROM trending_item "
            "WHERE snapshot_id = ? ORDER BY position",
            [row[0]],
        ).fetchall()
    print(f"Google Trends Trending Now, Thailand, fetched {row[1]:%Y-%m-%d %H:%M} UTC (feed order)")
    _print_table(
        ["#", "topic", "searches (Google bucket)", "started (UTC)"],
        [[str(p), t, a or "", f"{s:%Y-%m-%d %H:%M}" if s else ""] for p, t, a, s in items],
    )
    return 0


def dashboard_command(port: int) -> list[str]:
    """The streamlit command line: localhost only, no telemetry, bundled fonts (D36, D40)."""
    from nextrend.dashboard import theme

    app = Path(__file__).resolve().parents[1] / "dashboard" / "app.py"
    t = theme.TOKENS
    return [
        sys.executable, "-m", "streamlit", "run", str(app),
        "--server.address", "127.0.0.1",
        "--server.port", str(port),
        "--server.headless", "true",
        "--server.enableStaticServing", "true",
        "--browser.gatherUsageStats", "false",
        "--client.toolbarMode", "viewer",  # no Deploy button: local only, never deployed
        "--client.showErrorDetails", "none",  # tracebacks go to the console, not the browser
        "--theme.base", "light",
        "--theme.primaryColor", t["primary"],
        "--theme.backgroundColor", t["background"],
        "--theme.secondaryBackgroundColor", t["surface"],
        "--theme.textColor", t["text"],
    ]  # fmt: skip


def cmd_dashboard(args, settings: Settings) -> int:
    import importlib.util
    import subprocess

    if importlib.util.find_spec("streamlit") is None:
        raise CliError(
            'the dashboard needs its extra: uv sync --extra dashboard (or pip install "nextrend[dashboard]")'
        )
    if not settings.database_path.is_file():
        print(
            f"note: no database at {settings.database_path}; the dashboard will show empty states."
        )
    print(
        f"NexTrend dashboard (read-only) on http://127.0.0.1:{args.port} using {settings.data_dir}"
    )
    return subprocess.call(dashboard_command(args.port))  # noqa: S603 - fixed argv, no shell


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="nextrend", description="NexTrend — Spot Trends. Find Opportunities."
    )
    p.add_argument("--version", action="version", version=f"nextrend {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    def add(parent, name: str, fn: Callable, help_: str):
        sp = parent.add_parser(name, help=help_, description=help_)
        sp.set_defaults(func=fn)
        return sp

    add(sub, "init-db", cmd_init_db, "Create/upgrade the local DuckDB database")
    add(sub, "config-check", cmd_config_check, "Validate and show configuration (secrets redacted)")

    seeds = sub.add_parser("seeds", help="Seed topic registry").add_subparsers(
        dest="sub", required=True
    )
    for name, fn, h in (
        ("sync", cmd_seeds_sync, "Load seed topics into the database"),
        ("list", cmd_seeds_list, "Show seed topics"),
    ):
        add(seeds, name, fn, h).add_argument(
            "--file", type=Path, help="seed TOML (default config/seed_topics.toml)"
        )

    trends = sub.add_parser("trends", help="Google Trends CSV import").add_subparsers(
        dest="sub", required=True
    )
    t = add(
        trends, "import-timeseries", cmd_trends_timeseries, "Import an 'Interest over time' CSV"
    )
    t.add_argument("file")
    t.add_argument("--geo", help="Declare TH / TH-xx when the file does not state its location")
    t.add_argument("--property", default="web", choices=SEARCH_PROPERTIES)
    r = add(trends, "import-related", cmd_trends_related, "Import a 'Related queries' CSV")
    r.add_argument("file")
    r.add_argument("--keyword", help="Only if the file does not state its keyword (line 2)")
    r.add_argument("--geo", help="Only if the file does not state its location: TH or TH-xx")

    yt = sub.add_parser("youtube", help="YouTube Data API v3").add_subparsers(
        dest="sub", required=True
    )
    d = add(yt, "discover", cmd_yt_discover, "Keyword discovery (regionCode=TH, 1 search call)")
    d.add_argument("--query", required=True)
    d.add_argument("--topic", help="seed topic id to link results to")
    d.add_argument("--max", type=int, default=25, help="1-50 results (default 25)")
    d.add_argument("--published-after", help="YYYY-MM-DD")
    d.add_argument(
        "--order", default="relevance", choices=["relevance", "date", "viewCount", "rating"]
    )
    ds = add(
        yt,
        "discover-seeds",
        cmd_yt_discover_seeds,
        "Discover for each seed topic (1 search call each)",
    )
    ds.add_argument("--category", choices=["products", "services", "trends", "travel"])
    ds.add_argument("--max-per-query", type=int, default=10)
    ds.add_argument("--file", type=Path)
    c = add(yt, "chart", cmd_yt_chart, "Thailand most-popular chart (1 unit)")
    c.add_argument("--max", type=int, default=50)
    c.add_argument("--category-id", help="YouTube videoCategoryId")
    s = add(
        yt,
        "snapshot",
        cmd_yt_snapshot,
        "Re-observe statistics of tracked videos (1 unit / 50 videos)",
    )
    s.add_argument("--video-id", nargs="*", help="default: all tracked videos")
    cm = add(yt, "comments", cmd_yt_comments, "Collect public comments (1 unit per page of 100)")
    cm.add_argument("--video-id", nargs="+", required=True)
    cm.add_argument("--max-pages", type=int, default=1)
    add(yt, "quota", cmd_yt_quota, "Show today's quota usage vs. budget")
    pg = add(yt, "purge", cmd_yt_purge, "Delete YouTube data older than the retention window")
    pg.add_argument("--days", type=int)
    pg.add_argument("--dry-run", action="store_true")

    intent = sub.add_parser("intent", help="Search-intent labels (rule-based, provisional)")
    intent_sub = intent.add_subparsers(dest="sub", required=True)
    for name, fn, h in (
        ("classify", cmd_intent_classify, "Label related queries with the intent ruleset"),
        ("report", cmd_intent_report, "Intent mix and demand share per keyword, geo and list"),
        ("evaluate", cmd_intent_evaluate, "Precision/recall against a manually labelled gold CSV"),
        ("gold-template", cmd_intent_gold_template, "Write a blank gold-label CSV (data dir only)"),
    ):
        sp = add(intent_sub, name, fn, h)
        sp.add_argument("--rules", type=Path, help="rules TOML (default config/intent_rules.toml)")
        if name == "report":
            sp.add_argument("--keyword")
            sp.add_argument("--output", help="also write the report (Markdown) to this file")
        if name == "evaluate":
            sp.add_argument("--gold", type=Path, required=True, help="gold CSV")
        if name == "gold-template":
            sp.add_argument(
                "--output", type=Path, required=True, help="CSV path under the data dir"
            )
            sp.add_argument("--existing", type=Path, help="gold CSV whose rows are left out")
            sp.add_argument("--all", action="store_true", help="include every related row")

    an = add(sub, "analyze", cmd_analyze, "Classify intents, summarise every series, store signals")
    an.add_argument("--rules", type=Path, help="rules TOML (default config/intent_rules.toml)")
    sg = add(sub, "signals", cmd_signals, "Show stored product trend signals with evidence")
    sg.add_argument("--rules", type=Path, help="rules TOML (default config/intent_rules.toml)")
    sg.add_argument("--output", help="also write the report (Markdown) to this file")
    hi = add(sub, "history", cmd_history, "Stitch two overlapping exports of the same series")
    hi.add_argument("series_a")
    hi.add_argument("series_b")

    ru = add(sub, "runs", cmd_runs, "Ingestion history")
    ru.add_argument("--limit", type=int, default=20)
    qr = add(sub, "quality-report", cmd_quality, "Run data-quality checks and print/write a report")
    qr.add_argument("--output", help="write Markdown report to this file")
    add(sub, "coverage", cmd_coverage, "Source coverage summary")
    tn = sub.add_parser(
        "trending", help="Live Google Trends Trending Now (Thailand)"
    ).add_subparsers(dest="sub", required=True)
    add(
        tn,
        "fetch",
        cmd_trending_fetch,
        "Fetch the current Thailand trending list (max every 10 min)",
    )
    add(tn, "show", cmd_trending_show, "Show the latest stored trending list")
    bs = sub.add_parser(
        "basket", help="Keyword basket: rank ~190 Thai keywords by Google Trends interest"
    ).add_subparsers(dest="sub", required=True)
    bf = add(
        bs, "fetch", cmd_basket_fetch, "Fetch Google Trends for the keyword basket (resumable)"
    )
    bf.add_argument("--limit", type=int, help="fetch at most this many batches this run")
    bf.add_argument("--property", choices=["web", "shopping"], default="web")
    bf.add_argument("--max-age-days", type=float, default=6, help="skip keywords newer than this")
    bf.add_argument("--min-delay", type=float, default=12.0, help="seconds between requests (min)")
    bf.add_argument("--max-delay", type=float, default=25.0, help="seconds between requests (max)")
    bsh = add(bs, "show", cmd_basket_show, "Print the ranking in the terminal")
    bsh.add_argument("--sort", choices=["momentum", "level", "season"], default="momentum")
    bsh.add_argument("--category", help="products / food / fashion / lifestyle / services / travel")
    bsh.add_argument("--property", choices=["web", "shopping"], default="web")
    bsh.add_argument("--top", type=int, default=20)
    bpub = add(bs, "publish", cmd_basket_publish, "Write data/published/*.csv (for git / hosting)")
    bpub.add_argument("--out", type=Path, help="output folder (default data/published)")
    bload = add(bs, "load-published", cmd_basket_load_published,
                "Import data/published/*.csv into the local database")  # fmt: skip
    bload.add_argument("--src", type=Path, help="folder with the CSVs (default data/published)")
    for sp in (bf, bsh):
        sp.add_argument(
            "--file", type=Path, help="basket TOML (default config/keyword_basket.toml)"
        )
    db_ = add(sub, "dashboard", cmd_dashboard, "Open the local read-only web dashboard")
    db_.add_argument("--port", type=int, default=8501)
    vl = add(
        sub,
        "validate-live",
        cmd_validate_live,
        "Validate real imports/collection end-to-end in a separate validation database",
    )
    vl.add_argument(
        "--trends-csv", action="append", default=[], help="genuine 'Interest over time' export"
    )
    vl.add_argument(
        "--related-csv", action="append", default=[], help="genuine 'Related queries' export"
    )
    vl.add_argument("--keyword", help="for related exports that do not state their keyword")
    vl.add_argument("--geo", help="for exports that do not state their location (TH / TH-xx)")
    vl.add_argument(
        "--youtube",
        action="store_true",
        help="deferred YouTube integration checks (needs NEXTREND_ENABLE_YOUTUBE=1; ~5 units)",
    )
    vl.add_argument(
        "--analytics",
        action="store_true",
        help="M2 analytics checks (labels, signals, privacy, stitching) on the validation database",
    )
    vl.add_argument("--gold", type=Path, help="manually labelled gold CSV for the intent target")
    vl.add_argument("--rules", type=Path, help="rules TOML (default config/intent_rules.toml)")
    vl.add_argument("--data-dir", help="validation data dir (default: <data dir>/validation)")
    vl.add_argument(
        "--report", help="report path (default: <validation dir>/live-validation-report.md)"
    )
    return p


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(AttributeError, ValueError):
            stream.reconfigure(encoding="utf-8", errors="replace")  # Thai text on Windows consoles
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    args = build_parser().parse_args(argv)
    try:
        settings = Settings.from_env()
        return args.func(args, settings)
    except (
        CliError,
        ConfigError,
        TaxonomyError,
        BasketError,
        SyntheticDataRefused,
        QuotaBudgetExceeded,
        FileNotFoundError,
        ValueError,
        duckdb.IOException,  # e.g. database file locked by another nextrend process
    ) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
