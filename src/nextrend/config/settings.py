"""Runtime configuration loaded from environment variables (and an optional local .env).

Secrets are never logged: `describe()` and `repr()` redact the API key.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

# Official YouTube Data API v3 defaults (verified 2026-12-05 against
# https://developers.google.com/youtube/v3/determine_quota_cost):
# 10,000 units/day for most endpoints + a separate 100 search.list calls/day.
OFFICIAL_DAILY_UNITS = 10_000
OFFICIAL_DAILY_SEARCH_CALLS = 100
SEARCH_QUOTA_MODELS = ("separate_bucket", "units_100")
# YouTube API Services Developer Policies: non-authorized API data may be stored <= 30 days.
YOUTUBE_MAX_RETENTION_DAYS = 30


class ConfigError(ValueError):
    """Raised for invalid or missing configuration. Message is safe to show users."""


def _load_dotenv(path: Path) -> None:
    """Minimal .env loader: KEY=VALUE lines, '#' comments. Existing env vars win."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def _int_env(
    name: str,
    default: int,
    *,
    minimum: int,
    maximum: int | None = None,
    reason: str = "the free default (NexTrend is zero-budget: do not request paid quota)",
) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got {raw!r}") from exc
    if value < minimum:
        raise ConfigError(f"{name} must be >= {minimum}, got {value}")
    if maximum is not None and value > maximum:
        raise ConfigError(f"{name}={value} exceeds {maximum}, the maximum allowed by {reason}.")
    return value


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    youtube_api_key: str | None = field(default=None, repr=False)
    youtube_daily_unit_budget: int = 2_000
    youtube_daily_search_budget: int = 20
    youtube_search_quota_model: str = "separate_bucket"
    youtube_retention_days: int = 30
    # YouTube is deferred from the MVP (D25): code kept, disabled unless explicitly enabled.
    youtube_enabled: bool = False

    @classmethod
    def from_env(cls) -> Settings:
        if os.environ.get("NEXTREND_DISABLE_DOTENV") != "1":
            _load_dotenv(Path.cwd() / ".env")
        model = os.environ.get("YOUTUBE_SEARCH_QUOTA_MODEL", "separate_bucket").strip()
        if model not in SEARCH_QUOTA_MODELS:
            raise ConfigError(
                f"YOUTUBE_SEARCH_QUOTA_MODEL must be one of {SEARCH_QUOTA_MODELS}, got {model!r}"
            )
        key = os.environ.get("YOUTUBE_API_KEY", "").strip() or None
        return cls(
            youtube_enabled=os.environ.get("NEXTREND_ENABLE_YOUTUBE", "").strip() == "1",
            data_dir=Path(os.environ.get("NEXTREND_DATA_DIR", "./data")).resolve(),
            youtube_api_key=key,
            youtube_daily_unit_budget=_int_env(
                "YOUTUBE_DAILY_UNIT_BUDGET", 2_000, minimum=0, maximum=OFFICIAL_DAILY_UNITS
            ),
            youtube_daily_search_budget=_int_env(
                "YOUTUBE_DAILY_SEARCH_BUDGET", 20, minimum=0, maximum=OFFICIAL_DAILY_SEARCH_CALLS
            ),
            youtube_search_quota_model=model,
            youtube_retention_days=_int_env(
                "YOUTUBE_RETENTION_DAYS",
                30,
                minimum=1,
                maximum=YOUTUBE_MAX_RETENTION_DAYS,
                reason="the YouTube API Services 30-day storage limit",
            ),
        )

    # Derived paths -----------------------------------------------------------------
    @property
    def database_path(self) -> Path:
        return self.data_dir / "database" / "nextrend.duckdb"

    @property
    def raw_dir(self) -> Path:
        return self.data_dir / "raw"

    @property
    def has_youtube_credentials(self) -> bool:
        return bool(self.youtube_api_key)

    def require_youtube_enabled(self) -> None:
        if not self.youtube_enabled:
            raise ConfigError(
                "The YouTube integration is deferred (not in the MVP scope) and disabled. It has "
                "never been verified against the live API. To use it experimentally, set "
                "NEXTREND_ENABLE_YOUTUBE=1 in .env (and add YOUTUBE_API_KEY)."
            )

    def require_youtube_key(self) -> str:
        if not self.youtube_api_key:
            raise ConfigError(
                "YOUTUBE_API_KEY is not set. Copy .env.example to .env and add a free "
                "YouTube Data API v3 key (see README → 'YouTube API key setup'). "
                "Offline commands (CSV import, reports) work without it."
            )
        return self.youtube_api_key

    def describe(self) -> dict[str, object]:
        """Safe, human-readable view of the configuration (API key redacted)."""
        return {
            "data_dir": str(self.data_dir),
            "database_path": str(self.database_path),
            "youtube_enabled": self.youtube_enabled,
            "youtube_api_key": "set (redacted)" if self.youtube_api_key else "NOT SET",
            "youtube_daily_unit_budget": self.youtube_daily_unit_budget,
            "youtube_daily_search_budget": self.youtube_daily_search_budget,
            "youtube_search_quota_model": self.youtube_search_quota_model,
            "youtube_retention_days": self.youtube_retention_days,
        }
