from datetime import datetime
from pathlib import Path

import pytest

from nextrend.config.taxonomy import TaxonomyError, load_seeds, sync_seeds
from nextrend.ingestion.google_trends import import_timeseries
from nextrend.validation.quality import build_report, run_checks
from tests.conftest import FIXTURES

REPO_SEEDS = Path(__file__).parents[1] / "config" / "seed_topics.toml"


def test_repo_seed_file_is_valid_and_covers_four_categories():
    seeds = load_seeds(REPO_SEEDS)
    assert {s.category for s in seeds} == {"products", "services", "trends", "travel"}
    assert all(s.aliases_th or s.aliases_en for s in seeds)


def test_invalid_category_is_rejected(tmp_path):
    p = tmp_path / "s.toml"
    p.write_text('[[topic]]\nid="x"\ncategory="food"\nname="X"\naliases_en=["x"]\n', "utf-8")
    with pytest.raises(TaxonomyError, match="category"):
        load_seeds(p)


def test_duplicate_ids_are_rejected(tmp_path):
    p = tmp_path / "s.toml"
    block = '[[topic]]\nid="x"\ncategory="products"\nname="X"\naliases_en=["x"]\n'
    p.write_text(block + block, "utf-8")
    with pytest.raises(TaxonomyError, match="duplicate"):
        load_seeds(p)


def test_sync_marks_topics_as_seed_and_preserves_thai_text(db):
    sync_seeds(db, load_seeds(REPO_SEEDS))
    sync_seeds(db, load_seeds(REPO_SEEDS))  # idempotent
    origin = {r[0] for r in db.conn.execute("SELECT DISTINCT origin FROM dim_topic").fetchall()}
    assert origin == {"seed"}
    aliases = db.conn.execute(
        "SELECT alias, language FROM topic_alias WHERE topic_id = 'sunscreen' ORDER BY alias"
    ).fetchall()
    assert ("ครีมกันแดด", "th") in aliases and ("sunscreen", "en") in aliases
    n = db.conn.execute("SELECT count(*) FROM dim_topic").fetchone()[0]
    assert n == len(load_seeds(REPO_SEEDS))


def _insert_video(db, vid, published, first_seen):
    db.conn.execute(
        "INSERT INTO youtube_video (video_id, channel_id, published_at, first_seen_at, last_seen_at)"
        " VALUES (?, 'UCx', ?, ?, ?)",
        [vid, published, first_seen, first_seen],
    )


def test_checks_flag_decreasing_and_negative_and_orphan_snapshots(db):
    t1, t2 = datetime(2026, 12, 1), datetime(2026, 12, 2)
    _insert_video(db, "v1", datetime(2026, 11, 1), t1)
    _insert_video(db, "v2", datetime(2026, 12, 3), t1)  # published after collected
    db.conn.executemany(
        "INSERT INTO youtube_video_snapshot VALUES (?, ?, 'r', ?, NULL, NULL)",
        [("v1", t1, 500), ("v1", t2, 400), ("ghost", t1, -1)],
    )
    summary = run_checks(db, run_id="qc1")
    assert summary["snapshot_counter_decreased"] == 1
    assert summary["negative_engagement"] == 1
    assert summary["snapshot_without_video"] == 1
    assert summary["published_after_collected"] == 1
    assert summary["trends_index_out_of_range"] == 0


def test_report_is_reproducible_and_lists_issues(db, settings):
    import_timeseries(
        db, settings, FIXTURES / "synthetic_multiTimeline_bad_values.csv", allow_synthetic=True
    )
    r1 = build_report(db)
    r2 = build_report(db)
    assert r1 == r2
    assert "invalid_numeric" in r1
    assert "google_trends_csv" in r1


def test_report_on_empty_database_shows_empty_states(db):
    report = build_report(db)
    assert "No issues recorded." in report
    assert "No ingestion runs yet." in report


def test_orphan_references_are_detected(db):
    db.conn.execute("INSERT INTO topic_alias VALUES ('no_such_topic', 'x', 'en')")
    assert run_checks(db)["orphan_reference"] == 1


def test_repeated_checks_do_not_double_count(db):
    db.conn.execute("INSERT INTO topic_alias VALUES ('no_such_topic', 'x', 'en')")
    run_checks(db)
    run_checks(db)
    n = db.conn.execute(
        "SELECT count(*) FROM data_quality_result WHERE check_name = 'orphan_reference'"
    ).fetchone()[0]
    assert n == 1
