# NexTrend Roadmap

**Revised 2026-12-06 (D25, D26).** Zero budget, authentic data only, Thailand only.

## Source priorities (MVP)
| # | Source | Status | Role |
|---|---|---|---|
| 1 | **Google Trends** (manual CSV export) | `manual`: implemented and **live-validated** (14/14, 2026-12-05) | Primary validated source |
| 2 | **TikTok Creative Center** | `restricted`: not connected | **Investigated in M2: NO-GO** for importer/API/scraping (D34). Only optional manual notes on aggregate trends. See `docs/research/tiktok-creative-center-feasibility.md` |
| 3 | **Shopee / Lazada** | `restricted`: not connected | Future product intelligence |
| 4 | **Instagram / Facebook** | `restricted`: not connected | Future social trend sources |
| 5 | **Age-based datasets** (NSO, ETDA) | `planned`: not connected | Optional, only where authentic aggregate demographic data exists. NexTrend never infers age |
| – | YouTube Data API v3 | `deferred`: implemented, **disabled, never live-verified** | Kept as an optional integration (`NEXTREND_ENABLE_YOUTUBE=1`). Not part of the MVP |
| – | X (Twitter), tourism datasets | `restricted` / `planned` | Not prioritised |

## Milestones
| Milestone | Status | Gate |
|---|---|---|
| M1 Data Collection Foundation | **Closed 2026-12-06** under revised criteria (D26) | Google Trends live validation COMPLETE on genuine Thailand exports (done: 14/14) |
| M2 Trend Analytics & Intent | **Implemented 2026-12-06; live gate INCOMPLETE** | `validate-live --analytics` on genuine data (3 keywords, 2026-12-07): 26 pass, 0 fail, 1 skipped. Historical stitching passed. Only the human-labelled intent evaluation is open (labels plus enough predicted positives) |
| M3 Analytics Dashboard | **Implemented 2026-12-07** (local, read-only, not deployed) | `nextrend dashboard`: 5 pages on genuine data, evidence-based feature gating (D36–D40). Visual check done in headless Edge. Product demand features stay Unavailable until the M2 intent evaluation passes |
| M4+ | Not planned, not started | Needs user direction. The TikTok outcome (D34) removes TikTok as an automated source |

## YouTube: what "deferred" means
- The code, tests and schema tables stay. All YouTube commands refuse unless
  `NEXTREND_ENABLE_YOUTUBE=1`; `youtube purge` and `youtube quota` keep working, for retention compliance.
- **Unverified:** only one live request was ever made (a deliberately invalid key, which gave the real
  400 error shape). No real collection has been run. Re-enabling it needs the YouTube portion of
  `validate-live` to pass first.
