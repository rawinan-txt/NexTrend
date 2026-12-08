"""Tests for the live-validation *checker logic*.

These use mocks and synthetic fixtures only, to prove the checker detects correct and incorrect
behaviour. They are NOT live validation; real results come only from `nextrend validate-live`
run with a genuine export / real API key.
"""

from datetime import timedelta

import httpx

from nextrend.collectors.youtube.client import YouTubeClient
from nextrend.collectors.youtube.quota import QuotaLedger
from nextrend.collectors.youtube.service import YouTubeCollector
from nextrend.validation.live import (
    render_report,
    validate_quality,
    validate_trends_related,
    validate_trends_timeseries,
    validate_youtube,
)
from tests.conftest import FIXTURES
from tests.test_youtube_collector import T0, Clock, FakeApi
from tests.youtube_payloads import (
    channels_response,
    comment_threads_response,
    error_response,
    video_item,
    videos_response,
)

KEY = "test-key-not-real"


def _neutral_copy(tmp_path, name, new_name):
    lines = (FIXTURES / name).read_bytes().splitlines(keepends=True)
    dest = tmp_path / new_name
    dest.write_bytes(b"".join(ln for ln in lines if b"NEXTREND-SYNTHETIC-FIXTURE" not in ln))
    return dest


def _failed(checks):
    return [c for c in checks if not c.passed]


def test_trends_timeseries_checks_pass_for_valid_export(db, settings, tmp_path):
    f = _neutral_copy(tmp_path, "synthetic_multiTimeline_weekly_th.csv", "multiTimeline.csv")
    checks = validate_trends_timeseries(db, settings, f)
    assert _failed(checks) == []
    names = {c.name for c in checks}
    assert {"re-import is duplicate", "raw file preserved byte-for-byte", "Thailand geo"} <= names


def test_trends_checks_fail_for_non_thailand_export(db, settings, tmp_path):
    f = _neutral_copy(tmp_path, "synthetic_multiTimeline_worldwide.csv", "ww.csv")
    checks = validate_trends_timeseries(db, settings, f)
    assert any(c.name == "import status" and not c.passed for c in checks)


def test_trends_checks_survive_file_already_imported(db, settings, tmp_path):
    f = _neutral_copy(tmp_path, "synthetic_multiTimeline_weekly_th.csv", "multiTimeline.csv")
    validate_trends_timeseries(db, settings, f)
    again = validate_trends_timeseries(db, settings, f)
    assert _failed(again) == []


def test_related_checks_pass(db, settings, tmp_path):
    f = _neutral_copy(tmp_path, "synthetic_relatedQueries_th.csv", "relatedQueries.csv")
    checks = validate_trends_related(db, settings, f, keyword="ครีมกันแดด", geo="TH")
    assert _failed(checks) == []


def _yt(db, api, clock):
    ledger = QuotaLedger(db, unit_budget=50, search_budget=2, now=clock)
    client = YouTubeClient(KEY, ledger, transport=httpx.MockTransport(api), sleep=lambda s: None)
    return YouTubeCollector(db, client, now=clock)


def test_youtube_checks_pass_with_well_behaved_api(db):
    clock = Clock(T0)
    api = FakeApi()
    api.add("videos", videos_response([video_item("vidA", comments="3"), video_item("vidB")]))
    api.add("channels", channels_response(["UCsynthetic1"]))
    api.add("videos", videos_response([video_item("vidA", views="1100"), video_item("vidB")]))
    api.add("commentThreads", comment_threads_response("vidA", n=2))
    api.add("commentThreads", comment_threads_response("vidA", n=2))

    def fake_sleep(seconds):
        clock.t = clock.t + timedelta(seconds=seconds)

    checks = validate_youtube(db, _yt(db, api, clock), api_key=KEY, sleep=fake_sleep, chart_size=2)
    assert _failed(checks) == [], _failed(checks)
    names = {c.name for c in checks}
    assert {
        "second snapshot appended",
        "comment re-collection idempotent",
        "raw responses free of API key",
    } <= names


def test_youtube_checks_fail_when_chart_is_empty(db):
    clock = Clock(T0)
    api = FakeApi()
    api.add("videos", videos_response([]))
    checks = validate_youtube(db, _yt(db, api, clock), api_key=KEY, sleep=lambda s: None)
    assert any(c.name == "TH chart returned videos" and not c.passed for c in checks)


def test_youtube_checks_report_api_error_instead_of_crashing(db):
    clock = Clock(T0)
    api = FakeApi()
    api.add("videos", error_response(400, "badRequest", "API key not valid."), status=400)
    checks = validate_youtube(db, _yt(db, api, clock), api_key=KEY, sleep=lambda s: None)
    failed = _failed(checks)
    assert failed and "API key" in failed[0].detail


def test_quality_check_and_report_render(db, settings, tmp_path):
    f = _neutral_copy(tmp_path, "synthetic_multiTimeline_weekly_th.csv", "multiTimeline.csv")
    checks = validate_trends_timeseries(db, settings, f) + validate_quality(db)
    report = render_report(checks, data_label="MOCKED (unit test)", inputs={"trends": f.name})
    assert "Live Data Validation Report" in report
    assert "MOCKED (unit test)" in report
    assert "PASS" in report
    assert KEY not in report


# --- honesty of checks (independent review, 2026-12-05) ---------------------------------
def test_skipped_checks_are_not_counted_as_pass(db):
    clock = Clock(T0)
    api = FakeApi()
    api.add("videos", videos_response([video_item("vidA", comments=None)]))
    api.add("channels", channels_response(["UCsynthetic1"]))
    api.add("videos", videos_response([video_item("vidA", comments=None)]))

    def fake_sleep(seconds):
        clock.t = clock.t + timedelta(seconds=seconds)

    checks = validate_youtube(db, _yt(db, api, clock), api_key=KEY, sleep=fake_sleep, chart_size=1)
    skipped = [c for c in checks if c.status == "SKIPPED"]
    assert skipped and all(not c.passed for c in skipped)
    report = render_report(checks, data_label="MOCKED (unit test)", inputs={})
    assert "SKIPPED" in report and "INCOMPLETE" in report


def test_comments_disabled_is_skipped_not_pass(db):
    clock = Clock(T0)
    api = FakeApi()
    api.add("videos", videos_response([video_item("vidA", comments="3")]))
    api.add("channels", channels_response(["UCsynthetic1"]))
    api.add("videos", videos_response([video_item("vidA", comments="3")]))
    api.add("commentThreads", error_response(403, "commentsDisabled"), status=403)
    api.add("commentThreads", error_response(403, "commentsDisabled"), status=403)

    def fake_sleep(seconds):
        clock.t = clock.t + timedelta(seconds=seconds)

    checks = validate_youtube(db, _yt(db, api, clock), api_key=KEY, sleep=fake_sleep, chart_size=1)
    by_name = {c.name: c for c in checks}
    assert by_name["comments collected"].status == "SKIPPED"


def test_author_check_ignores_author_text_inside_values(db):
    clock = Clock(T0)
    api = FakeApi()
    item = video_item("vidA", comments="3")
    item["snippet"]["description"] = 'quote: "author unknown"'
    api.add("videos", videos_response([item]))
    api.add("channels", channels_response(["UCsynthetic1"]))
    api.add("videos", videos_response([item]))
    api.add("commentThreads", comment_threads_response("vidA", n=2))
    api.add("commentThreads", comment_threads_response("vidA", n=2))

    def fake_sleep(seconds):
        clock.t = clock.t + timedelta(seconds=seconds)

    checks = validate_youtube(db, _yt(db, api, clock), api_key=KEY, sleep=fake_sleep, chart_size=1)
    by_name = {c.name: c for c in checks}
    assert by_name["comment author identity not stored"].status == "PASS"


def test_rerun_on_existing_validation_db_scopes_snapshot_check_to_this_run(db):
    clock = Clock(T0)

    def fake_sleep(seconds):
        clock.t = clock.t + timedelta(seconds=seconds)

    for _ in range(2):
        clock.t = clock.t + timedelta(minutes=5)  # real runs never share a timestamp
        api = FakeApi()
        api.add("videos", videos_response([video_item("vidA", comments=None)]))
        api.add("channels", channels_response(["UCsynthetic1"]))
        api.add("videos", videos_response([video_item("vidA", comments=None)]))
        checks = validate_youtube(
            db, _yt(db, api, clock), api_key=KEY, sleep=fake_sleep, chart_size=1
        )
        snap = {c.name: c for c in checks}["second snapshot appended"]
        assert snap.status == "PASS"
        assert "1/1" in snap.detail


def test_ingestion_warnings_are_shown_in_import_detail(db, settings, tmp_path):
    import os
    from datetime import UTC, datetime

    f = _neutral_copy(tmp_path, "synthetic_multiTimeline_weekly_th.csv", "multiTimeline.csv")
    ts = datetime(2025, 1, 22, tzinfo=UTC).timestamp()
    os.utime(f, (ts, ts))
    checks = validate_trends_timeseries(db, settings, f)
    status = next(c for c in checks if c.name == "import status")
    assert status.passed
    assert "possibly_incomplete_period" in status.detail
