-- NexTrend DuckDB schema (current version: see SCHEMA_VERSION in db.py).
-- Conventions:
--   * Foreign keys only reference immutable rows (raw_file, google_trends_series). DuckDB
--     cannot upsert a row that other rows reference, so links to mutable dimensions
--     (dim_source, dim_category, dim_topic) are enforced by the 'orphan_reference' quality check.
--   * All TIMESTAMP columns are naive UTC.
--   * Source-specific metrics live in source-specific tables; nothing is merged into one
--     "popularity" number.
--   * Raw inputs are preserved (raw_file for CSVs, raw_api_response for API payloads).

CREATE TABLE IF NOT EXISTS schema_version (
    version     INTEGER PRIMARY KEY,
    applied_at  TIMESTAMP NOT NULL
);

-- ------------------------------------------------------------------ dimensions
CREATE TABLE IF NOT EXISTS dim_source (
    source_id      VARCHAR PRIMARY KEY,
    name           VARCHAR NOT NULL,
    access_method  VARCHAR NOT NULL,          -- official_api | manual_export | none_yet
    status         VARCHAR NOT NULL,          -- active | manual | deferred | planned | restricted
    geo_support    VARCHAR NOT NULL,          -- how Thailand scoping works for this source
    age_support    VARCHAR NOT NULL,          -- none | owner_only | aggregate_official ...
    notes          VARCHAR
);

CREATE TABLE IF NOT EXISTS dim_category (
    category_id  VARCHAR PRIMARY KEY,
    name_en      VARCHAR NOT NULL,
    name_th      VARCHAR NOT NULL
);

CREATE TABLE IF NOT EXISTS dim_topic (
    topic_id        VARCHAR PRIMARY KEY,
    category_id     VARCHAR NOT NULL,         -- dim_category (integrity: quality check)
    canonical_name  VARCHAR NOT NULL,
    origin          VARCHAR NOT NULL,         -- seed (analyst-defined) | discovered | source_native
    created_at      TIMESTAMP NOT NULL
);

CREATE TABLE IF NOT EXISTS topic_alias (
    topic_id  VARCHAR NOT NULL,               -- dim_topic (integrity: quality check)
    alias     VARCHAR NOT NULL,               -- original text, never normalised away
    language  VARCHAR NOT NULL,               -- th | en | other
    PRIMARY KEY (topic_id, alias)
);

CREATE TABLE IF NOT EXISTS topic_source_mapping (
    topic_id    VARCHAR NOT NULL,             -- dim_topic
    source_id   VARCHAR NOT NULL,             -- dim_source
    source_key  VARCHAR NOT NULL,             -- e.g. the exact query / Trends keyword
    created_at  TIMESTAMP NOT NULL,
    PRIMARY KEY (topic_id, source_id, source_key)
);

-- ------------------------------------------------------------------ provenance
CREATE TABLE IF NOT EXISTS ingestion_run (
    run_id            VARCHAR PRIMARY KEY,
    source_id         VARCHAR NOT NULL,       -- dim_source
    run_type          VARCHAR NOT NULL,
    started_at        TIMESTAMP NOT NULL,
    finished_at       TIMESTAMP,
    status            VARCHAR NOT NULL,       -- running | succeeded | partial | failed | duplicate
    params_json       VARCHAR,
    records_seen      INTEGER DEFAULT 0,
    records_inserted  INTEGER DEFAULT 0,
    records_rejected  INTEGER DEFAULT 0,
    error_message     VARCHAR
);

CREATE TABLE IF NOT EXISTS raw_file (
    raw_file_id    VARCHAR PRIMARY KEY,       -- sha256 of file bytes
    source_id      VARCHAR NOT NULL,          -- dim_source
    original_name  VARCHAR NOT NULL,
    stored_path    VARCHAR NOT NULL,
    size_bytes     BIGINT NOT NULL,
    first_run_id   VARCHAR NOT NULL,
    first_seen_at  TIMESTAMP NOT NULL
);

CREATE TABLE IF NOT EXISTS raw_api_response (
    response_id     VARCHAR PRIMARY KEY,
    run_id          VARCHAR NOT NULL,
    source_id       VARCHAR NOT NULL,
    endpoint        VARCHAR NOT NULL,
    request_params  VARCHAR NOT NULL,         -- JSON, API key removed
    http_status     INTEGER NOT NULL,
    fetched_at      TIMESTAMP NOT NULL,
    payload         VARCHAR NOT NULL          -- JSON text as returned
);

-- ------------------------------------------------------------------ Google Trends
-- One series = one keyword column of one exported file. Exports are independently
-- normalised (0-100 within that export), so series from different files are NOT comparable.
CREATE TABLE IF NOT EXISTS google_trends_series (
    series_id        VARCHAR PRIMARY KEY,
    raw_file_id      VARCHAR NOT NULL REFERENCES raw_file(raw_file_id),
    run_id           VARCHAR NOT NULL,
    keyword          VARCHAR NOT NULL,        -- original header text
    geo_code         VARCHAR NOT NULL,        -- e.g. TH
    geo_label        VARCHAR,                 -- label as found in the file, if any
    geo_confidence   VARCHAR NOT NULL,        -- file_header | user_declared
    time_resolution  VARCHAR NOT NULL,        -- daily | weekly | monthly
    search_property  VARCHAR NOT NULL,        -- web | youtube | images | news | froogle
    category_label   VARCHAR,
    period_first     DATE,
    period_last      DATE,
    imported_at      TIMESTAMP NOT NULL
);

CREATE TABLE IF NOT EXISTS google_trends_observation (
    series_id     VARCHAR NOT NULL REFERENCES google_trends_series(series_id),
    period_start  DATE NOT NULL,
    value_index   SMALLINT,                   -- 0..100 relative index, NOT search volume
    value_raw     VARCHAR NOT NULL,           -- exact cell text, e.g. "<1"
    is_below_one  BOOLEAN NOT NULL,
    PRIMARY KEY (series_id, period_start)
);

CREATE TABLE IF NOT EXISTS google_trends_related_query (
    raw_file_id    VARCHAR NOT NULL REFERENCES raw_file(raw_file_id),
    run_id         VARCHAR NOT NULL,
    keyword        VARCHAR NOT NULL,
    geo_code       VARCHAR NOT NULL,
    geo_confidence VARCHAR NOT NULL,
    list_kind      VARCHAR NOT NULL,          -- top | rising
    rank           INTEGER NOT NULL,
    query          VARCHAR NOT NULL,
    value_raw      VARCHAR NOT NULL,          -- "100", "+250%", "Breakout"
    value_numeric  INTEGER,                   -- index (top) or % growth (rising); NULL for Breakout
    is_breakout    BOOLEAN NOT NULL,
    imported_at    TIMESTAMP NOT NULL,
    PRIMARY KEY (raw_file_id, list_kind, query)
);

-- ------------------------------------------------------------------ YouTube
CREATE TABLE IF NOT EXISTS youtube_channel (
    channel_id     VARCHAR PRIMARY KEY,
    title          VARCHAR,
    country        VARCHAR,                   -- self-declared by channel owner; may be NULL
    published_at   TIMESTAMP,
    first_seen_at  TIMESTAMP NOT NULL,
    last_seen_at   TIMESTAMP NOT NULL
);

CREATE TABLE IF NOT EXISTS youtube_channel_snapshot (
    channel_id               VARCHAR NOT NULL,
    collected_at             TIMESTAMP NOT NULL,
    run_id                   VARCHAR NOT NULL,
    subscriber_count         BIGINT,          -- NULL when hidden
    hidden_subscriber_count  BOOLEAN,
    video_count              BIGINT,
    view_count               BIGINT,
    PRIMARY KEY (channel_id, collected_at)
);

CREATE TABLE IF NOT EXISTS youtube_video (
    video_id                VARCHAR PRIMARY KEY,
    channel_id              VARCHAR NOT NULL,
    title                   VARCHAR,
    description             VARCHAR,
    published_at            TIMESTAMP NOT NULL,   -- publication date (from YouTube)
    category_id             VARCHAR,              -- YouTube-native category
    default_language        VARCHAR,
    default_audio_language  VARCHAR,
    duration_iso8601        VARCHAR,
    tags_json               VARCHAR,
    first_seen_at           TIMESTAMP NOT NULL,   -- first collection date
    last_seen_at            TIMESTAMP NOT NULL
);

-- Cumulative counters as observed at collected_at. Change between observations is derived
-- later from consecutive snapshots; history before the first snapshot is never reconstructed.
CREATE TABLE IF NOT EXISTS youtube_video_snapshot (
    video_id       VARCHAR NOT NULL,
    collected_at   TIMESTAMP NOT NULL,
    run_id         VARCHAR NOT NULL,
    view_count     BIGINT,
    like_count     BIGINT,                    -- NULL when hidden/absent
    comment_count  BIGINT,                    -- NULL when disabled/absent
    PRIMARY KEY (video_id, collected_at)
);

-- How/why a video entered the dataset (search query, TH most-popular chart, manual).
CREATE TABLE IF NOT EXISTS youtube_discovery (
    run_id              VARCHAR NOT NULL,
    video_id            VARCHAR NOT NULL,
    method              VARCHAR NOT NULL,     -- search | chart_most_popular
    query               VARCHAR NOT NULL,     -- query text or chart descriptor
    topic_id            VARCHAR,
    region_code         VARCHAR,
    relevance_language  VARCHAR,
    rank                INTEGER NOT NULL,
    discovered_at       TIMESTAMP NOT NULL,
    PRIMARY KEY (run_id, video_id, query)
);

-- Public comments. Author identifiers are deliberately NOT stored (data minimisation, PDPA).
CREATE TABLE IF NOT EXISTS youtube_comment (
    comment_id     VARCHAR PRIMARY KEY,
    video_id       VARCHAR NOT NULL,
    thread_id      VARCHAR NOT NULL,
    is_reply       BOOLEAN NOT NULL,
    text_original  VARCHAR NOT NULL,
    like_count     BIGINT,
    published_at   TIMESTAMP NOT NULL,
    updated_at     TIMESTAMP,
    collected_at   TIMESTAMP NOT NULL,
    run_id         VARCHAR NOT NULL
);

CREATE SEQUENCE IF NOT EXISTS seq_quota_ledger START 1;
CREATE TABLE IF NOT EXISTS youtube_quota_ledger (
    ledger_id    BIGINT PRIMARY KEY DEFAULT nextval('seq_quota_ledger'),
    quota_day    DATE NOT NULL,               -- Pacific Time calendar day (YouTube reset)
    bucket       VARCHAR NOT NULL,            -- units | search_calls
    cost         INTEGER NOT NULL,
    endpoint     VARCHAR NOT NULL,
    run_id       VARCHAR,
    recorded_at  TIMESTAMP NOT NULL
);

-- ------------------------------------------------------------------ data quality
CREATE TABLE IF NOT EXISTS data_quality_result (
    result_id    VARCHAR PRIMARY KEY,
    run_id       VARCHAR,
    source_id    VARCHAR NOT NULL,
    check_name   VARCHAR NOT NULL,
    severity     VARCHAR NOT NULL,            -- error | warning | info
    entity       VARCHAR,                     -- table / record type
    entity_key   VARCHAR,                     -- row / line identifier
    message      VARCHAR NOT NULL,
    detected_at  TIMESTAMP NOT NULL
);

-- ------------------------------------------------------------------ migrations (idempotent)
-- v2: related-query exports state their timeframe on line 2, e.g. "kw: (1/1/25 - 12/1/25, Thailand)".
ALTER TABLE google_trends_related_query ADD COLUMN IF NOT EXISTS timeframe_label VARCHAR;

-- v3: rule-based search-intent labels over related queries (provisional; see config/intent_rules.toml).
-- query_raw / query_norm are NULL for named_entity_news rows (D29 privacy).
CREATE TABLE IF NOT EXISTS search_intent_label (
    raw_file_id      VARCHAR NOT NULL,
    list_kind        VARCHAR NOT NULL,
    rank             INTEGER NOT NULL,
    query_raw        VARCHAR,
    query_norm       VARCHAR,
    label            VARCHAR NOT NULL,
    rule_id          VARCHAR,
    ruleset_version  VARCHAR NOT NULL,
    labelled_at      TIMESTAMP NOT NULL,
    PRIMARY KEY (raw_file_id, list_kind, rank, ruleset_version)
);

-- Task 6: product trend signals (derived; additive, so SCHEMA_VERSION is unchanged).
-- Evidence/caveats hold ids, numbers and intent-label counts only; never related-query text (D29).
CREATE TABLE IF NOT EXISTS trend_signal (
    signal_id               VARCHAR PRIMARY KEY,   -- series_id|series_method_version|ruleset_version
    keyword                 VARCHAR NOT NULL,
    geo_code                VARCHAR NOT NULL,
    series_id               VARCHAR NOT NULL,
    raw_file_ids            VARCHAR[] NOT NULL,    -- [series export, related-query export?]
    kind                    VARCHAR NOT NULL,      -- demand_rising | attention_spike | stable_interest | declining_interest | insufficient_evidence
    evidence_json           VARCHAR NOT NULL,
    caveats_json            VARCHAR NOT NULL,
    series_method_version   VARCHAR NOT NULL,
    ruleset_version         VARCHAR NOT NULL,
    created_at              TIMESTAMP NOT NULL
);

-- ------------------------------------------------------------------ live trending lists (v4)
-- One snapshot = one successful fetch of a source's published trending list for one geo.
-- Items keep the source's own text, order and metrics exactly as published; nothing is
-- re-scored or merged across sources. The raw payload is kept in raw_api_response.
CREATE TABLE IF NOT EXISTS trending_snapshot (
    snapshot_id     VARCHAR PRIMARY KEY,
    source_id       VARCHAR NOT NULL,         -- dim_source
    run_id          VARCHAR NOT NULL,         -- ingestion_run
    response_id     VARCHAR NOT NULL,         -- raw_api_response (verbatim payload)
    geo_code        VARCHAR NOT NULL,         -- requested geo, e.g. TH
    fetched_at      TIMESTAMP NOT NULL,
    payload_sha256  VARCHAR NOT NULL,         -- identical payloads are not stored twice
    n_items         INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS trending_item (
    snapshot_id     VARCHAR NOT NULL,         -- trending_snapshot
    position        INTEGER NOT NULL,         -- 1-based order in the published list
    title           VARCHAR NOT NULL,         -- topic text as published
    title_norm      VARCHAR NOT NULL,         -- normalised for de-duplication across snapshots
    approx_traffic  VARCHAR,                  -- the source's own bucket text, e.g. '500+'
    traffic_floor   INTEGER,                  -- that bucket's published lower bound (500); never estimated
    started_at      TIMESTAMP,                -- the item's pubDate (UTC)
    n_news          INTEGER NOT NULL,         -- linked news articles in the payload
    news_sources    VARCHAR,                  -- JSON list of publisher names
    PRIMARY KEY (snapshot_id, position)
);
