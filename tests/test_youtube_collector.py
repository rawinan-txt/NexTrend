import json
from datetime import datetime, timedelta

import httpx
import pytest

from nextrend.collectors.youtube.client import YouTubeClient
from nextrend.collectors.youtube.quota import QuotaBudgetExceeded, QuotaLedger
from nextrend.collectors.youtube.service import YouTubeCollector
from tests.youtube_payloads import (
    channels_response,
    comment_threads_response,
    error_response,
    search_response,
    video_item,
    videos_response,
)

KEY = "test-key-not-real"
T0 = datetime(2026, 12, 1, 3, 0, 0)


class FakeApi:
    """Routes MockTransport requests to queued payloads per endpoint path."""

    def __init__(self):
        self.queues: dict[str, list] = {}
        self.requests: list[httpx.Request] = []

    def add(self, path, payload, status=200):
        self.queues.setdefault(path, []).append((status, payload))

    def __call__(self, request):
        self.requests.append(request)
        path = request.url.path.rsplit("/", 1)[-1]
        status, payload = self.queues[path].pop(0)
        return httpx.Response(status, json=payload)


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def _collector(db, api, clock=None, units=100, search=5):
    ledger = QuotaLedger(db, unit_budget=units, search_budget=search)
    client = YouTubeClient(KEY, ledger, transport=httpx.MockTransport(api), sleep=lambda s: None)
    return YouTubeCollector(db, client, now=clock or Clock(T0)), ledger


def _count(db, table):
    return db.conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]  # noqa: S608


def test_discover_stores_videos_snapshots_channels_and_provenance(db):
    api = FakeApi()
    api.add("search", search_response(["vid1", "vid2"]))
    api.add("videos", videos_response([video_item("vid1"), video_item("vid2", likes=None)]))
    api.add("channels", channels_response(["UCsynthetic1"]))
    col, ledger = _collector(db, api)

    res = col.discover("ครีมกันแดด", max_results=10, topic_id=None)

    assert res.status == "succeeded"
    search_req = api.requests[0]
    assert search_req.url.params["regionCode"] == "TH"
    assert search_req.url.params["relevanceLanguage"] == "th"
    assert search_req.url.params["type"] == "video"
    assert search_req.url.params["maxResults"] == "10"
    assert _count(db, "youtube_video") == 2
    assert _count(db, "youtube_video_snapshot") == 2
    assert _count(db, "youtube_channel") == 1
    assert _count(db, "youtube_channel_snapshot") == 1
    disc = db.conn.execute(
        "SELECT method, query, region_code, rank FROM youtube_discovery ORDER BY rank"
    ).fetchall()
    assert disc == [("search", "ครีมกันแดด", "TH", 1), ("search", "ครีมกันแดด", "TH", 2)]
    # one search call in the search bucket; videos + channels in the unit bucket
    assert ledger.used("search_calls") == 1
    assert ledger.used("units") == 2


def test_publication_and_collection_dates_are_distinct(db):
    api = FakeApi()
    api.add("search", search_response(["vid1"]))
    api.add("videos", videos_response([video_item("vid1")]))
    api.add("channels", channels_response(["UCsynthetic1"]))
    col, _ = _collector(db, api)
    col.discover("x", max_results=5)
    pub, first_seen = db.conn.execute(
        "SELECT published_at, first_seen_at FROM youtube_video"
    ).fetchone()
    assert pub == datetime(2026, 11, 20, 8, 30)
    assert first_seen == T0


def test_hidden_like_count_is_null_not_zero(db):
    api = FakeApi()
    api.add("search", search_response(["vid1"]))
    api.add("videos", videos_response([video_item("vid1", likes=None)]))
    api.add("channels", channels_response(["UCsynthetic1"]))
    col, _ = _collector(db, api)
    col.discover("x", max_results=5)
    assert db.conn.execute("SELECT like_count FROM youtube_video_snapshot").fetchone()[0] is None


def test_repeated_snapshots_build_history_with_timestamps(db):
    api = FakeApi()
    clock = Clock(T0)
    api.add("search", search_response(["vid1"]))
    api.add("videos", videos_response([video_item("vid1", views="1000")]))
    api.add("channels", channels_response(["UCsynthetic1"]))
    col, _ = _collector(db, api, clock)
    col.discover("x", max_results=5)

    clock.t = T0 + timedelta(days=1)
    api.add("videos", videos_response([video_item("vid1", views="1500")]))
    col.snapshot()

    rows = db.conn.execute(
        "SELECT collected_at, view_count FROM youtube_video_snapshot ORDER BY collected_at"
    ).fetchall()
    assert rows == [(T0, 1000), (T0 + timedelta(days=1), 1500)]
    assert _count(db, "youtube_video") == 1
    assert db.conn.execute("SELECT last_seen_at FROM youtube_video").fetchone()[0] == clock.t


def test_snapshot_batches_ids_in_groups_of_50(db):
    now = T0
    for i in range(120):
        db.conn.execute(
            "INSERT INTO youtube_video (video_id, channel_id, published_at, first_seen_at, last_seen_at)"
            " VALUES (?, 'UCx', ?, ?, ?)",
            [f"v{i:03d}", now, now, now],
        )
    api = FakeApi()
    for _ in range(3):
        api.add("videos", videos_response([]))
    col, ledger = _collector(db, api)
    res = col.snapshot()
    sizes = [len(r.url.params["id"].split(",")) for r in api.requests]
    assert sizes == [50, 50, 20]
    assert ledger.used("units") == 3
    # videos the API no longer returns are recorded, not silently ignored
    assert res.rejected == 120
    issues = db.conn.execute(
        "SELECT count(*) FROM data_quality_result WHERE check_name = 'video_unavailable'"
    ).fetchone()[0]
    assert issues == 120


def test_negative_counter_from_api_is_rejected_and_recorded(db):
    api = FakeApi()
    api.add("search", search_response(["vid1", "vid2"]))
    api.add("videos", videos_response([video_item("vid1", views="-5"), video_item("vid2")]))
    api.add("channels", channels_response(["UCsynthetic1"]))
    col, _ = _collector(db, api)
    res = col.discover("x", max_results=5)
    assert res.status == "partial"
    assert db.conn.execute("SELECT video_id FROM youtube_video_snapshot").fetchall() == [("vid2",)]
    assert (
        db.conn.execute(
            "SELECT count(*) FROM data_quality_result WHERE check_name = 'unexpected_api_response'"
        ).fetchone()[0]
        == 1
    )


def test_item_without_id_is_recorded(db):
    api = FakeApi()
    api.add("search", search_response(["vid1"]))
    bad = video_item("vid1")
    del bad["id"]
    api.add("videos", videos_response([bad]))
    col, _ = _collector(db, api)
    res = col.discover("x", max_results=5)
    assert res.rejected >= 1
    assert (
        db.conn.execute(
            "SELECT count(*) FROM data_quality_result WHERE check_name = 'unexpected_api_response'"
        ).fetchone()[0]
        >= 1
    )


def test_raw_responses_are_preserved_without_api_key(db):
    api = FakeApi()
    api.add("search", search_response(["vid1"]))
    api.add("videos", videos_response([video_item("vid1")]))
    api.add("channels", channels_response(["UCsynthetic1"]))
    col, _ = _collector(db, api)
    col.discover("x", max_results=5)
    rows = db.conn.execute(
        "SELECT endpoint, request_params, payload FROM raw_api_response"
    ).fetchall()
    assert [r[0] for r in rows] == ["search.list", "videos.list", "channels.list"]
    for _, params, payload in rows:
        assert KEY not in params and KEY not in payload
        json.loads(payload)


def test_chart_uses_thailand_most_popular(db):
    api = FakeApi()
    api.add("videos", videos_response([video_item("vidA"), video_item("vidB")]))
    api.add("channels", channels_response(["UCsynthetic1"]))
    col, ledger = _collector(db, api)
    col.chart(max_results=2)
    p = api.requests[0].url.params
    assert p["chart"] == "mostPopular" and p["regionCode"] == "TH"
    methods = {r[0] for r in db.conn.execute("SELECT method FROM youtube_discovery").fetchall()}
    assert methods == {"chart_most_popular"}
    assert ledger.used("search_calls") == 0


def test_comments_are_stored_without_author_identity(db):
    api = FakeApi()
    api.add("commentThreads", comment_threads_response("vid1", n=2, next_page="P2"))
    api.add("commentThreads", comment_threads_response("vid1", n=1, with_reply=False, prefix="p2"))
    col, ledger = _collector(db, api)
    res = col.comments("vid1", max_pages=5)
    assert res.inserted == 5  # 2 threads + 2 replies + 1 thread
    assert ledger.used("units") == 2
    assert api.requests[0].url.params["textFormat"] == "plainText"
    assert api.requests[1].url.params["pageToken"] == "P2"
    cols = {r[0] for r in db.conn.execute("DESCRIBE youtube_comment").fetchall()}
    assert not any("author" in c for c in cols)
    assert _count(db, "youtube_comment") == 5
    raw = " ".join(r[0] for r in db.conn.execute("SELECT payload FROM raw_api_response").fetchall())
    assert "SHOULD NOT BE STORED" not in raw and "UCprivate" not in raw


def test_comment_collection_is_idempotent(db):
    api = FakeApi()
    api.add("commentThreads", comment_threads_response("vid1", n=2))
    api.add("commentThreads", comment_threads_response("vid1", n=2))
    col, _ = _collector(db, api)
    col.comments("vid1", max_pages=1)
    col.comments("vid1", max_pages=1)
    assert _count(db, "youtube_comment") == 4


def test_comments_disabled_is_recorded_not_fatal(db):
    api = FakeApi()
    api.add("commentThreads", error_response(403, "commentsDisabled"), status=403)
    col, _ = _collector(db, api)
    res = col.comments("vid1", max_pages=1)
    assert res.status == "succeeded"
    assert res.inserted == 0
    assert (
        db.conn.execute(
            "SELECT severity FROM data_quality_result WHERE check_name = 'comments_disabled'"
        ).fetchone()[0]
        == "info"
    )


def test_quota_exhaustion_marks_run_partial_and_keeps_collected_data(db):
    api = FakeApi()
    api.add("search", search_response(["vid1"]))
    api.add("videos", videos_response([video_item("vid1")]))
    api.add("channels", error_response(403, "quotaExceeded"), status=403)
    col, _ = _collector(db, api)
    res = col.discover("x", max_results=5)
    assert res.status == "partial"
    assert _count(db, "youtube_video") == 1
    run = db.conn.execute("SELECT status, error_message FROM ingestion_run").fetchone()
    assert run[0] == "partial" and "quota" in run[1].lower()


def test_budget_guard_prevents_search_before_any_request(db):
    api = FakeApi()
    col, _ = _collector(db, api, search=0)
    with pytest.raises(QuotaBudgetExceeded):
        col.discover("x", max_results=5)
    assert api.requests == []


def test_purge_removes_data_older_than_retention(db):
    api = FakeApi()
    clock = Clock(T0)
    api.add("search", search_response(["vid1"]))
    api.add("videos", videos_response([video_item("vid1")]))
    api.add("channels", channels_response(["UCsynthetic1"]))
    api.add("commentThreads", comment_threads_response("vid1", n=1, with_reply=False, prefix="p2"))
    col, _ = _collector(db, api, clock)
    col.discover("x", max_results=5)
    col.comments("vid1", max_pages=1)

    clock.t = T0 + timedelta(days=31)
    report = col.purge(retention_days=30, dry_run=True)
    assert report["youtube_video_snapshot"] == 1
    assert _count(db, "youtube_video_snapshot") == 1  # dry run deletes nothing

    col.purge(retention_days=30)
    for table in (
        "youtube_video_snapshot",
        "youtube_comment",
        "raw_api_response",
        "youtube_video",
        "youtube_channel",
        "youtube_channel_snapshot",
    ):
        assert _count(db, table) == 0, table


# --- regressions from independent review (Agent F) -------------------------------------
def test_unexpected_payload_crash_marks_run_failed(db):
    api = FakeApi()
    api.add("videos", {"items": ["notadict"]})
    col, _ = _collector(db, api)
    with pytest.raises(Exception):  # noqa: B017
        col.chart(max_results=1)
    assert db.conn.execute("SELECT status FROM ingestion_run").fetchone()[0] == "failed"


def test_quota_stop_with_nothing_collected_is_failed(db):
    api = FakeApi()
    api.add("videos", error_response(403, "quotaExceeded"), status=403)
    col, _ = _collector(db, api)
    assert col.chart(max_results=1).status == "failed"


def test_chart_and_comments_preflight_budget(db):
    api = FakeApi()
    col, _ = _collector(db, api, units=0)
    with pytest.raises(QuotaBudgetExceeded):
        col.chart(max_results=1)
    with pytest.raises(QuotaBudgetExceeded):
        col.comments("v", max_pages=1)
    assert api.requests == []
    assert _count(db, "ingestion_run") == 0


def test_duplicate_snapshot_ids_are_not_double_counted(db):
    api = FakeApi()
    api.add("videos", videos_response([video_item("vid1")]))
    col, _ = _collector(db, api)
    res = col.snapshot(["vid1", "vid1"])
    assert res.inserted == 1
    assert len(api.requests[0].url.params["id"].split(",")) == 1


def test_purge_spares_other_sources_and_redacts_old_youtube_provenance(db):
    old = T0 - timedelta(days=40)
    db.conn.execute(
        "INSERT INTO raw_api_response VALUES ('x', 'r', 'other_api', 'e', '{}', 200, ?, '{}')",
        [old],
    )
    run = db.start_run("youtube_data_api_v3", "comments", {"video_id": "secretvid"})
    db.conn.execute("UPDATE ingestion_run SET started_at = ? WHERE run_id = ?", [old, run])
    db.conn.execute(
        "INSERT INTO data_quality_result VALUES ('q', ?, 'youtube_data_api_v3', 'c', 'info', "
        "'youtube_comment', 'secretvid', 'm', ?)",
        [run, old],
    )
    col, _ = _collector(db, FakeApi())
    col.purge(retention_days=30)
    assert _count(db, "raw_api_response") == 1
    assert _count(db, "data_quality_result") == 0
    params = db.conn.execute("SELECT params_json FROM ingestion_run").fetchone()[0]
    assert "secretvid" not in params


def test_search_with_zero_results_succeeds_without_crashing(db):
    # Found during live-validation hardening: empty result sets crashed executemany().
    api = FakeApi()
    api.add("search", search_response([]))
    col, _ = _collector(db, api)
    res = col.discover("คำที่ไม่มีผลลัพธ์", max_results=5)
    assert res.status == "succeeded"
    assert res.inserted == 0
