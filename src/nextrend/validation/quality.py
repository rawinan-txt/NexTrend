"""Data quality: issue recording, cross-table checks, and reproducible reports.

Invalid data is never silently discarded: every rejected row or suspicious record becomes a
row in `data_quality_result`.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from nextrend.storage.db import Database, new_id, utcnow

SEVERITIES = ("error", "warning", "info")


def record_issue(
    db: Database,
    *,
    source_id: str,
    check_name: str,
    severity: str,
    message: str,
    run_id: str | None = None,
    entity: str | None = None,
    entity_key: str | None = None,
) -> None:
    if severity not in SEVERITIES:
        raise ValueError(f"severity must be one of {SEVERITIES}")
    db.conn.execute(
        "INSERT INTO data_quality_result VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [new_id(), run_id, source_id, check_name, severity, entity, entity_key, message, utcnow()],
    )


@dataclass(frozen=True)
class Check:
    name: str
    source_id: str
    severity: str
    entity: str
    sql: str  # must return (entity_key, message)


# Cross-table checks over stored data. Each is deterministic → reports are reproducible.
CHECKS: tuple[Check, ...] = (
    Check(
        "negative_engagement",
        "youtube_data_api_v3",
        "error",
        "youtube_video_snapshot",
        """SELECT video_id || '@' || CAST(collected_at AS VARCHAR),
                  'negative counter in snapshot'
           FROM youtube_video_snapshot
           WHERE view_count < 0 OR like_count < 0 OR comment_count < 0""",
    ),
    Check(
        "snapshot_counter_decreased",
        "youtube_data_api_v3",
        "warning",
        "youtube_video_snapshot",
        """SELECT video_id || '@' || CAST(collected_at AS VARCHAR),
                  'view_count fell from ' || prev_views || ' to ' || view_count
                  || ' (YouTube may have removed invalid views; kept as observed)'
           FROM (SELECT *, lag(view_count) OVER (PARTITION BY video_id ORDER BY collected_at)
                       AS prev_views FROM youtube_video_snapshot)
           WHERE prev_views IS NOT NULL AND view_count < prev_views""",
    ),
    Check(
        "snapshot_without_video",
        "youtube_data_api_v3",
        "error",
        "youtube_video_snapshot",
        """SELECT s.video_id, 'snapshot references unknown video'
           FROM youtube_video_snapshot s LEFT JOIN youtube_video v USING (video_id)
           WHERE v.video_id IS NULL""",
    ),
    Check(
        "published_after_collected",
        "youtube_data_api_v3",
        "error",
        "youtube_video",
        """SELECT video_id, 'published_at is later than first collection time'
           FROM youtube_video WHERE published_at > first_seen_at""",
    ),
    Check(
        "missing_identifier",
        "youtube_data_api_v3",
        "error",
        "youtube_video",
        """SELECT coalesce(video_id, '<null>'), 'empty video_id or channel_id'
           FROM youtube_video WHERE trim(video_id) = '' OR trim(channel_id) = ''""",
    ),
    Check(
        "orphan_reference",
        "nextrend",
        "error",
        "dimension_link",
        """SELECT 'ingestion_run:' || run_id, 'unknown source ' || source_id FROM ingestion_run
             WHERE source_id NOT IN (SELECT source_id FROM dim_source)
           UNION ALL
           SELECT 'dim_topic:' || topic_id, 'unknown category ' || category_id FROM dim_topic
             WHERE category_id NOT IN (SELECT category_id FROM dim_category)
           UNION ALL
           SELECT 'topic_alias:' || topic_id, 'unknown topic' FROM topic_alias
             WHERE topic_id NOT IN (SELECT topic_id FROM dim_topic)
           UNION ALL
           SELECT 'topic_source_mapping:' || topic_id, 'unknown topic or source'
             FROM topic_source_mapping
             WHERE topic_id NOT IN (SELECT topic_id FROM dim_topic)
                OR source_id NOT IN (SELECT source_id FROM dim_source)""",
    ),
    Check(
        "trends_index_out_of_range",
        "google_trends_csv",
        "error",
        "google_trends_observation",
        """SELECT series_id || '@' || CAST(period_start AS VARCHAR), 'index outside 0..100'
           FROM google_trends_observation WHERE value_index < 0 OR value_index > 100""",
    ),
    Check(
        "trends_non_thailand_geo",
        "google_trends_csv",
        "error",
        "google_trends_series",
        """SELECT series_id, 'series geo is not Thailand: ' || geo_code
           FROM google_trends_series WHERE geo_code <> 'TH' AND geo_code NOT LIKE 'TH-%'""",
    ),
)


def run_checks(db: Database, run_id: str | None = None) -> dict[str, int]:
    """Run all cross-table checks, record findings, return {check_name: n_findings}.

    Findings are recorded under `run_id` (a quality-check run), so repeated runs are
    distinguishable while each report reflects the database state at that time.
    """
    # Cross-table findings are derived from current state: replace earlier findings of the
    # same checks so repeated runs don't double-count (ingestion-time issues are untouched).
    names = [c.name for c in CHECKS]
    db.conn.execute(
        f"DELETE FROM data_quality_result WHERE check_name IN ({','.join('?' * len(names))})",  # noqa: S608
        names,
    )
    summary: dict[str, int] = {}
    for check in CHECKS:
        rows = db.conn.execute(check.sql).fetchall()
        summary[check.name] = len(rows)
        for key, message in rows:
            record_issue(
                db,
                run_id=run_id,
                source_id=check.source_id,
                check_name=check.name,
                severity=check.severity,
                entity=check.entity,
                entity_key=key,
                message=message,
            )
    return summary


def _table(headers: list[str], rows: Iterable[tuple]) -> list[str]:
    out = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    out += ["| " + " | ".join("" if v is None else str(v) for v in r) + " |" for r in rows]
    return out


def build_report(db: Database, *, check_summary: dict[str, int] | None = None) -> str:
    """Markdown data-quality report. Deterministic ordering for reproducibility."""
    lines = ["# NexTrend — Data Quality Report", ""]
    if check_summary is not None:
        lines += ["## Cross-table checks (this run)", ""]
        lines += _table(["check", "findings"], sorted(check_summary.items()))
        lines.append("")
    lines += ["## Recorded issues by source / check / severity", ""]
    rows = db.conn.execute(
        "SELECT source_id, check_name, severity, count(*) FROM data_quality_result "
        "GROUP BY ALL ORDER BY source_id, check_name, severity"
    ).fetchall()
    lines += (
        _table(["source", "check", "severity", "count"], rows) if rows else ["No issues recorded."]
    )
    lines += ["", "## Ingestion runs by status", ""]
    rows = db.conn.execute(
        "SELECT source_id, run_type, status, count(*), sum(records_inserted), sum(records_rejected) "
        "FROM ingestion_run GROUP BY ALL ORDER BY source_id, run_type, status"
    ).fetchall()
    lines += (
        _table(["source", "run_type", "status", "runs", "inserted", "rejected"], rows)
        if rows
        else ["No ingestion runs yet."]
    )
    lines += ["", "## Most recent 20 issues", ""]
    rows = db.conn.execute(
        "SELECT detected_at, source_id, check_name, severity, entity_key, message "
        "FROM data_quality_result ORDER BY detected_at DESC, result_id LIMIT 20"
    ).fetchall()
    lines += (
        _table(["detected_at (UTC)", "source", "check", "severity", "key", "message"], rows)
        if rows
        else ["None."]
    )
    return "\n".join(lines) + "\n"
