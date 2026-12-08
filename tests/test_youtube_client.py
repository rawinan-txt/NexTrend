import httpx
import pytest

from nextrend.collectors.youtube.client import (
    CommentsDisabled,
    QuotaExhausted,
    YouTubeApiError,
    YouTubeClient,
)
from nextrend.collectors.youtube.quota import QuotaLedger
from nextrend.config.settings import ConfigError
from tests.youtube_payloads import error_response, videos_response

KEY = "test-key-not-real"


def _client(db, handler, max_attempts=3):
    ledger = QuotaLedger(db, unit_budget=50, search_budget=5)
    sleeps = []
    client = YouTubeClient(
        KEY,
        ledger,
        transport=httpx.MockTransport(handler),
        max_attempts=max_attempts,
        sleep=sleeps.append,
    )
    return client, ledger, sleeps


def test_missing_key_raises_config_error(db):
    with pytest.raises(ConfigError):
        YouTubeClient("", QuotaLedger(db, unit_budget=1, search_budget=1))


def test_successful_call_returns_payload_and_charges_quota(db):
    seen = {}

    def handler(request):
        seen["url"] = request.url
        return httpx.Response(200, json=videos_response([]))

    client, ledger, _ = _client(db, handler)
    resp = client.call("videos.list", {"part": "statistics", "id": "a,b"})
    assert resp.payload["kind"] == "youtube#videoListResponse"
    assert resp.http_status == 200
    assert "key" not in resp.safe_params
    assert seen["url"].path == "/youtube/v3/videos"
    assert seen["url"].params["key"] == KEY
    assert ledger.used("units") == 1


def test_transient_5xx_is_retried_with_backoff_and_every_attempt_is_charged(db):
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) < 3:
            return httpx.Response(503, json=error_response(503, "backendError"))
        return httpx.Response(200, json=videos_response([]))

    client, ledger, sleeps = _client(db, handler)
    client.call("videos.list", {"part": "id", "id": "a"})
    assert len(calls) == 3
    assert sleeps == [1.0, 2.0]  # exponential backoff
    assert ledger.used("units") == 3


def test_rate_limit_is_retried(db):
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(403, json=error_response(403, "rateLimitExceeded"))
        return httpx.Response(200, json=videos_response([]))

    client, _, _ = _client(db, handler)
    client.call("videos.list", {"part": "id", "id": "a"})
    assert len(calls) == 2


def test_network_error_is_retried_then_fails_cleanly(db):
    def handler(request):
        raise httpx.ConnectError("boom", request=request)

    client, _, sleeps = _client(db, handler)
    with pytest.raises(YouTubeApiError) as exc:
        client.call("videos.list", {"part": "id", "id": "a"})
    assert len(sleeps) == 2
    assert KEY not in str(exc.value)


def test_quota_exceeded_is_not_retried(db):
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(403, json=error_response(403, "quotaExceeded"))

    client, _, _ = _client(db, handler)
    with pytest.raises(QuotaExhausted):
        client.call("videos.list", {"part": "id", "id": "a"})
    assert len(calls) == 1


def test_comments_disabled_is_a_specific_error(db):
    def handler(request):
        return httpx.Response(403, json=error_response(403, "commentsDisabled"))

    client, _, _ = _client(db, handler)
    with pytest.raises(CommentsDisabled):
        client.call("commentThreads.list", {"part": "snippet", "videoId": "v"})


def test_bad_request_error_never_leaks_the_key(db):
    def handler(request):
        return httpx.Response(400, json=error_response(400, "badRequest", f"bad url {request.url}"))

    client, _, _ = _client(db, handler)
    with pytest.raises(YouTubeApiError) as exc:
        client.call("videos.list", {"part": "id", "id": "a"})
    assert KEY not in str(exc.value)
    assert exc.value.reason == "badRequest"


def test_non_json_response_is_an_unexpected_response_error(db):
    def handler(request):
        return httpx.Response(200, text="<html>oops</html>")

    client, _, _ = _client(db, handler)
    with pytest.raises(YouTubeApiError, match="unexpected"):
        client.call("videos.list", {"part": "id", "id": "a"})


# Shape observed live on 2026-12-05 (deliberately invalid key, videos.list): HTTP 400,
# reason "badRequest", message "API key not valid. Please pass a valid API key."
def test_invalid_key_error_gives_actionable_hint(db):
    def handler(request):
        return httpx.Response(
            400,
            json=error_response(
                400, "badRequest", "API key not valid. Please pass a valid API key."
            ),
        )

    client, _, _ = _client(db, handler)
    with pytest.raises(YouTubeApiError) as exc:
        client.call("videos.list", {"part": "id", "chart": "mostPopular"})
    assert "YOUTUBE_API_KEY" in str(exc.value)


# Documented (not yet observed live): API not enabled for the Cloud project.
def test_api_not_enabled_error_gives_actionable_hint(db):
    def handler(request):
        return httpx.Response(
            403,
            json=error_response(
                403, "accessNotConfigured", "YouTube Data API v3 has not been used"
            ),
        )

    client, _, _ = _client(db, handler)
    with pytest.raises(YouTubeApiError) as exc:
        client.call("videos.list", {"part": "id", "chart": "mostPopular"})
    assert "Enable" in str(exc.value)
