"""Tests of the `validate-live --analytics` checker logic (synthetic data only; NOT live validation)."""

from datetime import date, timedelta

import pytest

from nextrend.analytics import signals
from nextrend.cli.main import main
from nextrend.ingestion.google_trends import import_timeseries
from nextrend.storage.db import Database
from nextrend.validation.live import validate_analytics
from tests.test_cli import _real_looking_copy
from tests.test_live_validation import _neutral_copy

RULES = """
version = "v"
[[rules]]
rule_id = "b"
label = "product_purchase"
priority = 1
pattern = "buy"
"""
START = date(2025, 1, 5)
SECRET = "buy item1"


@pytest.fixture
def rules(tmp_path):
    p = tmp_path / "rules.toml"
    p.write_text(RULES, encoding="utf-8")
    return p


def _raw(db, rid):
    db.conn.execute(
        "INSERT OR IGNORE INTO raw_file VALUES (?, 'google_trends_csv', 'x.csv', 'x', 1, 'run', now()::TIMESTAMP)",
        [rid],
    )


def _series(db, sid, values, *, raw="rawA", start=START, keyword="kw", resolution="weekly"):
    _raw(db, raw)
    db.conn.execute(
        "INSERT INTO google_trends_series VALUES (?, ?, 'run', ?, 'TH', NULL, 'file_header', ?, "
        "'web', NULL, ?, ?, now())",
        [sid, raw, keyword, resolution, start, start + timedelta(weeks=len(values) - 1)],
    )
    for i, v in enumerate(values):
        db.conn.execute(
            "INSERT INTO google_trends_observation VALUES (?, ?, ?, ?, false)",
            [sid, start + timedelta(weeks=i), v, str(v)],
        )


def _related(db, raw="rawA", n=5, n_buy=5, keyword="kw"):
    _raw(db, raw)
    for r in range(1, n + 1):
        q = f"buy item{r}" if r <= n_buy else f"zzz item{r}"
        db.conn.execute(
            "INSERT INTO google_trends_related_query VALUES "
            "(?, 'run', ?, 'TH', 'declared', 'top', ?, ?, '50', 50, false, now()::TIMESTAMP, NULL)",
            [raw, keyword, r, q],
        )


def _flag(db, sid, day):
    db.conn.execute(
        "INSERT INTO data_quality_result VALUES (?, 'run', 'google_trends_csv', "
        "'possibly_incomplete_period', 'warning', 'google_trends_observation', ?, 'm', now())",
        [f"q-{sid}-{day}", f"{sid}@{day.isoformat()}"],
    )


def _by_name(checks):
    return {c.name: c for c in checks}


def _run(db, rules, gold=None):
    return _by_name(validate_analytics(db, rules_path=rules, gold_path=gold))


EVAL = "intent evaluation target (product demand precision >= 0.90)"
STITCH = "historical stitching (overlap method)"


def test_all_checks_skipped_on_empty_db(db, rules):
    checks = _run(db, rules)
    assert len(checks) == 6
    assert all(c.status == "SKIPPED" for c in checks.values()), {
        n: c.status for n, c in checks.items()
    }
    assert all(c.area == "analytics" for c in checks.values())


def test_labelled_and_traceable_pass(db, rules):
    _series(db, "s1", list(range(10, 30)))
    _related(db)
    checks = _run(db, rules)
    assert checks["every related query labelled"].passed
    assert checks["signals trace to raw files"].passed


def test_traceability_fails_when_raw_file_missing(db, rules):
    _series(db, "s1", list(range(10, 30)))
    _run(db, rules)
    db.conn.execute("UPDATE trend_signal SET raw_file_ids = ['ghost']")
    from nextrend.analytics.intent import load_ruleset
    from nextrend.validation.live import _check_signal_traceability, _stored_signals

    sigs = _stored_signals(db, load_ruleset(rules))
    assert _check_signal_traceability(db, sigs).status == "FAIL"


def test_report_privacy_passes_and_counts_strings(db, rules):
    _series(db, "s1", list(range(10, 30)))
    _related(db)
    c = _run(db, rules)["no related-query text in signals report"]
    assert c.passed
    assert "5 distinct strings" in c.detail
    assert "item" not in c.detail


def test_report_privacy_fails_and_never_prints_query(db, rules, monkeypatch):
    _series(db, "s1", list(range(10, 30)))
    _related(db)
    monkeypatch.setattr(
        signals, "render_signals_report", lambda db_, rs: f"report leaks {SECRET} here"
    )
    c = _run(db, rules)["no related-query text in signals report"]
    assert c.status == "FAIL"
    assert SECRET not in c.detail and "item1" not in c.detail
    assert "1 found" in c.detail


def test_report_privacy_ignores_short_strings(db, rules, monkeypatch):
    _series(db, "s1", list(range(10, 30)))
    _raw(db, "rawA")
    db.conn.execute(
        "INSERT INTO google_trends_related_query VALUES "
        "('rawA', 'run', 'kw', 'TH', 'declared', 'top', 1, 'ab', '50', 50, false, now()::TIMESTAMP, NULL)"
    )
    monkeypatch.setattr(signals, "render_signals_report", lambda db_, rs: "ab ab ab")
    assert _run(db, rules)["no related-query text in signals report"].passed


def test_incomplete_points_excluded_pass_and_tamper_fails(db, rules):
    values = list(range(10, 24))  # 14 points
    _series(db, "s1", values)
    _flag(db, "s1", START + timedelta(weeks=13))
    c = _run(db, rules)["incomplete points excluded"]
    assert c.passed, c.detail
    db.conn.execute(
        "UPDATE trend_signal SET evidence_json = replace(evidence_json, 'n_points=13', 'n_points=14')"
    )
    from nextrend.analytics.intent import load_ruleset
    from nextrend.validation.live import _check_incomplete_excluded, _stored_signals

    sigs = _stored_signals(db, load_ruleset(rules))
    bad = _check_incomplete_excluded(db, sigs)
    assert bad.status == "FAIL" and "expected 13" in bad.detail


def test_incomplete_skipped_without_flags(db, rules):
    _series(db, "s1", list(range(10, 30)))
    assert _run(db, rules)["incomplete points excluded"].status == "SKIPPED"


# ------------------------------------------------------------------ intent evaluation
def _seed_eval(db, n_files=3, per_file=20):
    for f in range(n_files):
        _related(db, raw=f"file{f}", n=per_file, n_buy=per_file)


def _gold(tmp_path, n_files, per_file, n_wrong, annotator="ann1"):
    lines = ["raw_file_id,list_kind,rank,label,annotator"]
    wrong = 0
    for f in range(n_files):
        for r in range(1, per_file + 1):
            lab = "product_purchase"
            if wrong < n_wrong:
                lab, wrong = "information", wrong + 1
            lines.append(f"file{f},top,{r},{lab},{annotator}")
    p = tmp_path / "gold.csv"
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p


def test_eval_skipped_without_gold(db, rules):
    c = _run(db, rules)[EVAL]
    assert c.status == "SKIPPED" and "no manually labelled gold set supplied" in c.detail


def test_eval_met_is_pass_with_detail(db, rules, tmp_path):
    _seed_eval(db)
    c = _run(db, rules, _gold(tmp_path, 3, 20, 0))[EVAL]
    assert c.status == "PASS"
    for part in (
        "precision=1.000",
        "recall=1.000",
        "n_gold_positive=60",
        "n_predicted_positive=60",
        "n_evaluated=60",
        "source_exports=3",
        "ann1",
    ):
        assert part in c.detail
    assert "item" not in c.detail


def test_eval_not_met_is_fail(db, rules, tmp_path):
    _seed_eval(db)
    c = _run(db, rules, _gold(tmp_path, 3, 20, 10))[EVAL]
    assert c.status == "FAIL" and "precision=0.833" in c.detail


def test_eval_insufficient_sample_is_skipped(db, rules, tmp_path):
    _seed_eval(db, n_files=2, per_file=30)
    c = _run(db, rules, _gold(tmp_path, 2, 30, 0))[EVAL]
    assert c.status == "SKIPPED" and "INSUFFICIENT SAMPLE" in c.detail


def test_eval_bad_gold_file_fails_without_crashing(db, rules, tmp_path):
    p = tmp_path / "bad.csv"
    p.write_text("raw_file_id,list_kind,rank,label\nf,top,1,bogus\n", encoding="utf-8")
    assert _run(db, rules, p)[EVAL].status == "FAIL"


# ------------------------------------------------------------------ stitching
def test_stitch_skipped_with_single_export(db, rules):
    _series(db, "s1", list(range(10, 30)))
    c = _run(db, rules)[STITCH]
    assert c.status == "SKIPPED" and "fewer than 2 exports" in c.detail


def test_stitch_pass_when_stitched(db, rules):
    _series(db, "aaaaaaaa1", [20 + (i % 4) for i in range(20)], raw="rawA")
    _series(
        db,
        "bbbbbbbb1",
        [20 + ((i + 10) % 4) for i in range(20)],
        raw="rawB",
        start=START + timedelta(weeks=10),
    )
    c = _run(db, rules)[STITCH]
    assert c.status == "PASS" and "aaaaaaaa+bbbbbbbb: stitched (30 points; overlap " in c.detail
    assert "ratio=" in c.detail and "cv=" in c.detail and "<= 0.25" in c.detail


def test_stitch_pass_when_refused_with_documented_reason(db, rules):
    _series(db, "aaaaaaaa1", [20 + (i % 4) for i in range(20)], raw="rawA")
    _series(
        db,
        "bbbbbbbb1",
        [20 + (i % 4) for i in range(20)],
        raw="rawB",
        start=START + timedelta(weeks=19),
    )
    c = _run(db, rules)[STITCH]
    assert c.status == "PASS" and "refused (insufficient_overlap)" in c.detail


def test_stitch_with_two_synthetic_exports_of_same_keyword(db, settings, rules, tmp_path):
    a = _neutral_copy(tmp_path, "synthetic_multiTimeline_weekly_th.csv", "a.csv")
    b = _neutral_copy(tmp_path, "synthetic_multiTimeline_weekly_th_overlap.csv", "b.csv")
    for f in (a, b):
        assert import_timeseries(db, settings, f).inserted > 0
    c = _run(db, rules)[STITCH]
    assert c.status == "PASS" and "1 pairs" in c.detail


# ------------------------------------------------------------------ CLI
@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("NEXTREND_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_cli_analytics_on_empty_validation_db_is_exit_2(env, capsys):
    assert main(["validate-live", "--analytics"]) == 2
    assert "Trends data" in capsys.readouterr().err


def test_cli_nothing_to_validate_mentions_analytics(env, capsys):
    assert main(["validate-live"]) == 2
    assert "--analytics" in capsys.readouterr().err


def test_cli_analytics_with_imports_writes_report_without_query_text(env, capsys, rules):
    t = _real_looking_copy(env, "synthetic_multiTimeline_weekly_th.csv", "multiTimeline.csv")
    r = _real_looking_copy(env, "synthetic_relatedQueries_th.csv", "relatedQueries.csv")
    gold = env / "gold.csv"
    gold.write_text("raw_file_id,list_kind,rank,label,annotator\nx,top,1,information,zed\n")
    code = main(
        [
            "validate-live",
            "--analytics",
            "--trends-csv",
            str(t),
            "--related-csv",
            str(r),
            "--keyword",
            "ครีมกันแดด",
            "--geo",
            "TH",
            "--rules",
            str(rules),
            "--gold",
            str(gold),
        ]
    )
    out = capsys.readouterr().out
    report = (env / "data" / "validation" / "live-validation-report.md").read_text("utf-8")
    assert code == 1  # skipped checks are not a pass
    assert "analytics" in report and "genuine only if it came from genuine exports" in report
    assert "ruleset version" in report and "gold.csv" in report and "zed" in report
    for text in (report, out):
        for q in ("ยี่ห้อไหนดี", "กันแดดทาตัว", "กันแดดเด็ก", "ครีมกันแดดหน้า"):
            assert q not in text


# ------------------------------------------------------------------ failure paths and edge cases
def test_labelled_check_fails_when_labels_deleted(db, rules):
    from nextrend.analytics.intent import load_ruleset
    from nextrend.validation.live import _check_all_labelled

    _series(db, "s1", list(range(10, 30)))
    _related(db)
    _run(db, rules)
    db.conn.execute("DELETE FROM search_intent_label")
    c = _check_all_labelled(db, load_ruleset(rules))
    assert c.status == "FAIL" and "5 of 5 related rows lack a label" in c.detail
    assert "not an independent audit" in c.detail


def test_traceability_fails_when_series_missing(db, rules):
    from nextrend.analytics.intent import load_ruleset
    from nextrend.validation.live import _check_signal_traceability, _stored_signals

    _series(db, "s1", list(range(10, 30)))
    _run(db, rules)
    db.conn.execute("UPDATE trend_signal SET series_id = 'ghost'")
    c = _check_signal_traceability(db, _stored_signals(db, load_ruleset(rules)))
    assert c.status == "FAIL" and "1 reference a missing series" in c.detail


def test_report_privacy_skipped_without_related_rows_or_signals(db, rules):
    _series(db, "s1", list(range(10, 30)))
    assert _run(db, rules)["no related-query text in signals report"].status == "SKIPPED"


def test_report_privacy_exempts_query_equal_to_keyword(db, rules):
    _series(db, "s1", list(range(10, 30)), keyword="widgetx")
    _related(db, keyword="widgetx", n=2, n_buy=2)
    _raw(db, "rawA")
    db.conn.execute(
        "INSERT INTO google_trends_related_query VALUES "
        "('rawA', 'run', 'widgetx', 'TH', 'declared', 'rising', 1, 'widgetx', '50', 50, false, "
        "now()::TIMESTAMP, NULL)"
    )
    c = _run(db, rules)["no related-query text in signals report"]
    assert c.passed and "1 skipped as part of a series keyword" in c.detail


def test_stitch_fails_on_undocumented_reason_and_on_exception(db, rules, monkeypatch):
    from nextrend.analytics import store as astore
    from nextrend.analytics.stitch import StitchRefused

    _series(db, "aaaaaaaa1", list(range(10, 30)), raw="rawA")
    _series(db, "bbbbbbbb1", list(range(10, 30)), raw="rawB")

    def refuse(*_a):
        raise StitchRefused("mystery")

    monkeypatch.setattr(astore, "stitch_series", refuse)
    c = _run(db, rules)[STITCH]
    assert c.status == "FAIL" and "UNDOCUMENTED REASON" in c.detail

    def boom(*_a):
        raise RuntimeError("secret detail")

    monkeypatch.setattr(astore, "stitch_series", boom)
    c = _run(db, rules)[STITCH]
    assert c.status == "FAIL" and "RuntimeError" in c.detail and "secret" not in c.detail


def test_stale_series_method_signals_are_ignored(db, rules):
    from nextrend.analytics.intent import load_ruleset
    from nextrend.validation.live import _stored_signals

    _series(db, "s1", list(range(10, 30)))
    _run(db, rules)
    db.conn.execute(
        "INSERT INTO trend_signal SELECT 'stale', keyword, geo_code, series_id, raw_file_ids, kind, "
        "evidence_json, caveats_json, 'old method', ruleset_version, created_at FROM trend_signal"
    )
    assert len(_stored_signals(db, load_ruleset(rules))) == 1


def test_cli_all_checks_pass_exits_zero(env, capsys, rules):
    from nextrend.config.settings import Settings

    vdb = Settings.from_env().data_dir / "validation" / "database" / "nextrend.duckdb"
    vdb.parent.mkdir(parents=True)
    with Database(vdb) as d:
        d.init_schema()
        for f in range(3):
            _related(d, raw=f"file{f}", n=20, n_buy=20)
        _series(d, "aaaaaaaa1", [20 + (i % 4) for i in range(20)], raw="file0")
        _series(
            d,
            "bbbbbbbb1",
            [20 + ((i + 10) % 4) for i in range(20)],
            raw="file1",
            start=START + timedelta(weeks=10),
        )
        _flag(d, "aaaaaaaa1", START + timedelta(weeks=19))
    gold = _gold(env, 3, 20, 0, annotator="ann1")
    code = main(["validate-live", "--analytics", "--rules", str(rules), "--gold", str(gold)])
    out = capsys.readouterr().out
    assert code == 0, out
    assert "COMPLETE" in out and "**FAIL**" not in out and "SKIPPED" not in out.split("|---")[1]
    assert "ann1" in out


@pytest.mark.parametrize("annotator", ["ai:model-x", "AI:Model-X", "claude-ai-provisional", ""])
def test_eval_skipped_when_labels_not_human_verified(db, rules, tmp_path, annotator):
    _seed_eval(db)
    c = _run(db, rules, _gold(tmp_path, 3, 20, 0, annotator=annotator))[EVAL]
    assert c.status == "SKIPPED"
    assert "gold labels not fully human-verified (60 AI/unattributed rows)" in c.detail
    assert "precision=1.000" in c.detail  # numbers still reported


def test_eval_one_ai_row_among_human_rows_skips(db, rules, tmp_path):
    _seed_eval(db)
    p = _gold(tmp_path, 3, 20, 0)
    p.write_text(p.read_text().replace("ann1", "ai:x", 1), encoding="utf-8")
    c = _run(db, rules, p)[EVAL]
    assert c.status == "SKIPPED" and "(1 AI/unattributed rows)" in c.detail
