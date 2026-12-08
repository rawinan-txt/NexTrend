"""Minimal, quota-aware HTTP client for the official YouTube Data API v3 (read-only).

* Authenticates with an API key from configuration (never hard-coded, never logged).
* Charges the quota ledger before each attempt (Google charges failed requests too).
* Retries transient failures (5xx, rateLimitExceeded, network errors) with exponential backoff.
* Stops immediately on quotaExceeded.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx

from nextrend.collectors.youtube.quota import QuotaLedger
from nextrend.config.settings import ConfigError

log = logging.getLogger(__name__)

BASE_URL = "https://www.googleapis.com/youtube/v3"
_TRANSIENT_REASONS = {"rateLimitExceeded", "userRateLimitExceeded", "backendError", "internalError"}


class YouTubeApiError(RuntimeError):
    def __init__(self, message: str, *, status: int | None = None, reason: str | None = None):
        super().__init__(message)
        self.status = status
        self.reason = reason


class QuotaExhausted(YouTubeApiError):
    """Google reports the project's daily quota is used up."""


class CommentsDisabled(YouTubeApiError):
    """The video has comments disabled (403 commentsDisabled)."""


@dataclass(frozen=True)
class ApiResponse:
    endpoint: str
    safe_params: dict[str, Any]
    http_status: int
    payload: dict[str, Any]


def _reason(resp: httpx.Response) -> tuple[str | None, str]:
    try:
        err = resp.json().get("error", {})
        errors = err.get("errors") or [{}]
        return errors[0].get("reason"), str(err.get("message", ""))
    except (ValueError, AttributeError):
        return None, ""


def _setup_hint(reason: str | None, message: str) -> str:
    """Actionable hints for first-time setup errors (no secrets included)."""
    if "API key not valid" in message or reason in {"keyInvalid", "keyExpired"}:
        return (
            " → Check YOUTUBE_API_KEY in your .env (copy the key exactly; "
            "restrict it to YouTube Data API v3)."
        )
    if reason in {"accessNotConfigured", "SERVICE_DISABLED"} or "has not been used" in message:
        return (
            " → Enable 'YouTube Data API v3' for this Google Cloud project "
            "(APIs & Services → Library), wait a few minutes, retry."
        )
    return ""


class YouTubeClient:
    def __init__(
        self,
        api_key: str | None,
        ledger: QuotaLedger,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 20.0,
        max_attempts: int = 3,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not api_key:
            raise ConfigError("YOUTUBE_API_KEY is not set; YouTube collection is unavailable.")
        self._key = api_key
        self.ledger = ledger
        self.max_attempts = max_attempts
        self._sleep = sleep
        self._http = httpx.Client(base_url=BASE_URL, transport=transport, timeout=timeout)

    def close(self) -> None:
        self._http.close()

    def _redact(self, text: str) -> str:
        return text.replace(self._key, "***") if self._key else text

    def call(self, endpoint: str, params: dict[str, Any]) -> ApiResponse:
        resource = endpoint.split(".")[0]
        safe = {k: v for k, v in params.items() if k != "key"}
        last_error: YouTubeApiError | None = None
        for attempt in range(1, self.max_attempts + 1):
            self.ledger.charge(endpoint)  # raises QuotaBudgetExceeded before sending
            try:
                resp = self._http.get(f"/{resource}", params={**safe, "key": self._key})
            except httpx.HTTPError as exc:
                last_error = YouTubeApiError(
                    f"{endpoint}: network error {type(exc).__name__}: {self._redact(str(exc))}"
                )
            else:
                if resp.status_code == 200:
                    try:
                        payload = resp.json()
                    except ValueError as exc:
                        raise YouTubeApiError(
                            f"{endpoint}: unexpected non-JSON response", status=200
                        ) from exc
                    if not isinstance(payload, dict):
                        raise YouTubeApiError(f"{endpoint}: unexpected response shape", status=200)
                    return ApiResponse(endpoint, safe, 200, payload)
                reason, message = _reason(resp)
                text = f"{endpoint}: HTTP {resp.status_code} {reason or ''} {self._redact(message)}".strip()
                text += _setup_hint(reason, message)
                if reason == "quotaExceeded":
                    raise QuotaExhausted(text, status=resp.status_code, reason=reason)
                if reason == "commentsDisabled":
                    raise CommentsDisabled(text, status=resp.status_code, reason=reason)
                last_error = YouTubeApiError(text, status=resp.status_code, reason=reason)
                transient = (
                    resp.status_code >= 500
                    or resp.status_code == 429
                    or reason in _TRANSIENT_REASONS
                )
                if not transient:
                    raise last_error
            if attempt < self.max_attempts:
                delay = float(2 ** (attempt - 1))
                log.warning(
                    "YouTube %s attempt %d failed; retrying in %.0fs", endpoint, attempt, delay
                )
                self._sleep(delay)
        if last_error is None:  # pragma: no cover - loop always sets it
            raise YouTubeApiError(f"{endpoint}: no attempts made")
        raise last_error
