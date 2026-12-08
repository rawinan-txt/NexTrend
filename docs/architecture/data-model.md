# Data Model (DuckDB, schema v3)

Source of truth: `src/nextrend/storage/schema.sql`. This page explains *why*.

## Principles
- **Provenance everywhere.** Every fact links to an `ingestion_run`. CSVs are preserved
  byte-for-byte (`raw_file`, content-addressed by SHA-256 under `data/raw/<source>/`). API
  payloads are preserved in `raw_api_response` with the API key removed and comment-author
  fields scrubbed.
- **Source-specific metrics stay separate.** Trends indices and YouTube counters are never merged
  into one "popularity" number.
- **Raw observations ≠ derived analytics.** Milestone 1 stores observations only. Derived tables
  (deltas, rankings) come later and stay rebuildable from these.
- **Timestamps are naive UTC.** YouTube quota days are computed in Pacific Time (Google's reset).

## Entities

| Table | Grain | Key | Notes |
|---|---|---|---|
| `dim_source` | source | `source_id` | Honest status: `active`, `manual`, `deferred`, `planned`, `restricted` |
| `dim_category` | category | `category_id` | products, services, trends, travel |
| `dim_topic` | topic | `topic_id` | `origin` = seed / discovered / source_native |
| `topic_alias` | alias text | (topic, alias) | original Thai/English text preserved |
| `topic_source_mapping` | topic × source key | (topic, source, key) | e.g. which query was used for a topic |
| `ingestion_run` | run | `run_id` | status: running, succeeded, partial, failed, duplicate |
| `raw_file` | file | SHA-256 | basis of CSV idempotency |
| `raw_api_response` | API call | uuid | purged with YouTube retention |
| `google_trends_series` | keyword column of one export | hash(file, column, keyword) | geo + `geo_confidence` (file_header / user_declared), resolution, property |
| `google_trends_observation` | series × period | (series, period_start) | `value_index` 0–100 or NULL with `is_below_one` |
| `google_trends_related_query` | file × list × query | (file, kind, query) | top index / rising %, `is_breakout` |
| `youtube_video` | video | `video_id` | `published_at` (YouTube) vs `first_seen_at`/`last_seen_at` (us) |
| `youtube_video_snapshot` | video × collection time | (video, collected_at) | cumulative counters; NULL = hidden/absent |
| `youtube_channel` / `_snapshot` | channel (× time) | | `country` is self-declared by the owner |
| `youtube_discovery` | run × video × query | | how a video entered the dataset (search vs TH chart) |
| `youtube_comment` | comment | `comment_id` | no author identifiers |
| `youtube_quota_ledger` | request attempt | sequence | bucket `units` / `search_calls` |
| `data_quality_result` | finding | uuid | ingestion-time and cross-table checks |
| `search_intent_label` (v3) | related query × ruleset | (raw_file, kind, rank, ruleset_version) | intent label; `query_norm` NULL for named-person rows (D29) |
| `trend_signal` (M2) | series × method × ruleset | `signal_id` | signal kind and evidence (ids, counts and numbers only, no query text), raw_file_ids for provenance |

## Idempotency
- CSV: same bytes → same `raw_file_id` → run recorded as `duplicate` and nothing inserted. Row
  primary keys + `INSERT OR IGNORE` add a second guard.
- YouTube: dimensions are upserted. Snapshots are keyed by `(video_id, collected_at)`, so each
  run adds one observation per video (intended history). Comments are upserted by `comment_id`.

## Foreign keys
DuckDB cannot upsert a row that other rows reference. FKs are therefore declared only toward
immutable rows (`raw_file`, `google_trends_series`). Links to mutable dimensions are checked by the
`orphan_reference` data-quality check.
