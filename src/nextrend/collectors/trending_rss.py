"""Google Trends "Trending Now" for Thailand via its official RSS feed.

Permission basis (checked 2026-12-07):
- RSS is listed as an export option of Trending Now (support.google.com/trends/answer/3076011).
- trends.google.com/robots.txt disallows only /explore? and /trends/explore?, not /trending/rss.
- Google's Terms forbid automated access "in violation of the machine-readable instructions"
  (robots.txt); polling this path politely does not violate them.

Politeness: one request per refresh, at most every MIN_INTERVAL (Google refreshes Trending Now
about every ten minutes), a descriptive User-Agent, a timeout and a size cap.

Nothing is invented: each item keeps the published title, order, traffic bucket and start time.
The feed has no history, so history exists only from NexTrend's first snapshot onwards.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import re
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime

from nextrend import __version__
from nextrend.analytics.text import normalize_query
from nextrend.storage.db import Database, new_id, utcnow

SOURCE_ID = "google_trends_trending_rss"
FEED_URL = "https://trends.google.com/trending/rss"
GEO = "TH"  # Thailand only
MIN_INTERVAL = timedelta(minutes=10)
TIMEOUT_S = 20
MAX_BYTES = 2_000_000
USER_AGENT = f"NexTrend/{__version__} (local Thailand trend dashboard; polls at most every 10 min)"
_HT = "{https://trends.google.com/trending/rss}"
_TRAFFIC = re.compile(r"^\s*([\d,]+)\s*\+?\s*$")


class FeedError(RuntimeError):
    """The feed could not be fetched or parsed. Stored data is untouched."""


class TooSoon(RuntimeError):
    def __init__(self, wait: timedelta) -> None:
        self.wait = wait
        minutes = max(1, int(wait.total_seconds() // 60) + 1)
        super().__init__(
            f"the Trending Now feed was requested less than {int(MIN_INTERVAL.total_seconds() // 60)} "
            f"minutes ago; try again in about {minutes} min (Google refreshes it about every 10 min)"
        )


@dataclass(frozen=True)
class TrendingItem:
    position: int
    title: str
    title_norm: str
    approx_traffic: str | None
    traffic_floor: int | None
    started_at: datetime | None
    n_news: int
    news_sources: tuple[str, ...]


@dataclass(frozen=True)
class FetchResult:
    status: str  # stored | unchanged
    snapshot_id: str | None
    n_items: int
    fetched_at: datetime


# ----------------------------------------------------------------------------- parsing
def traffic_floor(text: str | None) -> int | None:
    """'2,000+' -> 2000: the bucket's published lower bound. Anything else -> None."""
    if not text:
        return None
    m = _TRAFFIC.match(text)
    return int(m.group(1).replace(",", "")) if m else None


def _utc(text: str | None) -> datetime | None:
    if not text:
        return None
    try:
        dt = parsedate_to_datetime(text.strip())
    except (TypeError, ValueError):
        return None
    if dt.tzinfo is None:
        return dt
    return dt.astimezone(UTC).replace(tzinfo=None)


def parse_feed(payload: bytes) -> list[TrendingItem]:
    if len(payload) > MAX_BYTES:
        raise FeedError(f"feed larger than {MAX_BYTES} bytes")
    if payload.startswith((b"\xff\xfe", b"\xfe\xff")) or b"\x00" in payload[:4096]:
        raise FeedError("feed is not UTF-8; refused")
    try:
        payload.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise FeedError("feed is not valid UTF-8; refused") from exc
    head = payload[:4096].upper()
    if b"<!DOCTYPE" in head or b"<!ENTITY" in payload.upper():
        raise FeedError("feed contains a DTD or entity declaration; refused")
    try:
        root = ET.fromstring(payload)  # noqa: S314 - DTD/entities refused above
    except ET.ParseError as exc:
        raise FeedError(f"feed is not valid XML: {exc}") from exc
    channel = root.find("channel")
    if root.tag != "rss" or channel is None:
        raise FeedError("not an RSS 2.0 document")
    items: list[TrendingItem] = []
    for i, node in enumerate(channel.findall("item"), start=1):
        title = (node.findtext("title") or "").strip()
        if not title:
            continue
        traffic = (node.findtext(f"{_HT}approx_traffic") or "").strip() or None
        news = node.findall(f"{_HT}news_item")
        sources = tuple(
            s for n in news if (s := (n.findtext(f"{_HT}news_item_source") or "").strip())
        )
        items.append(
            TrendingItem(
                position=i,
                title=title,
                title_norm=normalize_query(title),
                approx_traffic=traffic,
                traffic_floor=traffic_floor(traffic),
                started_at=_utc(node.findtext("pubDate")),
                n_news=len(news),
                news_sources=sources,
            )
        )
    if not items:
        raise FeedError("the feed contained no trending items")
    return items


# ----------------------------------------------------------------------------- fetching
def http_get(url: str) -> tuple[int, bytes]:
    req = urllib.request.Request(  # noqa: S310 - fixed https URL
        url, headers={"User-Agent": USER_AGENT, "Accept": "application/rss+xml, text/xml"}
    )
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:  # noqa: S310
            body = resp.read(MAX_BYTES + 1)
            return resp.status, body
    except urllib.error.HTTPError as exc:
        raise FeedError(f"Google Trends answered HTTP {exc.code}") from exc
    except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as exc:
        raise FeedError(f"could not reach Google Trends: {exc}") from exc


def last_attempt(db: Database) -> datetime | None:
    row = db.conn.execute(
        "SELECT max(started_at) FROM ingestion_run WHERE source_id = ? AND run_type = 'fetch'",
        [SOURCE_ID],
    ).fetchone()
    return row[0] if row else None


def check_rate(db: Database, started: datetime) -> None:
    """Raise TooSoon if the last attempt (any outcome) is younger than MIN_INTERVAL.
    A last attempt in the "future" (system clock moved back) does not block."""
    prev = last_attempt(db)
    if prev is not None and timedelta(0) <= started - prev < MIN_INTERVAL:
        raise TooSoon(MIN_INTERVAL - (started - prev))


@dataclass(frozen=True)
class Download:
    http_status: int
    body: bytes
    items: list[TrendingItem]


def download(get: Callable[[str], tuple[int, bytes]] = http_get) -> Download:
    """The network part, with no database connection held. Raises FeedError."""
    status, body = get(FEED_URL + f"?geo={GEO}")
    return Download(status, body, parse_feed(body))


def record(db: Database, started: datetime, outcome: Download | FeedError) -> FetchResult:
    """Write one attempt: a failed run, an unchanged run, or a new snapshot (one transaction)."""
    url = f"{FEED_URL}?geo={GEO}"
    run_id = db.start_run(SOURCE_ID, "fetch", {"url": url, "geo": GEO})
    db.conn.execute("UPDATE ingestion_run SET started_at = ? WHERE run_id = ?", [started, run_id])
    if isinstance(outcome, FeedError):
        db.finish_run(run_id, "failed", error=str(outcome))
        raise outcome
    body, items = outcome.body, outcome.items
    digest = hashlib.sha256(body).hexdigest()
    latest = db.conn.execute(
        "SELECT payload_sha256 FROM trending_snapshot WHERE source_id = ? AND geo_code = ? "
        "ORDER BY fetched_at DESC LIMIT 1",
        [SOURCE_ID, GEO],
    ).fetchone()
    if latest and latest[0] == digest:
        db.finish_run(run_id, "duplicate", seen=len(items))
        return FetchResult("unchanged", None, len(items), started)

    response_id, snapshot_id = new_id(), new_id()
    db.conn.execute("BEGIN TRANSACTION")
    try:
        db.conn.execute(
            "INSERT INTO raw_api_response VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                response_id,
                run_id,
                SOURCE_ID,
                FEED_URL,
                json.dumps({"geo": GEO}),
                outcome.http_status,
                started,
                body.decode("utf-8", errors="replace"),
            ],
        )
        db.conn.execute(
            "INSERT INTO trending_snapshot VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [snapshot_id, SOURCE_ID, run_id, response_id, GEO, started, digest, len(items)],
        )
        db.conn.executemany(
            "INSERT INTO trending_item VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                [
                    snapshot_id,
                    it.position,
                    it.title,
                    it.title_norm,
                    it.approx_traffic,
                    it.traffic_floor,
                    it.started_at,
                    it.n_news,
                    json.dumps(list(it.news_sources), ensure_ascii=False),
                ]
                for it in items
            ],
        )
        db.conn.execute("COMMIT")
    except Exception as exc:
        db.conn.execute("ROLLBACK")
        db.finish_run(run_id, "failed", error=f"storage error: {exc}")
        raise
    db.finish_run(run_id, "succeeded", seen=len(items), inserted=len(items))
    return FetchResult("stored", snapshot_id, len(items), started)


def _attempt(get: Callable[[str], tuple[int, bytes]]) -> Download | FeedError:
    try:
        return download(get)
    except FeedError as exc:
        return exc


def fetch_trending(
    db: Database,
    *,
    get: Callable[[str], tuple[int, bytes]] = http_get,
    now: Callable[[], datetime] = utcnow,
) -> FetchResult:
    """One polite fetch on an open connection. Raises TooSoon or FeedError; a failure never
    deletes stored data."""
    started = now()
    check_rate(db, started)
    return record(db, started, _attempt(get))


def fetch_with_short_locks(
    connect: Callable[[], Database],
    *,
    get: Callable[[str], tuple[int, bytes]] = http_get,
    now: Callable[[], datetime] = utcnow,
) -> FetchResult:
    """As fetch_trending, but the database is not held during the HTTP request, so dashboard
    sessions are blocked for milliseconds rather than for the whole download."""
    started = now()
    with connect() as db:
        check_rate(db, started)
    outcome = _attempt(get)
    with connect() as db:
        return record(db, started, outcome)
