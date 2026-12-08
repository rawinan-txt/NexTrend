"""DuckDB connection, schema initialisation, and provenance helpers."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path

import duckdb

SCHEMA_VERSION = 4

# Registered sources. Status is honest:
#   manual     implemented and live-validated (Google Trends CSV)
#   deferred   implemented but out of MVP scope, disabled by default, never live-verified
#              (YouTube, D25)
#   planned / restricted   not connected (no code)
# Priority after Google Trends (D25): TikTok Creative Center (NO-GO for automation, D34), Shopee/Lazada,
# Instagram/Facebook, then optional authentic age datasets (NSO/ETDA).
SOURCES: list[tuple[str, str, str, str, str, str, str]] = [
    (
        "youtube_data_api_v3",
        "YouTube Data API v3",
        "official_api",
        "deferred",
        "regionCode=TH on search (results 'as seen by viewers in TH') and on the "
        "mostPopular chart; channel country is self-declared; audience location unknown",
        "none (Analytics API demographics are owner-only)",
        "DEFERRED from MVP (D25): code kept, disabled unless NEXTREND_ENABLE_YOUTUBE=1; never "
        "verified against the live API. API key; free quota; 30-day storage limit",
    ),
    (
        "google_trends_csv",
        "Google Trends (manual CSV export)",
        "manual_export",
        "manual",
        "Explicit geo filter in Trends UI (Thailand / provinces)",
        "none",
        "0-100 relative index per export; not search volume; Alpha API is invite-only",
    ),
    (
        "google_trends_trending_rss",
        "Google Trends Trending Now (RSS feed)",
        "official_feed",
        "active",
        "geo=TH parameter of the official Trending Now RSS feed",
        "none",
        "Official export option of Trending Now (support.google.com/trends/answer/3076011). "
        "robots.txt allows /trending/rss; polled at most every 10 min. Rolling list only (no "
        "history before NexTrend's first snapshot); approx_traffic is Google's bucket, not volume",
    ),
    (
        "tiktok",
        "TikTok Creative Center",
        "none_yet",
        "restricted",
        "TH filter in UI",
        "partial UI only",
        "PRIORITY 2, investigated in M2: NO-GO for importer/API/scraping (D34). No official export or "
        "trend API; Research API excludes TH and commercial use; manual aggregate notes only",
    ),
    (
        "instagram",
        "Instagram",
        "none_yet",
        "restricted",
        "n/a",
        "owner_only",
        "PRIORITY 4 (future social trends). Graph API owner-scoped",
    ),
    (
        "facebook",
        "Facebook",
        "none_yet",
        "restricted",
        "n/a",
        "owner_only",
        "PRIORITY 4 (future social trends). Graph API owner-scoped",
    ),
    ("x", "X (Twitter)", "none_yet", "restricted", "n/a", "none", "Paid API tiers"),
    (
        "shopee",
        "Shopee",
        "none_yet",
        "restricted",
        "n/a",
        "none",
        "PRIORITY 3 (future product intelligence). Seller-authorised Open API only",
    ),
    (
        "lazada",
        "Lazada",
        "none_yet",
        "restricted",
        "n/a",
        "none",
        "PRIORITY 3 (future product intelligence). Seller-authorised Open API only",
    ),
    (
        "nso",
        "National Statistical Office Thailand",
        "none_yet",
        "planned",
        "Thailand",
        "aggregate_official",
        "PRIORITY 5, optional authentic aggregate age context. Open data (CSV/XLSX)",
    ),
    (
        "etda",
        "ETDA Thailand Internet User Behavior",
        "none_yet",
        "planned",
        "Thailand",
        "aggregate_official",
        "PRIORITY 5, optional authentic aggregate age context. Annual survey reports",
    ),
    (
        "tourism",
        "Tourism datasets (MOTS / open data)",
        "none_yet",
        "planned",
        "Thailand provinces",
        "none",
        "Province-level tourism statistics",
    ),
]

CATEGORIES = [
    ("products", "Products", "สินค้า"),
    ("services", "Services", "บริการ"),
    ("trends", "Trends & Consumer Interests", "เทรนด์และความสนใจ"),
    ("travel", "Travel Destinations", "สถานที่ท่องเที่ยว"),
]


def utcnow() -> datetime:
    """Naive UTC timestamp (schema convention), microsecond precision."""
    return datetime.now(UTC).replace(tzinfo=None)


def new_id() -> str:
    return uuid.uuid4().hex


class Database:
    def __init__(self, path: Path | str, *, read_only: bool = False) -> None:
        self.path = Path(path)
        if read_only:
            # The dashboard reads only: never create files or take the write lock (D37).
            self.conn = duckdb.connect(str(path), read_only=True)
            return
        if str(path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = duckdb.connect(str(path))

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> Database:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ---------------------------------------------------------------- schema
    def init_schema(self) -> None:
        sql = resources.files("nextrend.storage").joinpath("schema.sql").read_text("utf-8")
        self.conn.execute(sql)
        self.conn.execute(
            "INSERT OR IGNORE INTO schema_version VALUES (?, ?)", [SCHEMA_VERSION, utcnow()]
        )
        self.conn.executemany(
            "INSERT INTO dim_source VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (source_id) DO UPDATE SET "
            "name = excluded.name, access_method = excluded.access_method, status = excluded.status, "
            "geo_support = excluded.geo_support, age_support = excluded.age_support, notes = excluded.notes",
            SOURCES,
        )
        self.conn.executemany(
            "INSERT INTO dim_category VALUES (?, ?, ?) ON CONFLICT (category_id) DO UPDATE SET "
            "name_en = excluded.name_en, name_th = excluded.name_th",
            CATEGORIES,
        )

    def schema_version(self) -> int | None:
        row = self.conn.execute("SELECT max(version) FROM schema_version").fetchone()
        return row[0] if row else None

    # ---------------------------------------------------------------- runs
    def start_run(self, source_id: str, run_type: str, params: dict | None = None) -> str:
        run_id = new_id()
        self.conn.execute(
            "INSERT INTO ingestion_run (run_id, source_id, run_type, started_at, status, params_json)"
            " VALUES (?, ?, ?, ?, 'running', ?)",
            [run_id, source_id, run_type, utcnow(), json.dumps(params or {}, ensure_ascii=False)],
        )
        return run_id

    def finish_run(
        self,
        run_id: str,
        status: str,
        *,
        seen: int = 0,
        inserted: int = 0,
        rejected: int = 0,
        error: str | None = None,
    ) -> None:
        self.conn.execute(
            "UPDATE ingestion_run SET status = ?, finished_at = ?, records_seen = ?, "
            "records_inserted = ?, records_rejected = ?, error_message = ? WHERE run_id = ?",
            [status, utcnow(), seen, inserted, rejected, error, run_id],
        )
