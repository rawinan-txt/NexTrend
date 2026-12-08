"""Regression tests for the end-of-sprint review findings on live trending."""

import http.client
from datetime import datetime, timedelta

import duckdb
import pytest

from nextrend.collectors import trending_rss as tr
from nextrend.dashboard import data as dd
from nextrend.storage.db import Database
from tests.test_trending_rss import T0, A, B, clock, feed


@pytest.fixture
def db(tmp_path):
    with Database(tmp_path / "t.duckdb") as d:
        d.init_schema()
        yield d


def test_latest_list_counts_every_stored_snapshot(db):
    """I1: on the default view, times_seen/first_seen must not be limited to the latest list."""
    tr.fetch_trending(db, get=lambda u: (200, A), now=clock(T0))
    tr.fetch_trending(db, get=lambda u: (200, B), now=clock(T0 + timedelta(minutes=15)))
    latest = {t.title: t for t in dd.trending_topics(db)}
    assert set(latest) == {"synthetic match vs example", "ราคาทอง วันนี้"}  # window picks topics
    shared = latest["synthetic match vs example"]
    assert shared.times_seen == 2 and shared.first_seen == T0  # counts span all snapshots
    assert latest["ราคาทอง วันนี้"].times_seen == 1


def test_a_title_repeated_within_one_snapshot_counts_once(db):
    """M7: one snapshot listing the same normalised title twice is one sighting."""
    tr.fetch_trending(
        db, get=lambda u: (200, feed(("ทดสอบ", "200+"), ("ทดสอบ", "500+"))), now=clock(T0)
    )
    (t,) = dd.trending_topics(db)
    assert t.times_seen == 1 and t.position == 1


def test_utf16_payload_is_refused():
    """M1: a UTF-16 feed could hide a DTD from the byte check, so non-UTF-8 is refused."""
    payload = '<?xml version="1.0" encoding="UTF-16"?><rss version="2.0"><channel/></rss>'
    with pytest.raises(tr.FeedError, match="UTF-8"):
        tr.parse_feed(payload.encode("utf-16"))


def test_incomplete_read_becomes_a_recorded_failure(db, monkeypatch):
    """M2: http.client errors are FeedErrors, so the run is closed as failed, not left running."""

    class Resp:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, n):
            raise http.client.IncompleteRead(b"partial")

    monkeypatch.setattr(tr.urllib.request, "urlopen", lambda req, timeout: Resp())
    with pytest.raises(tr.FeedError):
        tr.fetch_trending(db, now=clock(T0))
    assert db.conn.execute("SELECT status FROM ingestion_run").fetchall() == [("failed",)]


def test_clock_moving_backwards_does_not_block_refresh(db):
    """M6: a last attempt in the future (clock set back) must not lock refresh out."""
    tr.fetch_trending(db, get=lambda u: (200, A), now=clock(T0))
    res = tr.fetch_trending(db, get=lambda u: (200, B), now=clock(T0 - timedelta(hours=1)))
    assert res.status == "stored"


def test_short_lock_fetch_does_not_hold_the_database_during_http(tmp_path):
    """I2 (mitigation): the write connection is closed while the HTTP request runs."""
    path = tmp_path / "s.duckdb"
    with Database(path) as d:
        d.init_schema()

    def get(url):
        # a dashboard session can open the file read-only during the download
        ro = duckdb.connect(str(path), read_only=True)
        ro.close()
        return 200, A

    res = tr.fetch_with_short_locks(lambda: Database(path), get=get, now=clock(T0))
    assert res.status == "stored" and res.n_items == 2


def test_fetch_records_failures_with_short_locks(tmp_path):
    path = tmp_path / "f.duckdb"
    with Database(path) as d:
        d.init_schema()

    def boom(url):
        raise tr.FeedError("Google Trends answered HTTP 503")

    with pytest.raises(tr.FeedError):
        tr.fetch_with_short_locks(lambda: Database(path), get=boom, now=clock(T0))
    with Database(path) as d:
        st = dd.trending_status(d)
    assert st.last_attempt_status == "failed" and st.last_success is None
    assert isinstance(T0, datetime)
