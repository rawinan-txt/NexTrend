"""Persistent YouTube quota accounting with self-imposed daily budgets.

Costs verified 2026-12-05 at https://developers.google.com/youtube/v3/determine_quota_cost :
* search.list draws from a separate default bucket of 100 calls/day (1 per call);
* videos.list, channels.list, commentThreads.list cost 1 unit (10,000 units/day default).
* Every request — including failed/invalid ones — costs quota, so retries are charged too.
* Daily quotas reset at midnight Pacific Time.

The legacy model (search.list = 100 units) can be selected with
YOUTUBE_SEARCH_QUOTA_MODEL=units_100 as a conservative fallback if Google's console shows it.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from nextrend.storage.db import Database, utcnow

PACIFIC = ZoneInfo("America/Los_Angeles")

# endpoint -> (bucket, cost) under the current official model
COSTS_SEPARATE_BUCKET: dict[str, tuple[str, int]] = {
    "search.list": ("search_calls", 1),
    "videos.list": ("units", 1),
    "channels.list": ("units", 1),
    "commentThreads.list": ("units", 1),
}
COSTS_LEGACY = {**COSTS_SEPARATE_BUCKET, "search.list": ("units", 100)}


class QuotaBudgetExceeded(RuntimeError):
    """The self-imposed NexTrend budget would be exceeded. No request was sent."""


def pacific_day(utc_naive: datetime) -> date:
    return utc_naive.replace(tzinfo=UTC).astimezone(PACIFIC).date()


class QuotaLedger:
    def __init__(
        self,
        db: Database,
        *,
        unit_budget: int,
        search_budget: int,
        search_model: str = "separate_bucket",
        now=utcnow,
    ) -> None:
        self.db = db
        self.budgets = {"units": unit_budget, "search_calls": search_budget}
        self.costs = COSTS_LEGACY if search_model == "units_100" else COSTS_SEPARATE_BUCKET
        self.now = now
        self.run_id: str | None = None

    def cost_of(self, endpoint: str) -> tuple[str, int]:
        if endpoint not in self.costs:
            raise ValueError(
                f"Endpoint {endpoint!r} is not allowed by NexTrend (read-only list calls only)"
            )
        return self.costs[endpoint]

    def used(self, bucket: str, day: date | None = None) -> int:
        day = day or pacific_day(self.now())
        row = self.db.conn.execute(
            "SELECT coalesce(sum(cost), 0) FROM youtube_quota_ledger WHERE quota_day = ? AND bucket = ?",
            [day, bucket],
        ).fetchone()
        return int(row[0])

    def remaining(self, bucket: str) -> int:
        return max(self.budgets[bucket] - self.used(bucket), 0)

    def check(self, endpoint: str, times: int = 1) -> None:
        bucket, cost = self.cost_of(endpoint)
        needed = cost * times
        if self.used(bucket) + needed > self.budgets[bucket]:
            raise QuotaBudgetExceeded(
                f"NexTrend daily budget for {bucket} would be exceeded by {endpoint} "
                f"(used {self.used(bucket)}, need {needed}, budget {self.budgets[bucket]}). "
                "Budgets reset at midnight Pacific Time."
            )

    def charge(self, endpoint: str) -> None:
        """Check the budget, then record one request. Call BEFORE sending the request."""
        self.check(endpoint)
        bucket, cost = self.cost_of(endpoint)
        now = self.now()
        self.db.conn.execute(
            "INSERT INTO youtube_quota_ledger (quota_day, bucket, cost, endpoint, run_id, recorded_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            [pacific_day(now), bucket, cost, endpoint, self.run_id, now],
        )

    def summary(self) -> dict[str, dict[str, int]]:
        return {
            b: {"used": self.used(b), "budget": self.budgets[b], "remaining": self.remaining(b)}
            for b in self.budgets
        }
