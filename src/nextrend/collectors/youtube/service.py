"""YouTube collection workflows: discovery, TH chart, statistics snapshots, comments, retention.

Methodology notes
-----------------
* `regionCode=TH` on search returns content "as seen by viewers in Thailand"; it does not prove
  the creator or audience is Thai. Discovery rows record exactly how each video was found.
* Snapshots store *cumulative* counters at `collected_at`. Change over time is derived only
  from consecutive observed snapshots; earlier history is never reconstructed.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from pydantic import ValidationError

from nextrend.collectors.youtube.client import (
    ApiResponse,
    CommentsDisabled,
    QuotaExhausted,
    YouTubeApiError,
    YouTubeClient,
)
from nextrend.collectors.youtube.models import (
    ChannelRecord,
    CommentRecord,
    VideoRecord,
    scrub_personal_fields,
)
from nextrend.collectors.youtube.quota import QuotaBudgetExceeded
from nextrend.storage.db import Database, new_id, utcnow
from nextrend.validation.quality import record_issue

SOURCE_ID = "youtube_data_api_v3"
BATCH = 50  # videos.list / channels.list accept up to 50 ids


@dataclass
class CollectResult:
    run_id: str
    status: str = "running"
    seen: int = 0
    inserted: int = 0
    rejected: int = 0
    messages: list[str] = field(default_factory=list)


def _chunks(items: list[str], size: int) -> Iterable[list[str]]:
    for i in range(0, len(items), size):
        yield items[i : i + size]


def _validation_summary(exc: ValidationError) -> str:
    return "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()[:3])


class YouTubeCollector:
    def __init__(
        self,
        db: Database,
        client: YouTubeClient,
        *,
        now: Callable[[], datetime] = utcnow,
        region_code: str = "TH",
        relevance_language: str = "th",
    ) -> None:
        self.db = db
        self.client = client
        self.now = now
        self.region_code = region_code
        self.relevance_language = relevance_language

    # ------------------------------------------------------------------ plumbing
    def _start(self, run_type: str, params: dict) -> CollectResult:
        run_id = self.db.start_run(SOURCE_ID, run_type, params)
        self.client.ledger.run_id = run_id
        return CollectResult(run_id=run_id)

    def _finish(self, res: CollectResult, error: str | None = None) -> CollectResult:
        if error:
            # Data stored before the stop is kept (partial); nothing stored means failed.
            res.messages.append(error)
            res.status = "partial" if res.inserted else "failed"
        else:
            res.status = (
                "partial" if res.rejected and self._rejections_are_errors(res) else "succeeded"
            )
        self.db.finish_run(
            res.run_id,
            res.status,
            seen=res.seen,
            inserted=res.inserted,
            rejected=res.rejected,
            error=error,
        )
        self.client.ledger.run_id = None
        return res

    def _rejections_are_errors(self, res: CollectResult) -> bool:
        n = self.db.conn.execute(
            "SELECT count(*) FROM data_quality_result WHERE run_id = ? AND severity = 'error'",
            [res.run_id],
        ).fetchone()[0]
        return n > 0

    def _call(self, res: CollectResult, endpoint: str, params: dict) -> ApiResponse:
        resp = self.client.call(endpoint, params)
        self.db.conn.execute(
            "INSERT INTO raw_api_response VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                new_id(),
                res.run_id,
                SOURCE_ID,
                endpoint,
                json.dumps(resp.safe_params, ensure_ascii=False, default=str),
                resp.http_status,
                self.now(),
                json.dumps(scrub_personal_fields(resp.payload), ensure_ascii=False),
            ],
        )
        return resp

    def _issue(
        self, res: CollectResult, check: str, severity: str, entity: str, key: str, msg: str
    ):
        record_issue(
            self.db,
            run_id=res.run_id,
            source_id=SOURCE_ID,
            check_name=check,
            severity=severity,
            entity=entity,
            entity_key=key,
            message=msg,
        )

    def _guarded(self, res: CollectResult, work: Callable[[], None]) -> CollectResult:
        try:
            work()
        except QuotaExhausted as exc:
            return self._finish(res, f"Google quota exhausted: {exc}")
        except QuotaBudgetExceeded as exc:
            return self._finish(res, f"Quota budget reached: {exc}")
        except YouTubeApiError as exc:
            return self._finish(res, f"API error: {exc}")
        except Exception as exc:
            # Never leave a run stuck in 'running'; surface the bug to the caller.
            self._finish(res, f"Unexpected error: {type(exc).__name__}: {exc}")
            raise
        return self._finish(res)

    # ------------------------------------------------------------------ storage
    def _store_videos(
        self, res: CollectResult, items: list[dict], collected_at: datetime
    ) -> list[str]:
        stored, channels = [], []
        for idx, item in enumerate(items):
            res.seen += 1
            try:
                rec = VideoRecord.from_api(item)
            except ValidationError as exc:
                res.rejected += 1
                self._issue(
                    res,
                    "unexpected_api_response",
                    "error",
                    "youtube_video",
                    str(item.get("id") or f"item#{idx}"),
                    _validation_summary(exc),
                )
                continue
            self.db.conn.execute(
                """INSERT INTO youtube_video VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT (video_id) DO UPDATE SET
                     channel_id = excluded.channel_id, title = excluded.title,
                     description = excluded.description, category_id = excluded.category_id,
                     default_language = excluded.default_language,
                     default_audio_language = excluded.default_audio_language,
                     duration_iso8601 = excluded.duration_iso8601, tags_json = excluded.tags_json,
                     last_seen_at = excluded.last_seen_at""",
                [
                    rec.video_id,
                    rec.channel_id,
                    rec.title,
                    rec.description,
                    rec.published_at,
                    rec.category_id,
                    rec.default_language,
                    rec.default_audio_language,
                    rec.duration_iso8601,
                    rec.tags_json,
                    collected_at,
                    collected_at,
                ],
            )
            added = self.db.conn.execute(
                "INSERT OR IGNORE INTO youtube_video_snapshot VALUES (?, ?, ?, ?, ?, ?)",
                [
                    rec.video_id,
                    collected_at,
                    res.run_id,
                    rec.view_count,
                    rec.like_count,
                    rec.comment_count,
                ],
            ).fetchone()[0]
            res.inserted += added  # 0 if this (video, collected_at) already existed
            stored.append(rec.video_id)
            channels.append(rec.channel_id)
        return channels

    def _fetch_videos(
        self, res: CollectResult, ids: list[str], collected_at: datetime
    ) -> list[str]:
        channel_ids: list[str] = []
        for batch in _chunks(ids, BATCH):
            resp = self._call(
                res,
                "videos.list",
                {
                    "part": "snippet,contentDetails,statistics",
                    "id": ",".join(batch),
                    "maxResults": len(batch),
                },
            )
            items = resp.payload.get("items", [])
            returned = {i.get("id") for i in items}
            channel_ids += self._store_videos(res, items, collected_at)
            for vid in batch:
                if vid not in returned:
                    res.rejected += 1
                    self._issue(
                        res,
                        "video_unavailable",
                        "warning",
                        "youtube_video",
                        vid,
                        "requested video not returned (deleted, private or blocked)",
                    )
        return channel_ids

    def _fetch_channels(self, res: CollectResult, channel_ids: list[str], collected_at: datetime):
        unique = sorted(set(channel_ids))
        for batch in _chunks(unique, BATCH):
            resp = self._call(
                res,
                "channels.list",
                {
                    "part": "snippet,statistics",
                    "id": ",".join(batch),
                    "maxResults": len(batch),
                },
            )
            for idx, item in enumerate(resp.payload.get("items", [])):
                try:
                    ch = ChannelRecord.from_api(item)
                except ValidationError as exc:
                    self._issue(
                        res,
                        "unexpected_api_response",
                        "error",
                        "youtube_channel",
                        str(item.get("id") or f"item#{idx}"),
                        _validation_summary(exc),
                    )
                    continue
                self.db.conn.execute(
                    """INSERT INTO youtube_channel VALUES (?, ?, ?, ?, ?, ?)
                       ON CONFLICT (channel_id) DO UPDATE SET title = excluded.title,
                         country = excluded.country, published_at = excluded.published_at,
                         last_seen_at = excluded.last_seen_at""",
                    [
                        ch.channel_id,
                        ch.title,
                        ch.country,
                        ch.published_at,
                        collected_at,
                        collected_at,
                    ],
                )
                self.db.conn.execute(
                    "INSERT OR IGNORE INTO youtube_channel_snapshot VALUES (?, ?, ?, ?, ?, ?, ?)",
                    [
                        ch.channel_id,
                        collected_at,
                        res.run_id,
                        ch.subscriber_count,
                        ch.hidden_subscriber_count,
                        ch.video_count,
                        ch.view_count,
                    ],
                )

    def _record_discovery(self, res, ids, method, query, topic_id, language, collected_at):
        if not ids:  # empty result sets are valid (e.g. niche queries); executemany rejects []
            return
        self.db.conn.executemany(
            "INSERT OR IGNORE INTO youtube_discovery VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    res.run_id,
                    vid,
                    method,
                    query,
                    topic_id,
                    self.region_code,
                    language,
                    rank,
                    collected_at,
                )
                for rank, vid in enumerate(ids, start=1)
            ],
        )

    # ------------------------------------------------------------------ workflows
    def discover(
        self,
        query: str,
        *,
        max_results: int = 25,
        topic_id: str | None = None,
        published_after: datetime | None = None,
        order: str = "relevance",
    ) -> CollectResult:
        if not query.strip():
            raise ValueError("query must not be empty")
        if not 1 <= max_results <= 50:
            raise ValueError("max_results must be between 1 and 50")
        self.client.ledger.check("search.list")  # pre-flight: fail before creating a run
        res = self._start(
            "discover",
            {"query": query, "max_results": max_results, "topic_id": topic_id, "order": order},
        )
        collected_at = self.now()

        def work():
            params = {
                "part": "snippet",
                "q": query,
                "type": "video",
                "maxResults": max_results,
                "regionCode": self.region_code,
                "relevanceLanguage": self.relevance_language,
                "order": order,
            }
            if published_after:
                params["publishedAfter"] = published_after.strftime("%Y-%m-%dT%H:%M:%SZ")
            resp = self._call(res, "search.list", params)
            ids = [
                i["id"]["videoId"]
                for i in resp.payload.get("items", [])
                if isinstance(i.get("id"), dict) and i["id"].get("videoId")
            ]
            self._record_discovery(
                res, ids, "search", query, topic_id, self.relevance_language, collected_at
            )
            if topic_id:
                self.db.conn.execute(
                    "INSERT OR IGNORE INTO topic_source_mapping VALUES (?, ?, ?, ?)",
                    [topic_id, SOURCE_ID, query, collected_at],
                )
            if ids:
                channels = self._fetch_videos(res, ids, collected_at)
                self._fetch_channels(res, channels, collected_at)

        return self._guarded(res, work)

    def chart(
        self, *, max_results: int = 50, video_category_id: str | None = None
    ) -> CollectResult:
        if not 1 <= max_results <= 50:
            raise ValueError("max_results must be between 1 and 50")
        self.client.ledger.check("videos.list")  # pre-flight: fail before creating a run
        res = self._start(
            "chart_most_popular",
            {"max_results": max_results, "video_category_id": video_category_id},
        )
        collected_at = self.now()

        def work():
            params = {
                "part": "snippet,contentDetails,statistics",
                "chart": "mostPopular",
                "regionCode": self.region_code,
                "maxResults": max_results,
            }
            if video_category_id:
                params["videoCategoryId"] = video_category_id
            resp = self._call(res, "videos.list", params)
            items = resp.payload.get("items", [])
            ids = [i.get("id") for i in items if i.get("id")]
            descriptor = f"mostPopular:{self.region_code}" + (
                f":{video_category_id}" if video_category_id else ""
            )
            self._record_discovery(
                res, ids, "chart_most_popular", descriptor, None, None, collected_at
            )
            channels = self._store_videos(res, items, collected_at)
            self._fetch_channels(res, channels, collected_at)

        return self._guarded(res, work)

    def snapshot(self, video_ids: list[str] | None = None) -> CollectResult:
        if video_ids is None:
            video_ids = [
                r[0]
                for r in self.db.conn.execute(
                    "SELECT video_id FROM youtube_video ORDER BY video_id"
                ).fetchall()
            ]
        video_ids = list(dict.fromkeys(video_ids))  # de-duplicate, keep order
        self.client.ledger.check("videos.list", times=max(1, -(-len(video_ids) // BATCH)))
        res = self._start("snapshot", {"n_videos": len(video_ids)})
        collected_at = self.now()
        return self._guarded(res, lambda: self._fetch_videos(res, video_ids, collected_at))

    def comments(self, video_id: str, *, max_pages: int = 1, order: str = "time") -> CollectResult:
        if max_pages < 1:
            raise ValueError("max_pages must be >= 1")
        self.client.ledger.check("commentThreads.list")  # pre-flight
        res = self._start(
            "comments", {"video_id": video_id, "max_pages": max_pages, "order": order}
        )
        collected_at = self.now()

        def work():
            token = None
            for _ in range(max_pages):
                params = {
                    "part": "snippet,replies",
                    "videoId": video_id,
                    "maxResults": 100,
                    "order": order,
                    "textFormat": "plainText",
                }
                if token:
                    params["pageToken"] = token
                try:
                    resp = self._call(res, "commentThreads.list", params)
                except CommentsDisabled:
                    self._issue(
                        res,
                        "comments_disabled",
                        "info",
                        "youtube_comment",
                        video_id,
                        "comments are disabled for this video",
                    )
                    return
                for thread in resp.payload.get("items", []):
                    tid = thread.get("id") or ""
                    sn = thread.get("snippet") or {}
                    comments = [(sn.get("topLevelComment") or {}, False)]
                    comments += [
                        (c, True) for c in (thread.get("replies") or {}).get("comments", [])
                    ]
                    for raw, is_reply in comments:
                        res.seen += 1
                        try:
                            c = CommentRecord.from_api(
                                raw, thread_id=tid, video_id=video_id, is_reply=is_reply
                            )
                        except ValidationError as exc:
                            res.rejected += 1
                            self._issue(
                                res,
                                "unexpected_api_response",
                                "error",
                                "youtube_comment",
                                str(raw.get("id") or tid),
                                _validation_summary(exc),
                            )
                            continue
                        self.db.conn.execute(
                            """INSERT INTO youtube_comment VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                               ON CONFLICT (comment_id) DO UPDATE SET
                                 text_original = excluded.text_original,
                                 like_count = excluded.like_count, updated_at = excluded.updated_at,
                                 collected_at = excluded.collected_at, run_id = excluded.run_id""",
                            [
                                c.comment_id,
                                c.video_id,
                                c.thread_id,
                                c.is_reply,
                                c.text_original,
                                c.like_count,
                                c.published_at,
                                c.updated_at,
                                collected_at,
                                res.run_id,
                            ],
                        )
                        res.inserted += 1
                token = resp.payload.get("nextPageToken")
                if not token:
                    break

        return self._guarded(res, work)

    def purge(self, *, retention_days: int, dry_run: bool = False) -> dict[str, int]:
        return purge_youtube(
            self.db, now=self.now(), retention_days=retention_days, dry_run=dry_run
        )


_YT = f"source_id = '{SOURCE_ID}'"
# (table, timestamp column, extra filter) — fixed identifiers, never user input.
RETENTION_TABLES = (
    ("youtube_video_snapshot", "collected_at", "TRUE"),
    ("youtube_channel_snapshot", "collected_at", "TRUE"),
    ("youtube_comment", "collected_at", "TRUE"),
    ("youtube_discovery", "discovered_at", "TRUE"),
    ("raw_api_response", "fetched_at", _YT),
    ("data_quality_result", "detected_at", _YT),  # entity_key holds YouTube IDs
    ("youtube_video", "last_seen_at", "TRUE"),
    ("youtube_channel", "last_seen_at", "TRUE"),
)
_REDACTED_PARAMS = '{"redacted": "youtube retention"}'


def purge_youtube(
    db: Database, *, now: datetime, retention_days: int, dry_run: bool = False
) -> dict[str, int]:
    """Delete YouTube API data not refreshed within `retention_days` (developer-policy compliance).

    Run metadata (counts, status) is kept, but YouTube identifiers in old run parameters are redacted.
    """
    if retention_days < 1:
        raise ValueError("retention_days must be >= 1")
    cutoff = now - timedelta(days=retention_days)
    counts: dict[str, int] = {}
    for table, col, extra in RETENTION_TABLES:
        where = f"WHERE {col} < ? AND {extra}"
        counts[table] = db.conn.execute(
            f"SELECT count(*) FROM {table} {where}",  # noqa: S608
            [cutoff],
        ).fetchone()[0]
        if not dry_run and counts[table]:
            db.conn.execute(f"DELETE FROM {table} {where}", [cutoff])  # noqa: S608
    run_filter = f"WHERE {_YT} AND started_at < ? AND params_json <> ?"
    counts["ingestion_run (params redacted)"] = db.conn.execute(
        f"SELECT count(*) FROM ingestion_run {run_filter}",  # noqa: S608
        [cutoff, _REDACTED_PARAMS],
    ).fetchone()[0]
    if not dry_run:
        db.conn.execute(
            f"UPDATE ingestion_run SET params_json = ? {run_filter}",  # noqa: S608
            [_REDACTED_PARAMS, cutoff, _REDACTED_PARAMS],
        )
    return counts
