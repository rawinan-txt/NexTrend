# Milestone 1 — Implementation Plan (Data Collection Foundation)

Status: **CLOSED 2026-12-06** under the revised acceptance criteria below (D26) · Started 2026-12-05

## Scope
Local-first collection, validation and preservation of real Thailand data from:
1. **Google Trends** — manual CSV exports (interest over time, related queries).
2. **YouTube Data API v3**: keyword discovery, TH most-popular chart, video/channel metadata,
   statistics snapshots, public comments. **Implemented, then deferred from the MVP (D25)**:
   disabled by default and never live-verified.

Out of scope: website/dashboard, trend ranking engine, AI recommendations, any other source.

## Agent roles & file ownership

| Role | Owns | Mode used |
|---|---|---|
| A Research & API | `docs/architecture/data-sources.md` (facts) | **Subagent** (web-fetch) — verified official YouTube/Trends docs |
| B Data Engineering | `src/nextrend/ingestion/**` | Lead, sequential |
| C Database Architect | `src/nextrend/storage/**`, `docs/architecture/data-model.md` | Lead, sequential |
| D Python & API | `src/nextrend/collectors/**`, `src/nextrend/cli/**` | Lead, sequential |
| E QA & Testing | `tests/**` | Lead, test-first per module |
| F Security & Quality | review only | **Independent subagent** after integration |
| G Product & UX | `docs/architecture/design-system.md` | Lead, docs only |

Why mostly sequential: B, C and D share one schema and one `Database` interface; parallel edits
would collide. Parallelism was used where tasks were genuinely independent (API research while
scaffolding; independent review after integration).

## Interfaces (defined before implementation)
- `nextrend.config.settings.Settings.from_env()` → paths, optional API key, budgets, retention.
- `nextrend.storage.db.Database(path)` → `.init_schema()`, `.conn`, run/raw-file helpers.
- `nextrend.ingestion.google_trends.import_timeseries(db, settings, path, ...)` / `import_related_queries(...)`
  → `ImportResult`.
- `nextrend.collectors.youtube.client.YouTubeClient(api_key, ledger, transport=None)`
  → `.call(endpoint, params)`; raises `QuotaBudgetExceeded`, `QuotaExhausted`, `CommentsDisabled`, `YouTubeApiError`.
- `nextrend.collectors.youtube.service.YouTubeCollector(db, client)` → `discover`, `chart`, `snapshot`, `comments`.
- `nextrend.validation.quality` → `record_issue`, `run_checks`, `build_report`.

## Acceptance criteria (revised 2026-12-06, D26)
Original criteria: master prompt §17. Each criterion maps to a test or a documented manual check in `progress.md`.
The **live gate** was revised after YouTube left the MVP scope:

| Criterion | Evidence | Status |
|---|---|---|
| Google Trends: genuine Thailand exports import into DuckDB with provenance, Thailand geo, valid values, byte-for-byte raw copy, idempotent re-import, no quality errors | `validate-live` on the user's มัทฉะ exports: COMPLETE 14/14, exit 0; records checked by hand (live-validation.md) | **MET** |
| Offline engineering: tests, lint, security checks pass | progress.md verification table | **MET** |
| YouTube live collection | Not required for M1 any more. Status **deferred / unverified** | **NOT VERIFIED (out of scope)** |

