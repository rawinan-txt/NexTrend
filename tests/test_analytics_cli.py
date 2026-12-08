import os

import pytest

from nextrend.analytics.intent import load_ruleset
from nextrend.analytics.store import classify_related, intent_mix
from nextrend.cli.main import DEFAULT_INTENT_RULES, _resolve_rules_file, main
from nextrend.config.settings import Settings
from nextrend.storage.db import Database
from tests.test_cli import _real_looking_copy

KW = "ครีมกันแดด"
# Fixture queries (normalised): ครีมกันแดดหน้า, ครีมกันแดดยี่ห้อไหนดี (top);
# ครีมกันแดดสูตรใหม่, กันแดดทาตัว, กันแดดเด็ก (rising)
RULES = """
version = "{version}"

[[rules]]
rule_id = "t_person"
label = "named_entity_news"
priority = 10
pattern = 'ยี่ห้อไหนดี'

[[rules]]
rule_id = "t_media"
label = "media_entertainment"
priority = 20
pattern = 'สูตรใหม่'

[[rules]]
rule_id = "t_usage"
label = "product_usage"
priority = 50
pattern = 'ทาตัว'

[[rules]]
rule_id = "t_buy"
label = "product_purchase"
priority = 40
pattern = 'เด็ก'
"""


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("NEXTREND_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.fixture
def imported(env, capsys):
    main(["init-db"])
    f = _real_looking_copy(env, "synthetic_relatedQueries_th.csv", "relatedQueries.csv")
    assert main(["trends", "import-related", str(f), "--keyword", KW, "--geo", "TH"]) == 0
    capsys.readouterr()
    return env


def _rules(env, version="test-r1"):
    p = env / f"rules-{version}.toml"
    p.write_text(RULES.format(version=version), encoding="utf-8")
    return p


def _db(env):
    return Database(Settings.from_env().database_path)


def test_classify_is_idempotent(imported, capsys):
    rules = _rules(imported)
    assert main(["intent", "classify", "--rules", str(rules)]) == 0
    out = capsys.readouterr().out
    assert "test-r1" in out and "inserted 5" in out
    assert main(["intent", "classify", "--rules", str(rules)]) == 0
    assert "inserted 0" in capsys.readouterr().out


def test_rules_resolution_prefers_cwd_config_then_default(env):
    explicit = env / "explicit.toml"
    assert _resolve_rules_file(explicit) == explicit
    assert _resolve_rules_file(None) == DEFAULT_INTENT_RULES  # no config/ in cwd
    (env / "config").mkdir()
    local = env / "config" / "intent_rules.toml"
    local.write_text('version = "local"\n', encoding="utf-8")
    assert _resolve_rules_file(None) == local
    assert _resolve_rules_file(explicit) == explicit


def test_default_rules_file_exists():
    assert DEFAULT_INTENT_RULES.is_file()


def test_new_ruleset_version_adds_rows_and_keeps_old(imported):
    with _db(imported) as db:
        r1, r2 = (
            load_ruleset(_rules(imported, "test-r1")),
            load_ruleset(_rules(imported, "test-r2")),
        )
        assert classify_related(db, r1) == 5
        assert classify_related(db, r2) == 5
        n = dict(
            db.conn.execute(
                "SELECT ruleset_version, count(*) FROM search_intent_label GROUP BY 1"
            ).fetchall()
        )
        assert n == {r1.effective_version: 5, r2.effective_version: 5}
        mix = intent_mix(
            db, keyword=KW, geo_code="TH", list_kind="rising", ruleset_version=r1.effective_version
        )
        assert mix == {"media_entertainment": 1, "product_purchase": 1, "product_usage": 1}


def test_named_entity_rows_store_no_query_text(imported):
    with _db(imported) as db:
        classify_related(db, load_ruleset(_rules(imported)))
        rows = db.conn.execute(
            "SELECT query_raw, query_norm FROM search_intent_label WHERE label = 'named_entity_news'"
        ).fetchall()
        assert rows == [(None, None)]
        other = db.conn.execute(
            "SELECT count(*) FROM search_intent_label "
            "WHERE label <> 'named_entity_news' AND query_norm IS NULL"
        ).fetchone()[0]
        assert other == 0


def test_report_never_shows_query_text_but_counts(imported, capsys):
    rules = _rules(imported)
    main(["intent", "classify", "--rules", str(rules)])
    capsys.readouterr()
    out_file = imported / "r.md"
    assert main(["intent", "report", "--rules", str(rules), "--output", str(out_file)]) == 0
    out = capsys.readouterr().out
    assert "test-r1" in out and "provisional" in out and "not search volume" in out
    assert "query text is never displayed in reports (privacy, D29)" in out
    assert "named_entity_news: 1" in out and "media_entertainment: 1" in out
    assert "demand share (excl. unknown): 66.7% (2/3)" in out
    assert "Examples" not in out
    written = out_file.read_text(encoding="utf-8")
    assert written.startswith("# Search-intent report")
    # Demand-labelled rows carry ordinary text, yet no row text shows (the keyword heading is not a query).
    for text in ("ทาตัว", "เด็ก", "ยี่ห้อไหนดี", "สูตรใหม่", "หน้า"):
        assert text not in out and text not in written


def test_report_demand_share_na_when_nothing_labelled(imported, capsys):
    p = imported / "none.toml"
    p.write_text('version = "empty"\n', encoding="utf-8")
    main(["intent", "classify", "--rules", str(p)])
    capsys.readouterr()
    assert main(["intent", "report", "--rules", str(p)]) == 0
    assert "n/a" in capsys.readouterr().out


def test_commands_require_initialised_db(env, capsys):
    assert main(["intent", "classify"]) == 2
    assert "init-db" in capsys.readouterr().err


# ------------------------------------------------------------------ evaluate
def _gold(env, imported_labels, annotator="a1", name="gold.csv"):
    """imported_labels: {(list_kind, rank): label} for the single imported export."""
    with _db(env) as db:
        rid = db.conn.execute(
            "SELECT DISTINCT raw_file_id FROM google_trends_related_query"
        ).fetchone()[0]
    lines = ["raw_file_id,list_kind,rank,label,annotator"]
    lines += [f"{rid},{k},{r},{lab},{annotator}" for (k, r), lab in imported_labels.items()]
    p = env / name
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p, rid


def test_evaluate_precision_and_no_query_text(imported, capsys):
    rules = _rules(imported)
    # predictions: rising rank1 media, rank2 usage, rank3 purchase; top rank2 named
    gold, rid = _gold(
        imported,
        {
            ("rising", 1): "media_entertainment",
            ("rising", 2): "product_usage",  # TP
            ("rising", 3): "information",  # predicted purchase, gold not demand -> FP
            ("top", 1): "product_purchase",  # predicted unknown -> FN
        },
    )
    code = main(["intent", "evaluate", "--gold", str(gold), "--rules", str(rules)])
    out = capsys.readouterr().out
    assert code == 0
    assert "precision=0.500 recall=0.500" in out
    assert "n_gold_positive=2 n_predicted_positive=2 n_evaluated=4" in out
    assert "Coverage: 4/4" in out and "a1" in out and rid in out
    assert "INSUFFICIENT SAMPLE" in out
    for text in ("กันแดด", "ครีม"):
        assert text not in out


def test_evaluate_undefined_precision_without_predicted_positives(imported, capsys):
    p = imported / "none.toml"
    p.write_text('version = "empty"\n', encoding="utf-8")
    gold, _ = _gold(imported, {("top", 1): "product_purchase", ("top", 2): "information"})
    assert main(["intent", "evaluate", "--gold", str(gold), "--rules", str(p)]) == 0
    out = capsys.readouterr().out
    assert "precision=undefined" in out
    assert "n_predicted_positive=0" in out
    assert "INSUFFICIENT SAMPLE" in out


def test_evaluate_rejects_unknown_label(imported, capsys):
    gold, _ = _gold(imported, {("top", 1): "bogus"})
    assert main(["intent", "evaluate", "--gold", str(gold), "--rules", str(_rules(imported))]) == 2
    err = capsys.readouterr().err
    assert "gold line 2" in err and "label" in err and "bogus" not in err  # never echo cells


def _seed_demand_rows(
    env, n_files=3, per_file=20, n_buy=None, keyword="kw", geo="TH", prefix="file", init=True
):
    if init:
        main(["init-db"])
    n_buy = per_file if n_buy is None else n_buy
    with _db(env) as db:
        for f in range(n_files):
            rid = f"{prefix}{f}"
            db.conn.execute(
                "INSERT INTO raw_file VALUES (?, 'google_trends_csv', 'x.csv', 'x', 1, 'run', now()::TIMESTAMP)",
                [rid],
            )
            for r in range(1, per_file + 1):
                db.conn.execute(
                    "INSERT INTO google_trends_related_query VALUES "
                    "(?, 'run', ?, ?, 'declared', 'top', ?, ?, '50', 50, false, now()::TIMESTAMP, NULL)",
                    [rid, keyword, geo, r, f"buy item{r}" if r <= n_buy else f"zzz item{r}"],
                )
    rules = env / "buy.toml"
    rules.write_text(
        "\n".join(
            [
                'version = "v"',
                "[[rules]]",
                'rule_id = "b"',
                'label = "product_purchase"',
                "priority = 1",
                'pattern = "buy"',
            ]
        ),
        encoding="utf-8",
    )
    return rules


def _write_gold(env, n_files, per_file, n_wrong):
    lines = ["raw_file_id,list_kind,rank,label"]
    wrong = 0
    for f in range(n_files):
        for r in range(1, per_file + 1):
            lab = "product_purchase"
            if wrong < n_wrong:
                lab, wrong = "information", wrong + 1
            lines.append(f"file{f},top,{r},{lab}")
    p = env / "g.csv"
    p.write_text(os.linesep.join(lines) + os.linesep, encoding="utf-8")
    return p


def test_evaluate_verdict_met(env, capsys):
    rules = _seed_demand_rows(env)
    gold = _write_gold(env, 3, 20, 0)
    assert main(["intent", "evaluate", "--gold", str(gold), "--rules", str(rules)]) == 0
    out = capsys.readouterr().out
    assert "precision=1.000" in out and "n_predicted_positive=60" in out
    assert "Verdict vs D27 target (product demand precision >= 0.90): MET" in out


def test_evaluate_verdict_not_met_exits_zero(env, capsys):
    rules = _seed_demand_rows(env)
    gold = _write_gold(env, 3, 20, 10)
    assert main(["intent", "evaluate", "--gold", str(gold), "--rules", str(rules)]) == 0
    out = capsys.readouterr().out
    assert "precision=0.833" in out
    assert "): NOT MET" in out


def test_evaluate_insufficient_with_fewer_than_three_exports(env, capsys):
    rules = _seed_demand_rows(env, n_files=2, per_file=30)
    gold = _write_gold(env, 2, 30, 0)
    assert main(["intent", "evaluate", "--gold", str(gold), "--rules", str(rules)]) == 0
    assert "INSUFFICIENT SAMPLE" in capsys.readouterr().out


def _gold_rows(env, rows, name="g2.csv", header="raw_file_id,list_kind,rank,label"):
    p = env / name
    p.write_text("\n".join([header, *rows]) + "\n", encoding="utf-8")
    return p


def _evaluate(env, rules, gold):
    return main(["intent", "evaluate", "--gold", str(gold), "--rules", str(rules)])


def test_verdict_insufficient_when_only_gold_positives_are_few(env, capsys):
    rules = _seed_demand_rows(env)  # 3 exports, 60 predicted positives
    rows = [
        f"file{f},top,{r},{'product_purchase' if f == 0 and r <= 15 else 'information'}"
        for f in range(3)
        for r in range(1, 21)
    ]
    assert _evaluate(env, rules, _gold_rows(env, rows)) == 0
    out = capsys.readouterr().out
    assert "n_gold_positive=15 n_predicted_positive=60" in out
    assert "INSUFFICIENT SAMPLE" in out


def test_verdict_insufficient_when_only_predicted_positives_are_few(env, capsys):
    rules = _seed_demand_rows(env, n_buy=6)  # 3 x 6 = 18 predicted positives
    rows = [f"file{f},top,{r},product_purchase" for f in range(3) for r in range(1, 21)]
    assert _evaluate(env, rules, _gold_rows(env, rows)) == 0
    out = capsys.readouterr().out
    assert "n_gold_positive=60 n_predicted_positive=18" in out
    assert "precision=1.000" in out
    assert "INSUFFICIENT SAMPLE" in out


def test_join_key_includes_raw_file_id(env, capsys):
    rules = _seed_demand_rows(env, n_files=2, per_file=1)
    # same list_kind and rank in both files; both predicted purchase, gold differs per file
    rows = ["file0,top,1,information", "file1,top,1,product_purchase"]
    assert _evaluate(env, rules, _gold_rows(env, rows, name="g3.csv")) == 0
    out = capsys.readouterr().out
    assert "precision=0.500 recall=1.000" in out
    assert "n_gold_positive=1 n_predicted_positive=2 n_evaluated=2" in out


def test_evaluate_reports_unmatched_gold_rows_and_warns(env, capsys):
    rules = _seed_demand_rows(env, n_files=1, per_file=2)
    rows = [
        "file0,top,1,product_purchase",
        "file0,top,99,product_purchase",
        "nofile,top,1,information",
    ]
    assert _evaluate(env, rules, _gold_rows(env, rows)) == 0
    out = capsys.readouterr().out
    assert "Coverage: 1/3" in out
    assert "unmatched gold rows: 2" in out
    assert "WARNING" in out


def test_evaluate_no_warning_when_fully_covered(env, capsys):
    rules = _seed_demand_rows(env, n_files=1, per_file=2)
    assert _evaluate(env, rules, _gold_rows(env, ["file0,top,1,information"])) == 0
    out = capsys.readouterr().out
    assert "unmatched gold rows: 0" in out and "WARNING" not in out


def test_evaluate_states_predictions_are_recomputed_in_memory(env, capsys):
    rules = _seed_demand_rows(env, n_files=1, per_file=1)
    assert _evaluate(env, rules, _gold_rows(env, ["file0,top,1,information"])) == 0
    out = capsys.readouterr().out
    assert "recomputed in memory" in out and "independent of stored labels" in out
    assert (
        "ruleset v" in out.replace("Ruleset version: v", "ruleset v") or "Ruleset version: v" in out
    )


@pytest.mark.parametrize(
    "row, header",
    [
        (",top,1,product_purchase", "raw_file_id,list_kind,rank,label"),
        ("file0,,1,product_purchase", "raw_file_id,list_kind,rank,label"),
        ("file0,top,,product_purchase", "raw_file_id,list_kind,rank,label"),
        ("file0,top,1", "raw_file_id,list_kind,rank,label"),
        ("file0,top,1,product_purchase,x,y", "raw_file_id,list_kind,rank,label"),
        ("file0,sideways,1,product_purchase", "raw_file_id,list_kind,rank,label"),
    ],
)
def test_malformed_gold_row_exits_2_with_message(env, capsys, row, header):
    rules = _seed_demand_rows(env, n_files=1, per_file=1)
    assert _evaluate(env, rules, _gold_rows(env, [row], header=header)) == 2
    err = capsys.readouterr().err
    assert err.startswith("error: gold line 2")


def test_intent_mix_separates_keywords_and_geos(env):
    _seed_demand_rows(env, n_files=1, per_file=3, n_buy=2, keyword="kwA", geo="TH", prefix="a")
    _seed_demand_rows(
        env, n_files=1, per_file=5, n_buy=5, keyword="kwB", geo="TH-10", prefix="b", init=False
    )
    rules = load_ruleset(env / "buy.toml")
    with _db(env) as db:
        classify_related(db, rules)

        def mix(kw, geo):
            return intent_mix(
                db,
                keyword=kw,
                geo_code=geo,
                list_kind="top",
                ruleset_version=rules.effective_version,
            )

        assert mix("kwA", "TH") == {"product_purchase": 2, "unknown": 1}
        assert mix("kwB", "TH-10") == {"product_purchase": 5}
        assert mix("kwA", "TH-10") == {}


# ------------------------------------------------------------------ analyze / signals / history
def _add_series(env, series_id, values, *, keyword=KW, resolution="weekly", start=None):
    """Insert a synthetic series (test-only) under the first imported raw file."""
    from datetime import date, timedelta

    start = start or date(2025, 1, 5)
    with _db(env) as db:
        rid = db.conn.execute(
            "SELECT DISTINCT raw_file_id FROM google_trends_related_query"
        ).fetchone()[0]
        db.conn.execute(
            "INSERT INTO google_trends_series VALUES (?, ?, (SELECT first_run_id FROM raw_file WHERE raw_file_id = ?), "
            "?, 'TH', NULL, 'file_header', ?, 'web', NULL, ?, ?, now())",
            [
                series_id,
                rid,
                rid,
                keyword,
                resolution,
                start,
                start + timedelta(weeks=len(values) - 1),
            ],
        )
        for i, v in enumerate(values):
            db.conn.execute(
                "INSERT INTO google_trends_observation VALUES (?, ?, ?, ?, false)",
                [series_id, start + timedelta(weeks=i), v, str(v)],
            )


def _rising_series():
    return [10 + i + (i % 3) for i in range(40)]


def test_analyze_is_idempotent_and_signals_report_is_private(imported, capsys):
    rules = _rules(imported)
    _add_series(imported, "ser-up", _rising_series())
    assert main(["analyze", "--rules", str(rules)]) == 0
    assert "stored 1 signals" in capsys.readouterr().out

    def count():
        with _db(imported) as db:
            return db.conn.execute("SELECT count(*) FROM trend_signal").fetchone()[0]

    first = count()
    assert first == 1
    assert main(["analyze", "--rules", str(rules)]) == 0
    capsys.readouterr()
    assert count() == first

    out_file = imported / "signals.md"
    assert main(["signals", "--rules", str(rules), "--output", str(out_file)]) == 0
    out = capsys.readouterr().out
    written = out_file.read_text(encoding="utf-8")
    for text in (out, written):
        assert "not search volume" in text and "not evidence of sales" in text
        assert "query text is never displayed (D29)" in text
        assert "ser-up" in text and "demand_share=" in text
        for q in ("ทาตัว", "เด็ก", "ยี่ห้อไหนดี", "สูตรใหม่", "หน้า", "กันแดดทา"):
            assert q not in text
    # rising series + rising mix (usage, purchase demand 2 of 3) -> demand_rising
    assert "demand_rising" in out
    assert "series_id=ser-up" in out


def test_signals_without_analyze_says_so(imported, capsys):
    assert main(["signals", "--rules", str(_rules(imported))]) == 0
    assert "Run `nextrend analyze` first" in capsys.readouterr().out


def test_history_metadata_mismatch_exits_1(imported, capsys):
    _add_series(imported, "a", list(range(1, 21)))
    _add_series(imported, "b", list(range(1, 21)), keyword="other")
    assert main(["history", "a", "b"]) == 1
    assert "metadata_mismatch" in capsys.readouterr().out


def test_history_stitches_overlapping_series(imported, capsys):
    from datetime import date, timedelta

    _add_series(imported, "a", [20 + (i % 4) for i in range(20)])
    # b starts 10 weeks later, same scale, overlapping 10 weeks
    _add_series(
        imported,
        "b",
        [20 + ((i + 10) % 4) for i in range(20)],
        start=date(2025, 1, 5) + timedelta(weeks=10),
    )
    assert main(["history", "a", "b"]) == 0
    out = capsys.readouterr().out
    assert "relative to series A's scale" in out and "overlap-median-ratio v1" in out
    assert "Points: 30" in out and "2025-01-05 to" in out
    # the evidence behind the scaling is shown
    assert "Overlap: 10 shared periods" in out and "10 used for the ratio" in out
    assert "ratio=1.0000" in out and "cv=0.0000 (refusal above 0.25)" in out


def _signal_caveats(env):
    import json

    with _db(env) as db:
        raw = db.conn.execute("SELECT caveats_json FROM trend_signal").fetchone()[0]
    return json.loads(raw)


@pytest.mark.parametrize(
    ("label", "expect"),
    [("2025-01-05 - 2025-10-05", False), ("2020-01-01 - 2020-06-01", True)],
)
def test_analyze_timeframe_caveat(imported, label, expect):
    from nextrend.analytics.signals import CAVEAT_TIMEFRAME

    rules = _rules(imported)
    _add_series(imported, "ser-up", _rising_series())  # 2025-01-05 .. 2025-10-05
    with _db(imported) as db:
        db.conn.execute("UPDATE google_trends_related_query SET timeframe_label = ?", [label])
    assert main(["analyze", "--rules", str(rules)]) == 0
    assert (CAVEAT_TIMEFRAME in _signal_caveats(imported)) is expect


# ------------------------------------------------------------------ final-review fixes (F2-F5)
def test_content_edit_without_version_bump_relabels(imported):
    p = _rules(imported, "same-version")
    with _db(imported) as db:
        first = load_ruleset(p)
        assert classify_related(db, first) == 5
        p.write_text(p.read_text("utf-8").replace("'เด็ก'", "'ทาตัว'"), encoding="utf-8")
        second = load_ruleset(p)
        assert second.version == first.version
        assert second.effective_version != first.effective_version
        assert classify_related(db, second) == 5  # relabelled under the new key
        assert classify_related(db, second) == 0


def test_signals_keyed_on_effective_version(imported):
    _add_series(imported, "ser-k", _rising_series())
    rules = _rules(imported)
    assert main(["analyze", "--rules", str(rules)]) == 0
    with _db(imported) as db:
        (v,) = db.conn.execute("SELECT DISTINCT ruleset_version FROM trend_signal").fetchone()
    assert v == load_ruleset(rules).effective_version and "+" in v


def test_signals_output_creates_parent_dirs(imported, capsys):
    out = imported / "deep" / "er" / "signals.md"
    assert main(["signals", "--rules", str(_rules(imported)), "--output", str(out)]) == 0
    assert out.is_file()


def test_evaluate_labels_line_human_vs_not(env, capsys):
    rules = _seed_demand_rows(env)
    rows = [f"file0,top,{r},product_purchase,{who}" for r, who in ((1, "ann"), (2, "ai:model"))]
    hdr = "raw_file_id,list_kind,rank,label,annotator"
    assert _evaluate(env, rules, _gold_rows(env, rows[:1], header=hdr)) == 0
    assert "labels: human-verified" in capsys.readouterr().out
    assert _evaluate(env, rules, _gold_rows(env, rows, header=hdr, name="g3.csv")) == 0
    out = capsys.readouterr().out
    assert "labels: NOT human-verified (1 AI/unattributed rows" in out
    assert "precision=" in out  # numbers still printed


def test_gold_error_never_echoes_cell_values(env, capsys):
    rules = _seed_demand_rows(env, n_files=1, per_file=1)
    # columns shifted: the label cell holds query-like text
    gold = _gold_rows(env, ["file0,top,1,ลับมาก-ข้อความค้นหา"], name="shift.csv")
    assert _evaluate(env, rules, gold) == 2
    err = capsys.readouterr().err
    assert "gold line 2" in err and "ลับมาก" not in err


def _template_args(env, name="t.csv", *extra):
    return ["intent", "gold-template", "--output", str(env / "data" / name), *extra]


def test_gold_template_writes_blank_labels_and_prints_no_query_text(imported, capsys):
    assert main(_template_args(imported)) == 0
    out = capsys.readouterr().out
    assert "5 rows written" in out and "t.csv" in out
    for q in ("กันแดด", "ครีม"):
        assert q not in out
    import csv

    with (imported / "data" / "t.csv").open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert list(rows[0]) == ["raw_file_id", "list_kind", "rank", "query", "label", "annotator"]
    assert len(rows) == 5 and all(r["label"] == "" and r["annotator"] == "" for r in rows)
    assert any("กันแดด" in r["query"] for r in rows)


def test_gold_template_refuses_path_outside_data_dir(imported, capsys):
    bad = imported / "elsewhere.csv"
    assert main(["intent", "gold-template", "--output", str(bad)]) == 2
    assert "must be written under the data directory" in capsys.readouterr().err
    assert not bad.exists()


def test_gold_template_excludes_existing_unless_all(imported, capsys):
    gold, _ = _gold(imported, {("top", 1): "product_purchase", ("rising", 1): "product_usage"})
    assert main(_template_args(imported, "t2.csv", "--existing", str(gold))) == 0
    assert "3 rows written" in capsys.readouterr().out
    assert main(_template_args(imported, "t3.csv", "--existing", str(gold), "--all")) == 0
    assert "5 rows written" in capsys.readouterr().out


def test_load_gold_ignores_query_column(env):
    from nextrend.analytics.store import load_gold

    p = env / "q.csv"
    p.write_text(
        "raw_file_id,list_kind,rank,query,label,annotator\nf,top,1,ข้อความ,information,ann\n",
        encoding="utf-8",
    )
    gold, annotators = load_gold(p)
    assert gold == {("f", "top", 1): "information"} and annotators == {"ann"}
