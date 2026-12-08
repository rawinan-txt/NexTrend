"""Manual Google Trends CSV import (compliant: files exported by a person from the Trends UI).

Supported structures
--------------------
* Interest over time ("multiTimeline.csv"): optional "Category: ..." preamble, then a header
  whose first column is the period (Week/Day/Month/Time, or the Thai UI equivalents) and whose
  other columns are keywords, optionally suffixed with ": (<geo label>)".
* Related queries ("relatedQueries.csv"): TOP and RISING sections of `query,value` rows.

Methodological guarantees
-------------------------
* Values are a 0-100 *relative* index normalised within each export. They are stored as
  `value_index`, never as search volume, and every file becomes its own series set:
  series from different exports are not comparable without an explicit method.
* "<1" is preserved as `value_raw='<1'`, `value_index=NULL`, `is_below_one=TRUE`.
* Only Thailand-scoped data (TH or TH-xx) is accepted.
"""

from __future__ import annotations

import csv
import functools
import hashlib
import io
import itertools
import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from nextrend.config.settings import Settings
from nextrend.ingestion.raw_store import preserve
from nextrend.storage.db import Database, utcnow
from nextrend.validation.quality import record_issue

SOURCE_ID = "google_trends_csv"

_DATE_HEADERS = {
    "week": "weekly",
    "สัปดาห์": "weekly",
    "day": "daily",
    "วัน": "daily",
    "month": "monthly",
    "เดือน": "monthly",
    "time": None,
    "เวลา": None,  # resolution inferred from spacing
}
_THAILAND_LABELS = {"thailand", "ประเทศไทย", "ไทย"}
_GEO_CODE = re.compile(r"^TH(-[A-Z0-9]{1,3})?$")
_KEYWORD_GEO = re.compile(r"^(?P<kw>.*?):\s*\((?P<geo>[^()]+)\)\s*$")
_SECTION_NAMES = {
    "top": "top",
    "ยอดนิยม": "top",
    "rising": "rising",
    "กำลังมาแรง": "rising",
    # Help Center renamed the panel "Associated searches" (2026); export labels unconfirmed.
    "top searches": "top",
    "rising searches": "rising",
}
# Line 2 of genuine related-query exports: "<keyword>: (<timeframe>, <location>)",
# e.g. "NVDA: (5/1/24 - 9/1/24, United States)".
_RELATED_HEADER_SHAPE = re.compile(r"^(?P<kw>.+?)[:\uff1a]\s*\((?P<inner>.*)\)\s*$")
# Known timeframe formats at the start of <inner>, followed by ", <location>".
_TIMEFRAME = re.compile(
    r"^(?P<tf>"
    r"\d{1,2}/\d{1,2}/\d{2,4}\s*[-\u2013]\s*\d{1,2}/\d{1,2}/\d{2,4}"  # 5/1/24 - 9/1/24
    r"|\d{4}-\d{2}-\d{2}\s*[-\u2013]\s*\d{4}-\d{2}-\d{2}"  # 2024-01-01 - 2024-12-31
    r"|[A-Za-z]{3,9}\.?\s\d{1,2},\s\d{4}\s*[-\u2013]\s*[A-Za-z]{3,9}\.?\s\d{1,2},\s\d{4}"
    r"|Past\s[^,]+"  # Past 12 months / Past 7 days
    r"),\s*(?P<loc>.+)$"
)


def _parse_related_header(line: str) -> tuple[str, str | None, str] | None:
    """Return (keyword, timeframe, location) for a header-shaped line, None if not header-shaped.

    Raises UnsupportedFormat when the line looks like a header but cannot be parsed safely:
    such files must never fall back to a user-declared --geo.
    """
    m = _RELATED_HEADER_SHAPE.match(line)
    if not m:
        return None
    kw, inner = m["kw"].strip(), m["inner"].strip()
    if t := _TIMEFRAME.match(inner):
        return kw, t["tf"].strip(), t["loc"].strip()
    if "," not in inner and "(" not in inner:
        return kw, None, inner  # location only, e.g. "kw: (Thailand)"
    raise UnsupportedFormat(
        f"Unrecognised header line {line!r}: cannot safely determine timeframe/location. "
        "Re-export from Google Trends with Location = Thailand."
    )


def _only_first(row: list[str]) -> str | None:
    """Return the first cell when every other cell is empty (tolerates Excel's trailing commas)."""
    if row and row[0].strip() and not any(c.strip() for c in row[1:]):
        return row[0].strip()
    return None


def _category_from(line: str | None) -> str | None:
    if line is None:
        return None
    for sep in (":", "："):  # noqa: RUF001 - full-width colon appears in localized exports
        if sep in line:
            return line.split(sep, 1)[1].strip() or None
    return None


_BREAKOUT = {"breakout", "พุ่งสูง", "พุ่งขึ้นอย่างมาก"}
SEARCH_PROPERTIES = ("web", "youtube", "images", "news", "froogle")


class SyntheticDataRefused(RuntimeError):
    """Raised when a synthetic test fixture is pointed at a production import."""


class UnsupportedFormat(ValueError):
    """Structural problem: the file is not a supported Google Trends export."""


@dataclass
class ImportResult:
    run_id: str
    status: str
    raw_file_id: str | None = None
    seen: int = 0
    inserted: int = 0
    rejected: int = 0
    messages: list[str] = field(default_factory=list)
    series_ids: list[str] = field(default_factory=list)


# ----------------------------------------------------------------------------- helpers
SYNTHETIC_MARKER = b"NEXTREND-SYNTHETIC-FIXTURE"


def ensure_importable(path: Path) -> None:
    """Raise FileNotFoundError / SyntheticDataRefused for inputs a production import must refuse."""
    _guard(path, allow_synthetic=False)


def _guard(path: Path, allow_synthetic: bool) -> None:
    if not path.is_file():
        raise FileNotFoundError(f"File not found: {path}")
    with path.open("rb") as f:
        marked = SYNTHETIC_MARKER in f.read(4096)
    if (marked or path.name.lower().startswith("synthetic_")) and not allow_synthetic:
        raise SyntheticDataRefused(
            f"{path.name} is a synthetic test fixture and cannot be imported into production data."
        )


def _read_rows(path: Path) -> list[list[str]]:
    try:
        text = path.read_bytes().decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise UnsupportedFormat(
            "Unsupported encoding: Google Trends exports are UTF-8. Re-download the CSV."
        ) from exc
    return list(csv.reader(io.StringIO(text)))


def _parse_period(text: str) -> date:
    text = text.strip()
    for fmt in ("%Y-%m-%d", "%Y-%m"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValueError(text)


def _infer_resolution(periods: list[date]) -> str | None:
    if len(periods) < 2:
        return None
    gaps = {(b - a).days for a, b in itertools.pairwise(periods)}
    if gaps == {1}:
        return "daily"
    if gaps == {7}:
        return "weekly"
    if gaps and all(28 <= g <= 31 for g in gaps):
        return "monthly"
    return None


def _resolve_geo(label: str | None, declared: str | None) -> tuple[str, str]:
    """Return (geo_code, geo_confidence) or raise UnsupportedFormat with a clear message."""
    if declared is not None and not _GEO_CODE.match(declared):
        raise UnsupportedFormat(
            f"--geo {declared!r} is not Thailand. NexTrend accepts TH or TH-<province code> only."
        )
    if label is not None:
        if label.strip().lower() in _THAILAND_LABELS:
            if declared not in (None, "TH"):
                raise UnsupportedFormat(
                    f"File says Thailand but --geo {declared} was given; remove --geo or fix it."
                )
            return "TH", "file_header"
        # Any other label (Worldwide, another country, or a province name) is rejected: a
        # province-label allowlist mapped to ISO 3166-2 is future work, and a user-declared
        # TH-xx must never relabel a non-Thailand export.
        raise UnsupportedFormat(
            f"Export geo is {label!r}. NexTrend accepts Thailand-filtered exports only "
            "(set Location = Thailand in Google Trends before exporting)."
        )
    if declared is None:
        raise UnsupportedFormat(
            "The file does not state its location. Re-export with Location = Thailand, or pass "
            "--geo TH to declare that you exported it with the Thailand filter."
        )
    return declared, "user_declared"


def _fail_running_runs_on_crash(fn):
    """Never leave an ingestion_run stuck in 'running' after an unexpected exception."""

    @functools.wraps(fn)
    def wrapper(db: Database, *args, **kwargs):
        try:
            return fn(db, *args, **kwargs)
        except Exception as exc:  # structural problems are handled inside; this is a crash
            _mark_crashed(db, exc)
            raise

    return wrapper


def _mark_crashed(db: Database, exc: BaseException) -> None:
    db.conn.execute(
        "UPDATE ingestion_run SET status = 'failed', finished_at = ?, error_message = ? "
        "WHERE status = 'running' AND source_id = ?",
        [utcnow(), f"{type(exc).__name__}: {exc}"[:500], SOURCE_ID],
    )


def _sid(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:32]


def _begin(db: Database, path: Path, run_type: str, params: dict, settings: Settings, allow: bool):
    _guard(path, allow)
    run_id = db.start_run(SOURCE_ID, run_type, {"file": path.name, **params})
    raw = preserve(db, settings, path, SOURCE_ID, run_id)
    return run_id, raw


def _fail(db: Database, res: ImportResult, message: str) -> ImportResult:
    res.status = "failed"
    res.messages.append(message)
    record_issue(
        db,
        run_id=res.run_id,
        source_id=SOURCE_ID,
        check_name="unsupported_structure",
        severity="error",
        entity="raw_file",
        entity_key=res.raw_file_id,
        message=message,
    )
    db.finish_run(res.run_id, "failed", seen=res.seen, rejected=res.rejected, error=message)
    return res


# ----------------------------------------------------------------------------- timeseries
@_fail_running_runs_on_crash
def import_timeseries(
    db: Database,
    settings: Settings,
    path: Path,
    *,
    geo: str | None = None,
    search_property: str = "web",
    allow_synthetic: bool = False,
) -> ImportResult:
    path = Path(path)
    if search_property not in SEARCH_PROPERTIES:
        raise ValueError(f"search_property must be one of {SEARCH_PROPERTIES}")
    run_id, raw = _begin(
        db,
        path,
        "import_timeseries",
        {"geo": geo, "property": search_property},
        settings,
        allow_synthetic,
    )
    res = ImportResult(run_id=run_id, status="running", raw_file_id=raw.raw_file_id)

    already = db.conn.execute(
        "SELECT count(*) FROM google_trends_series WHERE raw_file_id = ?", [raw.raw_file_id]
    ).fetchone()[0]
    if already:
        res.status = "duplicate"
        res.messages.append("This exact file was already imported; nothing to do.")
        db.finish_run(run_id, "duplicate")
        return res

    try:
        rows = _read_rows(path)
        category, header_idx = None, None
        for i, row in enumerate(rows):
            if not row or not any(c.strip() for c in row):
                continue
            first = row[0].strip()
            if first.lower() in _DATE_HEADERS and len(row) >= 2:
                header_idx = i
                break
            category = _category_from(_only_first(row)) or category
        if header_idx is None:
            raise UnsupportedFormat(
                "Unsupported CSV structure: no period column found (expected a header starting "
                "with Week/Day/Month/Time). Is this an 'Interest over time' export?"
            )
        header = rows[header_idx]
        declared_res = _DATE_HEADERS[header[0].strip().lower()]
        columns = []
        for col_idx, cell in enumerate(header[1:], start=1):
            m = _KEYWORD_GEO.match(cell.strip())
            kw, label = (m["kw"].strip(), m["geo"].strip()) if m else (cell.strip(), None)
            if not kw:
                raise UnsupportedFormat(
                    f"Unsupported CSV structure: empty keyword header in column {col_idx + 1}"
                )
            code, confidence = _resolve_geo(label, geo)
            columns.append((col_idx, kw, label, code, confidence))
    except UnsupportedFormat as exc:
        return _fail(db, res, str(exc))

    data_rows = [
        (header_idx + 1 + n, r)
        for n, r in enumerate(rows[header_idx + 1 :])
        if r and any(c.strip() for c in r)
    ]
    if not data_rows:
        return _fail(db, res, "Unsupported CSV structure: header found but no data rows.")

    # Parse periods once (row-level), values per column (cell-level).
    parsed_periods: dict[int, date] = {}
    for line_no, row in data_rows:
        try:
            parsed_periods[line_no] = _parse_period(row[0])
        except ValueError:
            res.seen += len(columns)
            res.rejected += len(columns)
            record_issue(
                db,
                run_id=run_id,
                source_id=SOURCE_ID,
                check_name="invalid_date",
                severity="error",
                entity="csv_row",
                entity_key=f"{path.name}:{line_no + 1}",
                message=f"Cannot parse period {row[0]!r} (expected YYYY-MM-DD or YYYY-MM)",
            )
    good_periods = sorted(set(parsed_periods.values()))
    inferred = _infer_resolution(good_periods)
    resolution = inferred or declared_res
    if resolution is None:
        return _fail(db, res, "Cannot determine time resolution (irregular or single period).")
    if declared_res and inferred and declared_res != inferred:
        record_issue(
            db,
            run_id=run_id,
            source_id=SOURCE_ID,
            check_name="resolution_mismatch",
            severity="warning",
            entity="raw_file",
            entity_key=raw.raw_file_id,
            message=f"Header implies {declared_res} but spacing implies {inferred}; using {inferred}.",
        )

    imported_at = utcnow()
    db.conn.execute("BEGIN TRANSACTION")
    try:
        for col_idx, kw, label, code, confidence in columns:
            series_id = _sid(raw.raw_file_id, str(col_idx), kw)
            seen_periods: set[date] = set()
            obs = []
            for line_no, row in data_rows:
                if line_no not in parsed_periods:
                    continue
                res.seen += 1
                period = parsed_periods[line_no]
                cell = row[col_idx].strip() if col_idx < len(row) else ""
                key = f"{path.name}:{line_no + 1}:{kw}"
                problem = None
                value: int | None = None
                below = False
                if cell == "":
                    problem = ("missing_value", "empty value")
                elif cell == "<1":
                    below = True
                else:
                    try:
                        value = int(cell)
                    except ValueError:
                        problem = ("invalid_numeric", f"non-integer value {cell!r}")
                    else:
                        if not 0 <= value <= 100:
                            problem = ("out_of_range", f"value {value} outside 0..100")
                if problem is None and period in seen_periods:
                    problem = ("duplicate_record", f"duplicate period {period.isoformat()}")
                if problem:
                    res.rejected += 1
                    record_issue(
                        db,
                        run_id=run_id,
                        source_id=SOURCE_ID,
                        check_name=problem[0],
                        severity="error",
                        entity="google_trends_observation",
                        entity_key=key,
                        message=problem[1],
                    )
                    continue
                seen_periods.add(period)
                obs.append((series_id, period, value, cell, below))
            if not obs:
                continue
            db.conn.execute(
                "INSERT INTO google_trends_series VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    series_id,
                    raw.raw_file_id,
                    run_id,
                    kw,
                    code,
                    label,
                    confidence,
                    resolution,
                    search_property,
                    category,
                    min(seen_periods),
                    max(seen_periods),
                    imported_at,
                ],
            )
            db.conn.executemany(
                "INSERT OR IGNORE INTO google_trends_observation VALUES (?, ?, ?, ?, ?)", obs
            )
            res.inserted += len(obs)
            res.series_ids.append(series_id)
        db.conn.execute("COMMIT")
    except Exception as exc:
        db.conn.execute("ROLLBACK")
        db.finish_run(run_id, "failed", seen=res.seen, error=f"{type(exc).__name__}: {exc}")
        raise

    _flag_open_last_periods(db, res, path)
    if res.inserted == 0:
        return _fail(db, res, "No valid observations in file; see data quality results.")
    res.status = "partial" if res.rejected else "succeeded"
    db.finish_run(run_id, res.status, seen=res.seen, inserted=res.inserted, rejected=res.rejected)
    return res


def _period_end(start: date, resolution: str) -> date:
    """Exclusive end of a period."""
    if resolution == "daily":
        return start + timedelta(days=1)
    if resolution == "weekly":
        return start + timedelta(days=7)
    return date(start.year + (start.month == 12), start.month % 12 + 1, 1)  # monthly


def _flag_open_last_periods(db: Database, res: ImportResult, path: Path) -> None:
    """Warn when a series' last period had not ended when the file was saved.

    Google's CSV does not mark partial periods (the web UI does), so the latest value can be an
    incomplete-period index. The file's modification time approximates the export time; the
    value is kept and flagged, never altered.
    """
    exported = min(datetime.fromtimestamp(path.stat().st_mtime, UTC).date(), utcnow().date())
    rows = db.conn.execute(
        "SELECT series_id, keyword, period_last, time_resolution FROM google_trends_series "
        "WHERE run_id = ?",
        [res.run_id],
    ).fetchall()
    for series_id, keyword, last, resolution in rows:
        end = _period_end(last, resolution)
        if end > exported:
            record_issue(
                db,
                run_id=res.run_id,
                source_id=SOURCE_ID,
                check_name="possibly_incomplete_period",
                severity="warning",
                entity="google_trends_observation",
                entity_key=f"{series_id}@{last.isoformat()}",
                message=(
                    f"{keyword}: last {resolution} period {last} runs until {end}, after the file "
                    f"was saved ({exported}); its value may cover a partial period."
                ),
            )


# ----------------------------------------------------------------------------- related queries
def _parse_related_value(kind: str, cell: str) -> tuple[int | None, bool]:
    text = cell.strip()
    if kind == "rising" and text.lower() in _BREAKOUT:
        return None, True
    cleaned = text.replace(",", "").replace("%", "").lstrip("+")
    value = int(cleaned)  # ValueError propagates → recorded as invalid
    if kind == "top" and not 0 <= value <= 100:
        raise ValueError(f"top value {value} outside 0..100")
    if value < 0:
        raise ValueError("negative value")
    return value, False


@_fail_running_runs_on_crash
def import_related_queries(
    db: Database,
    settings: Settings,
    path: Path,
    *,
    keyword: str | None = None,
    geo: str | None = None,
    allow_synthetic: bool = False,
) -> ImportResult:
    """Import a related-queries export.

    Genuine exports state "<keyword>: (<timeframe>, <location>)" on line 2; when present it is
    authoritative (location must be Thailand; a conflicting --keyword is an error). Files without
    it need --keyword and --geo.
    """
    path = Path(path)
    run_id, raw = _begin(
        db,
        path,
        "import_related_queries",
        {"keyword": keyword, "geo": geo},
        settings,
        allow_synthetic,
    )
    res = ImportResult(run_id=run_id, status="running", raw_file_id=raw.raw_file_id)
    try:
        rows = _read_rows(path)
    except UnsupportedFormat as exc:
        return _fail(db, res, str(exc))

    header = None
    for row in rows:
        first = _only_first(row)
        if first and first.lower() in _SECTION_NAMES:
            break
        if first and _RELATED_HEADER_SHAPE.match(first):
            header = first
            break
    timeframe = None
    try:
        parsed = _parse_related_header(header) if header else None
        if parsed:
            file_kw, timeframe, location = parsed
            code, confidence = _resolve_geo(location, geo)
            if keyword and keyword.strip() != file_kw:
                raise UnsupportedFormat(
                    f"--keyword {keyword!r} conflicts with the file, which says {file_kw!r}."
                )
            keyword = file_kw
        else:
            if not keyword or not keyword.strip():
                raise UnsupportedFormat(
                    "--keyword is required: this export does not state its keyword."
                )
            code, confidence = _resolve_geo(None, geo)
    except UnsupportedFormat as exc:
        return _fail(db, res, str(exc))

    already = db.conn.execute(
        "SELECT count(*) FROM google_trends_related_query WHERE raw_file_id = ?", [raw.raw_file_id]
    ).fetchone()[0]
    if already:
        res.status = "duplicate"
        res.messages.append("This exact file was already imported; nothing to do.")
        db.finish_run(run_id, "duplicate")
        return res

    kind: str | None = None
    rank = 0
    found_section = False
    records = []
    seen_queries: set[tuple[str, str]] = set()

    def reject(check: str, line_no: int, message: str) -> None:
        res.rejected += 1
        record_issue(
            db,
            run_id=run_id,
            source_id=SOURCE_ID,
            check_name=check,
            severity="error",
            entity="google_trends_related_query",
            entity_key=f"{path.name}:{line_no}",
            message=message,
        )

    imported_at = utcnow()
    for line_no, row in enumerate(rows, start=1):
        if not row or not any(c.strip() for c in row):
            continue
        first = row[0].strip()
        if len(row) == 1 and first.lower() in _SECTION_NAMES:
            kind, rank, found_section = _SECTION_NAMES[first.lower()], 0, True
            continue
        if kind is None:
            continue  # preamble (e.g. "Category: ...")
        if first.lower() in {"query", "คำค้นหา", "ข้อความค้นหา"}:
            continue  # section header row
        res.seen += 1
        if len(row) < 2 or not first:
            reject(
                "malformed_row",
                line_no,
                f"row {line_no}: expected 'query,value' (query text not stored)",
            )
            continue
        try:
            value, breakout = _parse_related_value(kind, row[1])
        except ValueError:
            reject(
                "invalid_numeric", line_no, f"row {line_no}: unparseable value (cell not stored)"
            )
            continue
        if (kind, first) in seen_queries:
            reject(
                "duplicate_record",
                line_no,
                f"row {line_no}: query repeated in {kind} list (query text not stored)",
            )
            continue
        seen_queries.add((kind, first))
        rank += 1
        records.append(
            (
                raw.raw_file_id,
                run_id,
                keyword,
                code,
                confidence,
                kind,
                rank,
                first,
                row[1].strip(),
                value,
                breakout,
                imported_at,
                timeframe,
            )
        )
    if not found_section:
        return _fail(
            db,
            res,
            "Unsupported CSV structure: no TOP/RISING sections. Is this a 'Related queries' export?",
        )
    if records:
        db.conn.executemany(
            "INSERT OR IGNORE INTO google_trends_related_query (raw_file_id, run_id, keyword, geo_code, "
            "geo_confidence, list_kind, rank, query, value_raw, value_numeric, is_breakout, imported_at, "
            "timeframe_label) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            records,
        )
    res.inserted = len(records)
    if not records:
        return _fail(db, res, "No valid related-query rows in file; see data quality results.")
    res.status = "partial" if res.rejected else "succeeded"
    db.finish_run(run_id, res.status, seen=res.seen, inserted=res.inserted, rejected=res.rejected)
    return res
