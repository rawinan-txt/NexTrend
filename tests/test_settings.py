from pathlib import Path

import pytest

from nextrend.config.settings import ConfigError, Settings


def test_missing_api_key_is_allowed_for_offline_use(tmp_path, monkeypatch):
    monkeypatch.setenv("NEXTREND_DATA_DIR", str(tmp_path))
    s = Settings.from_env()
    assert s.youtube_api_key is None
    assert s.has_youtube_credentials is False


def test_require_youtube_key_raises_clear_error(tmp_path):
    s = Settings(data_dir=tmp_path)
    with pytest.raises(ConfigError, match="YOUTUBE_API_KEY"):
        s.require_youtube_key()


def test_budgets_are_parsed_from_env(tmp_path, monkeypatch):
    monkeypatch.setenv("NEXTREND_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("YOUTUBE_DAILY_UNIT_BUDGET", "500")
    monkeypatch.setenv("YOUTUBE_DAILY_SEARCH_BUDGET", "5")
    s = Settings.from_env()
    assert s.youtube_daily_unit_budget == 500
    assert s.youtube_daily_search_budget == 5


def test_budget_above_free_default_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setenv("NEXTREND_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("YOUTUBE_DAILY_UNIT_BUDGET", "20000")
    with pytest.raises(ConfigError, match="10000"):
        Settings.from_env()


def test_non_numeric_budget_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setenv("NEXTREND_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("YOUTUBE_DAILY_UNIT_BUDGET", "lots")
    with pytest.raises(ConfigError, match="YOUTUBE_DAILY_UNIT_BUDGET"):
        Settings.from_env()


def test_dotenv_file_is_loaded_when_enabled(tmp_path, monkeypatch):
    monkeypatch.delenv("NEXTREND_DISABLE_DOTENV")
    monkeypatch.chdir(tmp_path)
    Path(".env").write_text("YOUTUBE_API_KEY=abc123\n# comment\nYOUTUBE_RETENTION_DAYS=14\n")
    s = Settings.from_env()
    assert s.youtube_api_key == "abc123"
    assert s.youtube_retention_days == 14


def test_repr_never_contains_api_key(tmp_path):
    s = Settings(data_dir=tmp_path, youtube_api_key="SUPERSECRET")
    assert "SUPERSECRET" not in repr(s)
    assert "SUPERSECRET" not in str(s.describe())


def test_retention_above_policy_limit_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setenv("NEXTREND_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("YOUTUBE_RETENTION_DAYS", "365")
    with pytest.raises(ConfigError, match="30"):
        Settings.from_env()
