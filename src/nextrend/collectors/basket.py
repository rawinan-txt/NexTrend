"""Keyword basket collector: Google Trends interest for a fixed list of keywords, on one scale.

Google Trends compares at most 5 keywords at a time and rescales every comparison so its own
maximum is 100. To rank ~190 keywords against each other, every batch holds 4 keywords plus one
fixed ANCHOR keyword. Each keyword is then divided by the anchor's 5-year mean *in the same
batch*:

    index = raw_value / mean(anchor, same batch) * 100

so index 100 always means "as much interest as the anchor has on an average week".

The fetch backend is pluggable (`Fetcher`), so tests run offline. The default backend uses the
community `pytrends` library (unofficial; Google may rate-limit it). A run can be stopped and
started again: keywords fetched in the last few days are skipped.
"""

from __future__ import annotations

import hashlib
import json
import random
import time
import tomllib
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Protocol

import duckdb

from nextrend.storage.db import new_id, utcnow

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_BASKET = REPO_ROOT / "config" / "keyword_basket.toml"
PROPERTIES = {"web": "", "shopping": "froogle"}  # NexTrend name -> Google Trends gprop
GENDERS = {"female", "male", "all"}
# Below this mean the anchor is mostly 0-1 in the batch, so the scale factor is rough.
ANCHOR_PRECISE_MEAN = 3.0
USABLE = ("ok", "anchor_low")
AGE_BANDS = ("13-17", "18-24", "25-34", "35-44", "45-54", "55+")

DDL = """
CREATE TABLE IF NOT EXISTS basket_batch (
    batch_id     VARCHAR PRIMARY KEY,
    fetched_at   TIMESTAMP NOT NULL,
    property     VARCHAR NOT NULL,
    geo          VARCHAR NOT NULL,
    timeframe    VARCHAR NOT NULL,
    anchor       VARCHAR NOT NULL,
    keywords     VARCHAR NOT NULL,      -- JSON list, anchor excluded
    anchor_mean  DOUBLE,
    status       VARCHAR NOT NULL,      -- ok | anchor_zero | failed | rate_limited
    error        VARCHAR,
    raw_path     VARCHAR,
    raw_sha256   VARCHAR
);
CREATE TABLE IF NOT EXISTS basket_interest (
    batch_id     VARCHAR NOT NULL,
    keyword      VARCHAR NOT NULL,
    property     VARCHAR NOT NULL,
    week         DATE NOT NULL,
    raw_value    INTEGER NOT NULL,
    index_value  DOUBLE,
    is_partial   BOOLEAN NOT NULL,
    PRIMARY KEY (batch_id, keyword, week)
);
"""


class BasketError(ValueError):
    """Invalid basket file. The message is safe to show."""


class RateLimited(RuntimeError):
    """Google refused the request (HTTP 429). Stop and try again later."""


# ----------------------------------------------------------------------------- basket file
@dataclass(frozen=True)
class Keyword:
    text: str
    group_id: str
    group_name: str
    category: str
    category_name: str
    gender: str
    ages: tuple[str, ...]


@dataclass(frozen=True)
class Basket:
    anchor: str
    geo: str
    timeframe: str
    batch_size: int
    categories: dict[str, str]
    keywords: tuple[Keyword, ...]

    def by_text(self) -> dict[str, Keyword]:
        return {k.text: k for k in self.keywords}


def load_basket(path: Path | None = None) -> Basket:
    path = path or DEFAULT_BASKET
    try:
        data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise BasketError(f"basket file not found: {path}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise BasketError(f"{path}: {exc}") from exc
    meta = data.get("meta", {})
    anchor = str(meta.get("anchor", "")).strip()
    if not anchor:
        raise BasketError("[meta] anchor is required")
    batch_size = int(meta.get("batch_size", 4))
    if not 1 <= batch_size <= 4:
        raise BasketError("[meta] batch_size must be 1-4 (Google compares at most 5 terms)")
    categories = {str(k): str(v) for k, v in data.get("categories", {}).items()}
    seen: dict[str, str] = {}
    out: list[Keyword] = []
    for g in data.get("group", []):
        gid = str(g.get("id", "")).strip()
        cat = str(g.get("category", "")).strip()
        if not gid or cat not in categories:
            raise BasketError(f"group {gid or '?'}: unknown category {cat!r}")
        gender = str(g.get("gender", "all"))
        if gender not in GENDERS:
            raise BasketError(f"group {gid}: gender must be one of {sorted(GENDERS)}")
        ages = tuple(str(a) for a in g.get("ages", []))
        bad = [a for a in ages if a not in AGE_BANDS]
        if bad:
            raise BasketError(f"group {gid}: unknown age band(s) {bad}")
        for kw in g.get("keywords", []):
            text = " ".join(str(kw).split())
            if not text:
                continue
            if text in seen:
                raise BasketError(f"keyword {text!r} is in both {seen[text]} and {gid}")
            seen[text] = gid
            out.append(
                Keyword(text, gid, str(g.get("name", gid)), cat, categories[cat], gender, ages)
            )
    if not out:
        raise BasketError("the basket has no keywords")
    return Basket(
        anchor=anchor,
        geo=str(meta.get("geo", "TH")),
        timeframe=str(meta.get("timeframe", "today 5-y")),
        batch_size=batch_size,
        categories=categories,
        keywords=tuple(out),
    )


def plan_batches(keywords: Iterable[str], anchor: str, size: int = 4) -> list[list[str]]:
    """Split keywords into batches of `size`; the anchor is added by the fetcher, not here."""
    items = [k for k in dict.fromkeys(keywords) if k != anchor]
    return [items[i : i + size] for i in range(0, len(items), size)]


# ----------------------------------------------------------------------------- fetching
@dataclass(frozen=True)
class Point:
    keyword: str
    week: date
    value: int
    is_partial: bool


class Fetcher(Protocol):
    def fetch(self, terms: list[str], *, geo: str, timeframe: str, gprop: str) -> list[Point]: ...


class PytrendsFetcher:
    """Google Trends 'Interest over time' through the community pytrends library."""

    def __init__(self) -> None:
        try:
            from pytrends.request import TrendReq
        except ImportError as exc:  # pragma: no cover - depends on the optional extra
            raise BasketError(
                'collecting needs pytrends: uv sync --extra collect (or pip install "nextrend[collect]")'
            ) from exc
        # hl=th-TH makes pytrends take its session cookie from the Thai Trends page; tz is minutes
        # *behind* UTC, so Bangkok (UTC+7) is -420. retries stay 0: pytrends' own retry option is
        # broken with urllib3 2.x, and NexTrend never hammers Google anyway.
        self._client = TrendReq(hl="th-TH", tz=-420, timeout=(10, 30))

    def fetch(self, terms: list[str], *, geo: str, timeframe: str, gprop: str) -> list[Point]:
        try:
            self._client.build_payload(terms, timeframe=timeframe, geo=geo, gprop=gprop)
            df = self._client.interest_over_time()
        except Exception as exc:
            text = f"{type(exc).__name__}: {exc}"
            if "429" in text or "TooManyRequests" in text:
                raise RateLimited(text) from exc
            raise
        if df is None or df.empty:
            return []
        points: list[Point] = []
        partial_col = "isPartial" in df.columns
        for ts, row in df.iterrows():
            partial = bool(row["isPartial"]) if partial_col else False
            for t in terms:
                if t in df.columns:
                    points.append(Point(t, ts.date(), int(row[t]), partial))
        return points


# ----------------------------------------------------------------------------- storage
def ensure_tables(conn: duckdb.DuckDBPyConnection) -> None:
    conn.execute(DDL)


def recently_fetched(conn: duckdb.DuckDBPyConnection, prop: str, max_age_days: float) -> set[str]:
    cutoff = utcnow() - timedelta(days=max_age_days)
    rows = conn.execute(
        "SELECT DISTINCT i.keyword FROM basket_interest i JOIN basket_batch b USING (batch_id) "
        "WHERE b.status IN ('ok', 'anchor_low') AND b.property = ? AND b.fetched_at >= ?",
        [prop, cutoff],
    ).fetchall()
    return {r[0] for r in rows}


def _save_raw(raw_dir: Path, batch_id: str, payload: dict) -> tuple[str, str]:
    body = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    digest = hashlib.sha256(body).hexdigest()
    day = utcnow().strftime("%Y%m%d")
    dest = raw_dir / "google_trends_basket" / day / f"{batch_id}.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(body)
    return dest.as_posix(), digest


def store_batch(
    conn: duckdb.DuckDBPyConnection,
    *,
    basket: Basket,
    prop: str,
    terms: list[str],
    points: list[Point],
    raw_dir: Path | None = None,
) -> tuple[str, str]:
    """Scale one fetched batch against its anchor and store it. Returns (batch_id, status)."""
    batch_id = new_id()
    anchor_vals = [p.value for p in points if p.keyword == basket.anchor and not p.is_partial]
    anchor_mean = sum(anchor_vals) / len(anchor_vals) if anchor_vals else 0.0
    if anchor_mean >= ANCHOR_PRECISE_MEAN:
        status = "ok"
    elif anchor_mean > 0:
        status = "anchor_low"  # a keyword dwarfs the anchor: order is right, the size is rough
    else:
        status = "anchor_zero"
    raw_path = sha = None
    if raw_dir is not None:
        raw_path, sha = _save_raw(
            raw_dir,
            batch_id,
            {"terms": [basket.anchor, *terms], "geo": basket.geo, "timeframe": basket.timeframe,
             "property": prop, "points": [p.__dict__ for p in points]},
        )  # fmt: skip
    conn.execute(
        "INSERT INTO basket_batch VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)",
        [batch_id, utcnow(), prop, basket.geo, basket.timeframe, basket.anchor,
         json.dumps(terms, ensure_ascii=False), anchor_mean, status, raw_path, sha],
    )  # fmt: skip
    rows = [
        (batch_id, p.keyword, prop, p.week, p.value,
         (p.value / anchor_mean * 100) if anchor_mean > 0 else None, p.is_partial)
        for p in points
    ]  # fmt: skip
    if rows:
        conn.executemany("INSERT INTO basket_interest VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
    return batch_id, status


def record_failure(
    conn: duckdb.DuckDBPyConnection, *, basket: Basket, prop: str, terms: list[str],
    status: str, error: str,
) -> None:  # fmt: skip
    conn.execute(
        "INSERT INTO basket_batch VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, NULL, NULL)",
        [new_id(), utcnow(), prop, basket.geo, basket.timeframe, basket.anchor,
         json.dumps(terms, ensure_ascii=False), status, error[:500]],
    )  # fmt: skip


# ----------------------------------------------------------------------------- run
@dataclass
class FetchResult:
    planned: int = 0
    stored: int = 0
    skipped_recent: int = 0
    failed: int = 0
    rate_limited: bool = False
    messages: list[str] = field(default_factory=list)


def run_fetch(
    conn_factory: Callable[[], duckdb.DuckDBPyConnection],
    basket: Basket,
    fetcher: Fetcher,
    *,
    prop: str = "web",
    limit: int | None = None,
    max_age_days: float = 6,
    delay: tuple[float, float] = (20.0, 40.0),
    cooldown: float = 90.0,
    raw_dir: Path | None = None,
    sleep: Callable[[float], None] = time.sleep,
    log: Callable[[str], None] = print,
) -> FetchResult:
    """Fetch every keyword not fetched in the last `max_age_days`, one batch at a time.

    The database connection is opened only to read the plan and to store each batch, so the
    dashboard stays readable while the run waits between requests.
    """
    if prop not in PROPERTIES:
        raise BasketError(f"property must be one of {sorted(PROPERTIES)}")
    with conn_factory() as conn:
        ensure_tables(conn)
        done = recently_fetched(conn, prop, max_age_days)
    todo = [k.text for k in basket.keywords if k.text not in done and k.text != basket.anchor]
    res = FetchResult(skipped_recent=len(basket.keywords) - len(todo))
    batches = plan_batches(todo, basket.anchor, basket.batch_size)
    if basket.anchor not in done and not batches:
        batches = [[]]  # the anchor alone still needs one fetch
    if limit is not None:
        batches = batches[:limit]
    res.planned = len(batches)
    consecutive_failures = 0
    for i, terms in enumerate(batches):
        if i:
            sleep(random.uniform(*delay))  # noqa: S311 - polite jitter, not cryptography
        query = [basket.anchor, *terms]
        try:
            try:
                points = fetcher.fetch(
                    query, geo=basket.geo, timeframe=basket.timeframe, gprop=PROPERTIES[prop]
                )
            except RateLimited:
                # Google often lifts a 429 after a minute or two: wait once, then retry.
                log(f"[{i + 1}/{res.planned}] Google ขอให้พัก (429) รอ {cooldown:.0f} วินาทีแล้วลองใหม่")
                sleep(cooldown)
                points = fetcher.fetch(
                    query, geo=basket.geo, timeframe=basket.timeframe, gprop=PROPERTIES[prop]
                )
        except RateLimited as exc:
            with conn_factory() as conn:
                record_failure(conn, basket=basket, prop=prop, terms=terms,
                               status="rate_limited", error=str(exc))  # fmt: skip
            res.rate_limited = True
            res.failed += 1
            log(f"[{i + 1}/{res.planned}] Google ขอให้หยุดพัก (429). หยุดรอบนี้ไว้ก่อน")
            break
        except Exception as exc:
            consecutive_failures += 1
            res.failed += 1
            with conn_factory() as conn:
                record_failure(conn, basket=basket, prop=prop, terms=terms,
                               status="failed", error=f"{type(exc).__name__}: {exc}")  # fmt: skip
            log(f"[{i + 1}/{res.planned}] ล้มเหลว: {', '.join(terms)} ({type(exc).__name__})")
            if consecutive_failures >= 3:
                log("ล้มเหลว 3 ครั้งติดกัน หยุดรอบนี้ไว้ก่อน")
                break
            continue
        consecutive_failures = 0
        with conn_factory() as conn:
            _, status = store_batch(
                conn, basket=basket, prop=prop, terms=terms, points=points, raw_dir=raw_dir
            )
        res.stored += 1
        note = "" if status == "ok" else f" ({status})"
        log(f"[{i + 1}/{res.planned}] เก็บแล้ว: {', '.join(terms) or basket.anchor}{note}")
    return res


# ----------------------------------------------------------------------------- reading
def has_tables(conn: duckdb.DuckDBPyConnection) -> bool:
    """True when the basket tables exist (works on read-only connections)."""
    row = conn.execute(
        "SELECT count(*) FROM information_schema.tables "
        "WHERE table_name IN ('basket_batch', 'basket_interest')"
    ).fetchone()
    return bool(row and row[0] == 2)


def latest_series(
    conn: duckdb.DuckDBPyConnection, prop: str = "web"
) -> dict[str, list[tuple[date, float, bool]]]:
    """For each keyword, its weekly index series from the most recent successful batch."""
    if not has_tables(conn):
        return {}
    rows = conn.execute(
        """
        WITH ranked AS (
            SELECT i.keyword, i.batch_id,
                   row_number() OVER (PARTITION BY i.keyword ORDER BY b.fetched_at DESC) AS rn
            FROM (SELECT DISTINCT keyword, batch_id FROM basket_interest WHERE property = ?) i
            JOIN basket_batch b USING (batch_id)
            WHERE b.status IN ('ok', 'anchor_low')
        )
        SELECT i.keyword, i.week, i.index_value, i.is_partial
        FROM basket_interest i JOIN ranked r ON r.batch_id = i.batch_id AND r.keyword = i.keyword
        WHERE r.rn = 1 AND i.property = ?
        ORDER BY i.keyword, i.week
        """,
        [prop, prop],
    ).fetchall()
    out: dict[str, list[tuple[date, float, bool]]] = {}
    for kw, week, idx, partial in rows:
        out.setdefault(kw, []).append((week, float(idx or 0.0), bool(partial)))
    return out


def last_fetched_at(conn: duckdb.DuckDBPyConnection, prop: str = "web") -> datetime | None:
    if not has_tables(conn):
        return None
    row = conn.execute(
        "SELECT max(fetched_at) FROM basket_batch WHERE status IN ('ok', 'anchor_low') "
        "AND property = ?",
        [prop],
    ).fetchone()
    return row[0] if row else None


def rough_scale_keywords(conn: duckdb.DuckDBPyConnection, prop: str = "web") -> set[str]:
    """Keywords whose latest batch had a tiny anchor (their index is only a rough size)."""
    if not has_tables(conn):
        return set()
    rows = conn.execute(
        """
        WITH ranked AS (
            SELECT i.keyword, b.status,
                   row_number() OVER (PARTITION BY i.keyword ORDER BY b.fetched_at DESC) AS rn
            FROM (SELECT DISTINCT keyword, batch_id FROM basket_interest WHERE property = ?) i
            JOIN basket_batch b USING (batch_id)
            WHERE b.status IN ('ok', 'anchor_low')
        )
        SELECT keyword FROM ranked WHERE rn = 1 AND status = 'anchor_low'
        """,
        [prop],
    ).fetchall()
    return {r[0] for r in rows}


# ----------------------------------------------------------------------------- published snapshot
# A small CSV copy of the latest series per keyword, committed to git so that GitHub Actions can
# resume where the last run stopped and the hosted dashboard (Streamlit Cloud) can read it.
PUBLISHED_DIR = REPO_ROOT / "data" / "published"
PUBLISHED_FILES = ("basket_batch.csv", "basket_interest.csv")


def publish(conn: duckdb.DuckDBPyConnection, out_dir: Path) -> tuple[int, int]:
    """Write the latest usable batch per keyword to CSV. Returns (batches, rows)."""
    ensure_tables(conn)
    out_dir.mkdir(parents=True, exist_ok=True)
    conn.execute(
        """
        CREATE OR REPLACE TEMP TABLE _latest AS
        WITH ranked AS (
            SELECT i.keyword, i.property, i.batch_id,
                   row_number() OVER (PARTITION BY i.keyword, i.property
                                      ORDER BY b.fetched_at DESC) AS rn
            FROM (SELECT DISTINCT keyword, property, batch_id FROM basket_interest) i
            JOIN basket_batch b USING (batch_id)
            WHERE b.status IN ('ok', 'anchor_low')
        )
        SELECT keyword, property, batch_id FROM ranked WHERE rn = 1
        """
    )
    batches = out_dir / "basket_batch.csv"
    rows = out_dir / "basket_interest.csv"
    # COPY cannot take a bound parameter for the path; both paths are built by NexTrend itself.
    conn.execute(
        f"""COPY (SELECT batch_id, fetched_at, property, geo, timeframe, anchor, keywords,
                         anchor_mean, status, NULL AS error, NULL AS raw_path, raw_sha256
                  FROM basket_batch WHERE batch_id IN (SELECT batch_id FROM _latest)
                  ORDER BY fetched_at, batch_id)
            TO '{batches.as_posix()}' (HEADER, DELIMITER ',')"""  # noqa: S608
    )
    conn.execute(
        f"""COPY (SELECT i.* FROM basket_interest i
                  JOIN _latest l USING (batch_id, keyword, property)
                  ORDER BY i.property, i.keyword, i.week)
            TO '{rows.as_posix()}' (HEADER, DELIMITER ',')"""  # noqa: S608
    )
    n_b = conn.execute("SELECT count(DISTINCT batch_id) FROM _latest").fetchone()[0]
    n_r = conn.execute(
        "SELECT count(*) FROM basket_interest i JOIN _latest l USING (batch_id, keyword, property)"
    ).fetchone()[0]
    return int(n_b), int(n_r)


def has_published(src_dir: Path) -> bool:
    return all((src_dir / f).is_file() for f in PUBLISHED_FILES)


def load_published(conn: duckdb.DuckDBPyConnection, src_dir: Path) -> int:
    """Add published batches that this database does not have yet. Returns batches added."""
    ensure_tables(conn)
    if not has_published(src_dir):
        return 0
    b = (src_dir / "basket_batch.csv").as_posix()
    r = (src_dir / "basket_interest.csv").as_posix()
    conn.execute("CREATE OR REPLACE TEMP TABLE _pb AS SELECT * FROM basket_batch LIMIT 0")
    conn.execute(f"COPY _pb FROM '{b}' (HEADER)")
    conn.execute("CREATE OR REPLACE TEMP TABLE _pi AS SELECT * FROM basket_interest LIMIT 0")
    conn.execute(f"COPY _pi FROM '{r}' (HEADER)")
    new = conn.execute(
        "SELECT count(*) FROM _pb WHERE batch_id NOT IN (SELECT batch_id FROM basket_batch)"
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO basket_interest SELECT * FROM _pi "
        "WHERE batch_id NOT IN (SELECT batch_id FROM basket_batch)"
    )
    conn.execute(
        "INSERT INTO basket_batch SELECT * FROM _pb "
        "WHERE batch_id NOT IN (SELECT batch_id FROM basket_batch)"
    )
    return int(new)


def published_connection(src_dir: Path) -> duckdb.DuckDBPyConnection | None:
    """An in-memory database holding the published snapshot, or None when there is none."""
    if not has_published(src_dir):
        return None
    conn = duckdb.connect(":memory:")
    load_published(conn, src_dir)
    return conn
