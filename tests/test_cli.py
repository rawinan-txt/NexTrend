import pytest

from nextrend.cli.main import main
from tests.conftest import FIXTURES


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("NEXTREND_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _real_looking_copy(env, name, new_name):
    """CLI refuses synthetic fixtures by design; tests strip the marker and rename (test-only)."""
    dest = env / new_name
    lines = (FIXTURES / name).read_bytes().splitlines(keepends=True)
    dest.write_bytes(b"".join(ln for ln in lines if b"NEXTREND-SYNTHETIC-FIXTURE" not in ln))
    return dest


def test_init_db_and_config_check_work_without_credentials(env, capsys):
    assert main(["init-db"]) == 0
    assert main(["config-check"]) == 0
    out = capsys.readouterr().out
    assert "NOT SET" in out
    assert "offline" in out.lower()


def test_trends_import_and_idempotent_reimport(env, capsys):
    main(["init-db"])
    f = _real_looking_copy(env, "synthetic_multiTimeline_weekly_th.csv", "multiTimeline.csv")
    assert main(["trends", "import-timeseries", str(f)]) == 0
    assert main(["trends", "import-timeseries", str(f)]) == 0
    out = capsys.readouterr().out
    assert "succeeded" in out and "duplicate" in out


def test_trends_import_failure_returns_nonzero(env, capsys):
    main(["init-db"])
    f = _real_looking_copy(env, "synthetic_multiTimeline_worldwide.csv", "ww.csv")
    assert main(["trends", "import-timeseries", str(f)]) == 1
    assert "Thailand" in capsys.readouterr().out


def test_cli_refuses_synthetic_fixture(env, capsys):
    main(["init-db"])
    code = main(
        ["trends", "import-timeseries", str(FIXTURES / "synthetic_multiTimeline_weekly_th.csv")]
    )
    assert code == 2
    assert "synthetic" in capsys.readouterr().err


def test_related_queries_cli(env, capsys):
    main(["init-db"])
    f = _real_looking_copy(env, "synthetic_relatedQueries_th.csv", "relatedQueries.csv")
    assert main(["trends", "import-related", str(f), "--keyword", "ครีมกันแดด", "--geo", "TH"]) == 0


def test_youtube_is_disabled_by_default_and_says_so(env, capsys):
    main(["init-db"])
    for argv in (
        ["youtube", "discover", "--query", "x"],
        ["youtube", "chart"],
        ["youtube", "snapshot"],
        ["youtube", "comments", "--video-id", "abc"],
        ["validate-live", "--youtube"],
    ):
        assert main(argv) == 2, argv
        err = capsys.readouterr().err
        assert "deferred" in err and "NEXTREND_ENABLE_YOUTUBE" in err, argv


def test_youtube_disabled_even_with_a_key(env, capsys, monkeypatch):
    monkeypatch.setenv("YOUTUBE_API_KEY", "test-key-not-real")
    main(["init-db"])
    assert main(["youtube", "chart"]) == 2
    assert "deferred" in capsys.readouterr().err


def test_youtube_purge_still_works_while_disabled(env, capsys):
    # retention compliance for any previously collected data must never be blocked
    main(["init-db"])
    assert main(["youtube", "purge", "--dry-run"]) == 0


def test_config_check_reports_youtube_deferred(env, capsys):
    assert main(["config-check"]) == 0
    out = capsys.readouterr().out
    assert "youtube_enabled: False" in out and "deferred" in out


def test_youtube_commands_fail_clearly_without_key(env, capsys, monkeypatch):
    monkeypatch.setenv("NEXTREND_ENABLE_YOUTUBE", "1")
    main(["init-db"])
    assert main(["youtube", "discover", "--query", "x"]) == 2
    err = capsys.readouterr().err
    assert "YOUTUBE_API_KEY" in err


def test_youtube_quota_status_works_without_key(env, capsys):
    main(["init-db"])
    assert main(["youtube", "quota"]) == 0
    assert "search_calls" in capsys.readouterr().out


def test_runs_quality_coverage_and_seeds(env, capsys):
    main(["init-db"])
    f = _real_looking_copy(env, "synthetic_multiTimeline_bad_values.csv", "bad.csv")
    main(["trends", "import-timeseries", str(f)])
    assert main(["seeds", "sync"]) == 0
    assert main(["runs"]) == 0
    report = env / "dq.md"
    assert main(["quality-report", "--output", str(report)]) == 0
    assert "Data Quality Report" in report.read_text("utf-8")
    assert main(["coverage"]) == 0
    out = capsys.readouterr().out
    assert "partial" in out
    assert "google_trends_csv" in out
    assert "youtube_data_api_v3" in out


def test_commands_before_init_give_helpful_error(env, capsys):
    assert main(["runs"]) == 2
    assert "init-db" in capsys.readouterr().err


def test_validate_live_without_inputs_explains_what_is_needed(env, capsys):
    assert main(["validate-live"]) == 2
    err = capsys.readouterr().err
    assert "--trends-csv" in err and "--youtube" in err


def test_validate_live_youtube_without_key_is_a_clear_error(env, capsys, monkeypatch):
    monkeypatch.setenv("NEXTREND_ENABLE_YOUTUBE", "1")
    assert main(["validate-live", "--youtube"]) == 2
    assert "YOUTUBE_API_KEY" in capsys.readouterr().err


def test_validate_live_trends_uses_separate_validation_db_and_writes_report(env, capsys):
    f = _real_looking_copy(env, "synthetic_multiTimeline_weekly_th.csv", "multiTimeline.csv")
    assert main(["validate-live", "--trends-csv", str(f)]) == 0
    vdir = env / "data" / "validation"
    assert (vdir / "database" / "nextrend.duckdb").is_file()
    assert not (env / "data" / "database" / "nextrend.duckdb").exists()
    report = (vdir / "live-validation-report.md").read_text("utf-8")
    assert "re-import is duplicate" in report and "**FAIL**" not in report


def test_validate_live_checks_all_inputs_before_importing_anything(env, capsys):
    good = _real_looking_copy(env, "synthetic_multiTimeline_weekly_th.csv", "multiTimeline.csv")
    code = main(
        ["validate-live", "--trends-csv", str(good), "--trends-csv", str(env / "missing.csv")]
    )
    assert code == 2
    assert "missing.csv" in capsys.readouterr().err
    assert not (env / "data" / "validation" / "database" / "nextrend.duckdb").exists()


def test_validate_live_non_thailand_export_reports_fail_and_exit_1(env, capsys):
    ww = _real_looking_copy(env, "synthetic_multiTimeline_worldwide.csv", "ww.csv")
    assert main(["validate-live", "--trends-csv", str(ww)]) == 1
    assert "**FAIL**" in capsys.readouterr().out


def test_validate_live_refuses_main_data_dir(env, capsys):
    good = _real_looking_copy(env, "synthetic_multiTimeline_weekly_th.csv", "multiTimeline.csv")
    code = main(["validate-live", "--trends-csv", str(good), "--data-dir", str(env / "data")])
    assert code == 2
    assert "separate" in capsys.readouterr().err
