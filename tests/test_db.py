from nextrend.storage.db import SCHEMA_VERSION, Database

EXPECTED_TABLES = {
    "search_intent_label",
    "schema_version",
    "dim_source",
    "dim_category",
    "dim_topic",
    "topic_alias",
    "topic_source_mapping",
    "ingestion_run",
    "raw_file",
    "raw_api_response",
    "google_trends_series",
    "google_trends_observation",
    "google_trends_related_query",
    "youtube_channel",
    "youtube_channel_snapshot",
    "youtube_video",
    "youtube_video_snapshot",
    "youtube_discovery",
    "youtube_comment",
    "youtube_quota_ledger",
    "data_quality_result",
}


def _tables(db):
    rows = db.conn.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = 'main'"
    ).fetchall()
    return {r[0] for r in rows}


def test_init_creates_all_tables(db):
    assert _tables(db) >= EXPECTED_TABLES


def test_init_records_schema_version(db):
    assert db.schema_version() == SCHEMA_VERSION


def test_init_is_idempotent(settings):
    d = Database(settings.database_path)
    d.init_schema()
    d.init_schema()
    count = d.conn.execute("SELECT count(*) FROM schema_version").fetchone()[0]
    assert count == 1
    d.close()


def test_sources_are_registered_with_honest_status(db):
    rows = dict(db.conn.execute("SELECT source_id, status FROM dim_source").fetchall())
    # YouTube is implemented but deferred from the MVP and never live-verified (D25).
    assert rows["youtube_data_api_v3"] == "deferred"
    assert rows["google_trends_csv"] == "manual"
    # Future sources are registered as planned/restricted, never as connected.
    for future in ("tiktok", "instagram", "facebook", "x", "shopee", "lazada", "nso", "etda"):
        assert rows[future] in {"planned", "restricted"}


def test_four_core_categories_exist(db):
    ids = {r[0] for r in db.conn.execute("SELECT category_id FROM dim_category").fetchall()}
    assert ids == {"products", "services", "trends", "travel"}


def test_run_lifecycle(db):
    run_id = db.start_run("google_trends_csv", "import_timeseries", {"file": "x.csv"})
    db.finish_run(run_id, "succeeded", seen=3, inserted=2, rejected=1)
    row = db.conn.execute(
        "SELECT status, records_seen, records_inserted, records_rejected, finished_at "
        "FROM ingestion_run WHERE run_id = ?",
        [run_id],
    ).fetchone()
    assert row[:4] == ("succeeded", 3, 2, 1)
    assert row[4] is not None


def test_v1_database_is_migrated_to_v2(settings):
    d = Database(settings.database_path)
    d.init_schema()
    d.conn.execute("ALTER TABLE google_trends_related_query DROP COLUMN timeframe_label")
    d.conn.execute("DELETE FROM schema_version")
    d.conn.execute("INSERT INTO schema_version VALUES (1, now()::TIMESTAMP)")
    d.init_schema()  # re-open = migrate
    cols = {r[0] for r in d.conn.execute("DESCRIBE google_trends_related_query").fetchall()}
    assert "timeframe_label" in cols
    assert d.schema_version() == SCHEMA_VERSION == 4
    d.close()


def test_v2_database_is_migrated_to_v3(settings):
    d = Database(settings.database_path)
    d.init_schema()
    d.conn.execute("DROP TABLE search_intent_label")
    d.conn.execute("DELETE FROM schema_version")
    d.conn.execute("INSERT INTO schema_version VALUES (2, now()::TIMESTAMP)")
    d.init_schema()
    cols = {r[0] for r in d.conn.execute("DESCRIBE search_intent_label").fetchall()}
    assert {"raw_file_id", "list_kind", "rank", "query_norm", "ruleset_version"} <= cols
    assert d.schema_version() == SCHEMA_VERSION == 4
    d.close()


def test_v3_database_gains_trending_tables_without_losing_data(tmp_path):
    path = tmp_path / "v3.duckdb"
    with Database(path) as d:
        d.init_schema()
        d.conn.execute("DROP TABLE trending_item")
        d.conn.execute("DROP TABLE trending_snapshot")
        d.conn.execute("DELETE FROM schema_version WHERE version = 4")
        d.conn.execute("INSERT OR IGNORE INTO schema_version VALUES (3, now())")
        d.start_run("google_trends_csv", "import")
    with Database(path) as d:
        d.init_schema()
        assert d.schema_version() == 4
        assert d.conn.execute("SELECT count(*) FROM ingestion_run").fetchone()[0] == 1
        assert d.conn.execute("SELECT count(*) FROM trending_snapshot").fetchone() == (0,)
