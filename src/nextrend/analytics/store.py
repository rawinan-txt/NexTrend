"""Persist and query search-intent labels (table ``search_intent_label``).

Privacy (D29): rows labelled ``named_entity_news`` store NULL query text.
"""

from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from nextrend.analytics.intent import DEMAND_LABELS, INTENT_LABELS, IntentLabel, Ruleset, classify
from nextrend.analytics.series import Point
from nextrend.analytics.stitch import OverlapEvidence, StitchRefused, overlap_evidence, stitch
from nextrend.analytics.text import normalize_query
from nextrend.storage.db import Database, utcnow

PRIVATE_LABELS = frozenset({"named_entity_news"})


def classify_related(db: Database, ruleset: Ruleset) -> int:
    """Label every related-query row lacking a label for ``ruleset.effective_version``; return rows inserted."""
    rows = db.conn.execute(
        "SELECT r.raw_file_id, r.list_kind, r.rank, r.query FROM google_trends_related_query r "
        "WHERE NOT EXISTS (SELECT 1 FROM search_intent_label l WHERE l.raw_file_id = r.raw_file_id "
        "AND l.list_kind = r.list_kind AND l.rank = r.rank AND l.ruleset_version = ?)",
        [ruleset.effective_version],
    ).fetchall()
    now = utcnow()
    out = []
    for raw_file_id, list_kind, rank, query in rows:
        norm = normalize_query(query)
        res: IntentLabel = classify(norm, ruleset)
        private = res.label in PRIVATE_LABELS
        out.append(
            (
                raw_file_id,
                list_kind,
                rank,
                None if private else query,
                None if private else norm,
                res.label,
                res.rule_id,
                ruleset.effective_version,
                now,
            )
        )
    before = _count(db, ruleset.effective_version)
    if out:
        db.conn.executemany(
            "INSERT OR IGNORE INTO search_intent_label VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", out
        )
    return _count(db, ruleset.effective_version) - before


def _count(db: Database, version: str) -> int:
    return db.conn.execute(
        "SELECT count(*) FROM search_intent_label WHERE ruleset_version = ?", [version]
    ).fetchone()[0]


_JOIN = (
    "FROM search_intent_label l JOIN google_trends_related_query r "
    "ON r.raw_file_id = l.raw_file_id AND r.list_kind = l.list_kind AND r.rank = l.rank "
    "WHERE l.ruleset_version = ? AND r.keyword = ? AND r.geo_code = ? AND r.list_kind = ?"
)


def intent_mix(
    db: Database, *, keyword: str, geo_code: str, list_kind: str, ruleset_version: str
) -> dict[str, int]:
    rows = db.conn.execute(
        f"SELECT l.label, count(*) {_JOIN} GROUP BY l.label ORDER BY l.label",
        [ruleset_version, keyword, geo_code, list_kind],
    ).fetchall()
    return {label: n for label, n in rows}


def report_groups(db: Database, ruleset_version: str, keyword: str | None = None) -> list[tuple]:
    """Distinct (keyword, geo_code, list_kind) with labels for this ruleset."""
    sql = (
        "SELECT DISTINCT r.keyword, r.geo_code, r.list_kind FROM search_intent_label l "
        "JOIN google_trends_related_query r ON r.raw_file_id = l.raw_file_id "
        "AND r.list_kind = l.list_kind AND r.rank = l.rank WHERE l.ruleset_version = ?"
    )
    params: list = [ruleset_version]
    if keyword:
        sql += " AND r.keyword = ?"
        params.append(keyword)
    return db.conn.execute(sql + " ORDER BY 1, 2, 3", params).fetchall()


def predictions_for(
    db: Database, ruleset: Ruleset, keys: list[tuple[str, str, int]]
) -> dict[tuple[str, str, int], str]:
    """Current-ruleset label per (raw_file_id, list_kind, rank), computed from stored related rows."""
    wanted = set(keys)
    rows = db.conn.execute(
        "SELECT raw_file_id, list_kind, rank, query FROM google_trends_related_query"
    ).fetchall()
    return {
        (f, k, int(n)): classify(normalize_query(q), ruleset).label
        for f, k, n, q in rows
        if (f, k, int(n)) in wanted
    }


class GoldError(ValueError):
    """The gold CSV is unreadable or malformed (message never contains query text)."""


@dataclass(frozen=True)
class Evaluation:
    """Gold-vs-prediction numbers shared by `intent evaluate` and `validate-live --analytics`."""

    gold: dict
    pred: dict
    matched: list
    sources: list
    annotators: list
    n_tp: int
    n_predicted_positive: int
    n_gold_positive: int
    verdict: str  # "MET" | "NOT MET" | "INSUFFICIENT SAMPLE (...)"
    n_unverified: int = 0  # gold rows with empty/AI/legacy-provisional annotator (D27 gate)

    @property
    def human_verified(self) -> bool:
        return self.n_unverified == 0

    @property
    def precision(self) -> float | None:
        return self.n_tp / self.n_predicted_positive if self.n_predicted_positive else None

    @property
    def recall(self) -> float | None:
        return self.n_tp / self.n_gold_positive if self.n_gold_positive else None


def is_human_annotator(name: str) -> bool:
    """False for empty, "ai:..." (case-insensitive) and the legacy "claude-ai-provisional"."""
    n = name.strip().casefold()
    return bool(n) and not n.startswith("ai:") and n != "claude-ai-provisional"


def load_gold(path: Path) -> tuple[dict[tuple[str, str, int], str], set[str]]:
    """Parse a gold CSV into ({(raw_file_id, list_kind, rank): label}, annotators).

    Extra columns (e.g. ``query`` from ``intent gold-template``) are ignored.
    """
    gold, annotators, _ = load_gold_detail(path)
    return gold, annotators


def load_gold_detail(path: Path) -> tuple[dict[tuple[str, str, int], str], set[str], int]:
    """Like :func:`load_gold`, plus the number of rows that are not human-verified."""
    gold: dict[tuple[str, str, int], str] = {}
    annotators: set[str] = set()
    n_unverified = 0
    try:
        gold_text = Path(path).read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise GoldError(f"cannot read gold file {path}: {exc}") from exc
    reader = csv.DictReader(io.StringIO(gold_text))
    required = ("raw_file_id", "list_kind", "rank", "label")
    missing = set(required) - set(reader.fieldnames or [])
    if missing:
        raise GoldError(f"gold CSV is missing columns: {', '.join(sorted(missing))}")
    for i, row in enumerate(reader, start=2):
        if None in row or any(row[c] is None for c in required):
            raise GoldError(
                f"gold line {i}: malformed row (expected {len(reader.fieldnames)} fields)"
            )
        values = {c: row[c].strip() for c in required}
        for c in ("raw_file_id", "list_kind", "label"):
            if not values[c]:
                raise GoldError(f"gold line {i}: empty {c}")
        label = values["label"]
        if label not in INTENT_LABELS:
            raise GoldError(
                f"gold line {i}: column label has an unknown value; "
                f"allowed: {', '.join(INTENT_LABELS)}"
            )
        if values["list_kind"] not in ("top", "rising"):
            raise GoldError(f"gold line {i}: list_kind must be 'top' or 'rising'")
        try:
            rank = int(values["rank"])
        except ValueError as exc:
            raise GoldError(f"gold line {i}: rank must be an integer") from exc
        key = (values["raw_file_id"], values["list_kind"], rank)
        if key in gold:
            raise GoldError(f"gold line {i}: duplicate (raw_file_id, list_kind, rank) key")
        gold[key] = label
        who = (row.get("annotator") or "").strip()
        if who:
            annotators.add(who)
        if not is_human_annotator(who):
            n_unverified += 1
    if not gold:
        raise GoldError("gold CSV has no rows")
    return gold, annotators, n_unverified


def evaluate_gold(db: Database, ruleset: Ruleset, gold_path: Path) -> Evaluation:
    """Predictions are recomputed in memory with ``ruleset`` (independent of stored labels)."""
    gold, annotators, n_unverified = load_gold_detail(gold_path)
    return evaluate_loaded(db, ruleset, gold, annotators, n_unverified)


def evaluate_loaded(
    db: Database, ruleset: Ruleset, gold: dict, annotators: set[str], n_unverified: int = 0
) -> Evaluation:
    pred = predictions_for(db, ruleset, list(gold))
    matched = [k for k in gold if k in pred]
    sources = sorted({k[0] for k in matched})
    n_tp = sum(1 for k in matched if pred[k] in DEMAND_LABELS and gold[k] in DEMAND_LABELS)
    n_pp = sum(1 for k in matched if pred[k] in DEMAND_LABELS)
    n_gp = sum(1 for k in matched if gold[k] in DEMAND_LABELS)
    precision = n_tp / n_pp if n_pp else None
    if n_pp < 20 or n_gp < 20 or len(sources) < 3:
        verdict = (
            "INSUFFICIENT SAMPLE (n_predicted_positive < 20 or n_gold_positive < 20, "
            "or fewer than 3 source exports)"
        )
    elif precision is not None and precision >= 0.90:
        verdict = "MET"
    else:
        verdict = "NOT MET"
    return Evaluation(
        gold, pred, matched, sources, sorted(annotators), n_tp, n_pp, n_gp, verdict, n_unverified
    )


# ----------------------------------------------------------------------------- series / signals
@dataclass(frozen=True)
class SeriesRow:
    series_id: str
    raw_file_id: str
    keyword: str
    geo_code: str
    time_resolution: str
    search_property: str
    period_first: date | None
    period_last: date | None


def all_series(db: Database) -> list[SeriesRow]:
    rows = db.conn.execute(
        "SELECT series_id, raw_file_id, keyword, geo_code, time_resolution, search_property, "
        "period_first, period_last FROM google_trends_series ORDER BY keyword, geo_code, series_id"
    ).fetchall()
    return [SeriesRow(*r) for r in rows]


def get_series(db: Database, series_id: str) -> SeriesRow | None:
    r = db.conn.execute(
        "SELECT series_id, raw_file_id, keyword, geo_code, time_resolution, search_property, "
        "period_first, period_last FROM google_trends_series WHERE series_id = ?",
        [series_id],
    ).fetchone()
    return SeriesRow(*r) if r else None


def series_points(db: Database, series_id: str) -> list[Point]:
    """Points from stored observations; incomplete when a 'possibly_incomplete_period' row exists."""
    rows = db.conn.execute(
        "SELECT o.period_start, o.value_index, o.is_below_one, "
        "EXISTS (SELECT 1 FROM data_quality_result q WHERE q.check_name = 'possibly_incomplete_period' "
        "AND q.entity_key = o.series_id || '@' || CAST(o.period_start AS VARCHAR)) "
        "FROM google_trends_observation o WHERE o.series_id = ? ORDER BY o.period_start",
        [series_id],
    ).fetchall()
    return [
        Point(period_start=d, value=v, below_one=bool(b) and v is None, incomplete=bool(inc))
        for d, v, b, inc in rows
    ]


def stitch_series(db: Database, series_id_a: str, series_id_b: str) -> list[Point]:
    a, b = get_series(db, series_id_a), get_series(db, series_id_b)
    if a is None or b is None:
        raise StitchRefused("unknown_series")
    if (a.keyword, a.geo_code, a.time_resolution, a.search_property) != (
        b.keyword,
        b.geo_code,
        b.time_resolution,
        b.search_property,
    ):
        raise StitchRefused("metadata_mismatch")
    return stitch(series_points(db, series_id_a), series_points(db, series_id_b))


def stitch_series_evidence(
    db: Database, series_id_a: str, series_id_b: str
) -> tuple[list[Point], OverlapEvidence]:
    """(stitched points, OverlapEvidence); raises StitchRefused exactly as stitch_series does."""
    points = stitch_series(db, series_id_a, series_id_b)
    return points, overlap_evidence(series_points(db, series_id_a), series_points(db, series_id_b))


def latest_related_file(db: Database, keyword: str, geo_code: str) -> tuple[str, str | None] | None:
    """(raw_file_id, timeframe_label) of the most recently imported related-query file."""
    return db.conn.execute(
        "SELECT raw_file_id, any_value(timeframe_label) FROM google_trends_related_query "
        "WHERE keyword = ? AND geo_code = ? GROUP BY raw_file_id ORDER BY max(imported_at) DESC, "
        "raw_file_id LIMIT 1",
        [keyword, geo_code],
    ).fetchone()


def intent_mix_for_file(
    db: Database, raw_file_id: str, list_kind: str, ruleset_version: str
) -> dict[str, int]:
    rows = db.conn.execute(
        "SELECT label, count(*) FROM search_intent_label WHERE raw_file_id = ? AND list_kind = ? "
        "AND ruleset_version = ? GROUP BY label ORDER BY label",
        [raw_file_id, list_kind, ruleset_version],
    ).fetchall()
    return {label: n for label, n in rows}


def save_signal(
    db: Database,
    *,
    series_id: str,
    raw_file_ids: list[str],
    signal,
    series_method_version: str,
    ruleset_version: str,
    created_at,
) -> None:
    """Idempotent: one row per (series, series_method_version, ruleset_version); re-run replaces."""
    signal_id = f"{series_id}|{series_method_version}|{ruleset_version}"
    db.conn.execute("DELETE FROM trend_signal WHERE signal_id = ?", [signal_id])
    db.conn.execute(
        "INSERT INTO trend_signal VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            signal_id,
            signal.keyword,
            signal.geo_code,
            series_id,
            raw_file_ids,
            signal.kind,
            json.dumps(list(signal.evidence), ensure_ascii=False),
            json.dumps(list(signal.caveats), ensure_ascii=False),
            series_method_version,
            ruleset_version,
            created_at,
        ],
    )
