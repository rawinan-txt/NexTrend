"""Shared fixtures. All tests run against a temporary data dir — never ./data."""

from __future__ import annotations

from pathlib import Path

import pytest

from nextrend.config.settings import Settings
from nextrend.storage.db import Database

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch):
    """Make sure a developer's real .env / API key can never leak into tests."""
    for var in (
        "YOUTUBE_API_KEY",
        "NEXTREND_DATA_DIR",
        "YOUTUBE_DAILY_UNIT_BUDGET",
        "YOUTUBE_DAILY_SEARCH_BUDGET",
        "YOUTUBE_SEARCH_QUOTA_MODEL",
        "YOUTUBE_RETENTION_DAYS",
        "NEXTREND_ENABLE_YOUTUBE",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("NEXTREND_DISABLE_DOTENV", "1")


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(data_dir=tmp_path / "data", youtube_api_key="test-key-not-real")


@pytest.fixture
def db(settings) -> Database:
    database = Database(settings.database_path)
    database.init_schema()
    yield database
    database.close()
