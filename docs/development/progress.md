# Progress

**Current milestone:** 2 (Trend Analytics & Intent), **implemented 2026-12-06; live gate INCOMPLETE** (needs more genuine data).
Milestone 1: CLOSED 2026-12-06 (D26). **Milestone 3: implemented 2026-12-07** (local dashboard, not deployed).
**Last updated:** 2026-12-07

## Milestone 3 (2026-12-07): local analytics dashboard
- `nextrend dashboard`: Streamlit + Plotly, read-only DuckDB, five pages (D36–D40). Architecture: `docs/architecture/dashboard.md`.
- Evidence registry `config/feature_status.toml`, with its rules enforced in code:
  - Validated: interest over time, historical stitching.
  - Experimental: trend statistics, intent labels.
  - Unavailable: demand, ranking, opportunity, revenue, sales volume, service demand, age, YouTube, TikTok.
- Process:
  - data layer and registry built with TDD;
  - UI by a Dashboard Developer agent;
  - visual pass in headless Edge at 1440 px and 390 px on genuine data (5 issues fixed; no console errors, no external requests);
  - independent QA + security review: **PASS WITH FIXES**, no Critical. All 5 Important issues fixed:
    - malformed registry or schema-less DB gave tracebacks;
    - a NaN precision bypassed the 0.90 gate;
    - purchase/usage counts were visible (now merged with unknown while demand is unvalidated);
    - the report expander rendered markdown (now plain text).
  - Also fixed: markdown escaping of data values, unknown registry ids, TikTok never-enabled, calendar-month windows, `.streamlit/config.toml` safe defaults, error details hidden in the browser.
- Verification: 451 tests pass; ruff clean; bandit 0 issues in `src/nextrend/dashboard`; pip-audit on the exported lockfile found no known vulnerabilities.
- Privacy: the reviewer rendered all pages in 15 states against the genuine DB; 0 of 181 related-query strings appeared.
- **Not changed by M3:** the M2 intent evaluation is still INCOMPLETE. It needs human labels on a dev set plus a held-out set, with ≥ 20 predicted positives at precision ≥ 0.90. Product demand features stay Unavailable until then.

## Milestone 2 (2026-12-06)
Built with subagent-driven development: one implementer per task batch, an independent spec and quality
review per batch, fix loops until approved, then a final whole-milestone review.
- Query normalisation; versioned intent rules (8 labels; product demand = purchase ∪ usage; D27–D29).
- `nextrend intent classify | report | evaluate` (schema v3, `search_intent_label`; reports show no query text, D32).
- Series statistics: median/MAD baseline, robust spikes, Yue–Wang-corrected Mann–Kendall, Theil–Sen (D30, D33).
- Overlap-median-ratio stitching with refusal rules; `nextrend history A B` (D31).
- Product signals with an effect-size gate; `nextrend analyze`, `nextrend signals` (`trend_signal`).
- `validate-live --analytics` honest checks (SKIPPED is never a pass, D35).
- TikTok Creative Center feasibility study: NO-GO for an importer, API or scraping (D34).
- Methodology: `docs/research/product-signal-methodology.md`.

### M2 live validation on genuine data (validation DB, the user's มัทฉะ exports; run 2026-12-06 at commit e4dccbd)
| Check | Result |
|---|---|
| every related query labelled (ruleset 2026-12-r2+782c5b8b) | PASS (50/50) |
| signals trace to raw files | PASS |
| no related-query text in signals report | PASS (91 strings checked) |
| incomplete points excluded | PASS (1 flagged week excluded) |
| intent evaluation (product demand precision ≥ 0.90) | **SKIPPED: insufficient sample.** precision 0.667 (2/3), recall 1.000 (2/2), n = 50, 1 export; also all 50 gold labels are AI-assigned, so not human-verified |
| historical stitching on genuine data | **SKIPPED:** only one export per keyword |
| cross-table quality | PASS |
| **Verdict** | **INCOMPLETE** (5 pass, 0 fail, 2 skipped; exit 1) |

Signal for มัทฉะ (TH): **stable_interest**. Flat (corrected p = 0.18, slope 0), baseline 16, no recent spike.
Historical spikes from Nov 2025 to Jan 2026 and Jun to Jul 2026. Rising related queries were 7% product demand.

### Second genuine keyword: ครีมกันแดด (sunscreen), imported 2026-12-06
- Inputs: the Thai-UI exports multiTimeline (sha256 a23dc58f…) and relatedQueries (sha256 b344d20f…). The originals were copied unmodified. Hashes match.
- The timeline header `ครีมกันแดด: (ไทย)` gives TH with `geo_confidence=file_header`. There are 54 weekly points from 2025-11-30 to 2026-12-06, with no missing values.
- The week of 2026-12-06 (export day) is flagged `possibly_incomplete_period` and excluded from statistics (53 usable points).
- Related queries: 25 TOP (rank 1–25) and 4 RISING (rank 1–4, no Breakout), all TH. Timeframe label `6/12/68 - 6/12/69`
  (Thai locale: day-first with **Buddhist Era** years, so 6 Dec 2025 to 6 Dec 2026).
- `validate-live --trends-csv … --related-csv … --analytics`: **18 pass, 0 fail, 2 skipped (INCOMPLETE, exit 1)**.
  - Both files are preserved byte-for-byte with provenance, and each re-import is detected as a duplicate (54→54 and 29→29).
  - The two skips are unchanged: the intent evaluation and historical stitching.
- Signal: **stable_interest**. Flat (corrected p = 0.87, slope 0), baseline 68, latest complete week 64.
  Historical spikes 29 Mar to 12 Apr 2026 (the Thai hot season).
- **Bug found and fixed:** Buddhist Era years were read as 2068, which wrongly added the "different timeframe" caveat.
  BE years now mean Thai locale and a day-first reading. A Gregorian two-digit label stays ambiguous and keeps the caveat.
- **Intent coverage gap:** all 29 sunscreen related queries are `unknown` under ruleset 2026-12-r2. The rules don't yet
  recognise general care or usage phrasing (apply on face or body, for sensitive skin or children, which brand is good, reviews,
  convenience-store purchase). Demand share is therefore n/a. The rules were **not** changed to fit this export, because
  it should serve as evaluation data (D27). Any rule change must be measured on human labels, ideally from exports not used to write it.

## Milestone 1 closure (2026-12-06)
| Gate item | Result |
|---|---|
| Google Trends live validation on genuine Thailand exports | **PASS**, 14/14, exit 0 (2026-12-05) |
| Offline engineering checks | **PASS** (table below) |
| YouTube live collection | **Deferred, unverified.** Removed from MVP scope (D25), no longer a gate (D26) |

Scope change (D25): YouTube is kept as an optional, disabled integration (`NEXTREND_ENABLE_YOUTUBE=1`).
`dim_source` marks it `deferred`. New source priority: see `roadmap.md`.

## Done
- Project scaffold (uv, Python 3.13, src layout), `.env.example`, `.gitignore`, git repo.
- DuckDB schema v1 with provenance, raw preservation, quality results and quota ledger.
- Google Trends CSV import: interest over time (English + Thai UI, daily/weekly/monthly, `<1`)
  and related queries (top/rising/Breakout). Thailand-only, idempotent, row-level rejection log.
- YouTube Data API v3 connector (**deferred, disabled by default, never live-verified**): discovery (`regionCode=TH`, `relevanceLanguage=th`), TH
  most-popular chart, video/channel metadata and snapshots, comments (no author identity),
  two-bucket quota ledger with budgets, retries/backoff, quota-exhaustion handling, 30-day purge.
- Seed taxonomy (4 categories, Thai/English aliases) and the `seeds` CLI.
- Data quality: ingestion-time checks plus 9 cross-table checks and a reproducible Markdown report.
- CLI: init-db, config-check, seeds, trends, youtube (discover, discover-seeds, chart, snapshot,
  comments, quota, purge), runs, quality-report, coverage.
- Independent review (separate agent): 9 findings. 1–8 fixed with regression tests; 9 is a known limitation.

## Live Data Validation phase (2026-12-05)
- Added `nextrend validate-live` (separate validation DB, PASS/FAIL/SKIPPED report; skips are never passes).
- Real-data evidence so far: one live YouTube error response (invalid key) and genuine public
  Trends export layouts. At that point no genuine export or key was available (Trends exports arrived later the same day; see below), so the
  end-to-end live runs are still pending. See `live-validation.md` for exact steps.
- Fixes from this phase: related-query geo bypass via line 2 (D19); unparseable or
  parenthesised location headers no longer fall back to `--geo`; long-date timeframes parsed;
  Excel/full-width-colon preambles; empty search/chart results crashed (`executemany([])`);
  setup hints for an invalid key or a disabled API; `validate-live` honesty fixes (run-scoped
  checks, SKIPPED status, JSON-key author check, refuses the main data dir, checks inputs up front);
  locked DB → clean error; related INSERT uses named columns; schema v2 migration.
- Independent review (separate agent) of this phase: 9 findings, all addressed.

## Google Trends live validation (2026-12-05)
- The user supplied genuine Thailand exports for มัทฉะ (multiTimeline.csv, relatedQueries.csv). `validate-live` gave 14/14 PASS, exit 0. DuckDB records were checked by hand (live-validation.md).
- New: `possibly_incomplete_period` warning (D23). Requirement documented: Search Intent Classification (D24).

## Verification status (2026-12-06, M1 closure)
| Check | Result |
|---|---|
| `uv run pytest` | 132 passed (offline; mocked API; synthetic fixtures) |
| `uv run ruff check .` / `ruff format --check .` | pass / pass |
| `uvx bandit -r src` | 5 × B608, reviewed: false positives (fixed identifiers only) |
| pip-audit of locked deps (`uv export` → `pip-audit -r --no-deps --disable-pip`) | no known vulnerabilities (21 packages) |
| Secret scan (tracked + untracked) | clean |
| CLI error paths (no inputs, no key, missing file, synthetic file, locked DB) | clean exit 2, no traceback |
| **Live YouTube collection** | **NOT run: deferred and unverified** (only one real invalid-key probe ever made) |
| **Genuine Google Trends import** | **PASS**: real มัทฉะ exports, 14/14 checks, records checked by hand |

## Known limitations
- Province-level Trends exports are rejected (needs a province-name → ISO 3166-2 allowlist).
- Re-importing a Trends file whose earlier import stored nothing re-records its quality issues.
- `commentThreads.list` returns at most 5 replies per thread inline. Full reply trees (`comments.list`) are not collected.
- (Deferred YouTube) Snapshot history would be limited by the 30-day storage rule.
- The DuckDB file is single-writer: don't run two collection commands at once.

### Third keyword plus historical stitching on genuine data (2026-12-07)
Inputs (Thai UI, originals copied unmodified, sha256 verified):
- `multiTimeline (2).csv` (43f79e22…) and `relatedQueries (2).csv` (683fdfeb…): **เรียนภาษาอังกฤษออนไลน์**, TH (`(ไทย)` header),
  weekly 2025-11-30 to 2026-12-06 (54 points). The export-day week 2026-12-06 is flagged incomplete and excluded.
  Two isolated weeks read 0 (2026-09-20, 2026-10-18; Trends shows 0 below its volume threshold). Related: 22 TOP, 2 RISING,
  no Breakout. Timeframe `6/12/68 - 6/12/69` (Buddhist Era, day-first).
- `multiTimeline (3).csv` (0ac4b99e…): **มัทฉะ**, TH, weekly 2025-12-28 to 2026-10-25 (44 points, all complete).
  The brief's file name `(3)(1)` did not exist, so the file was identified by content. The original มัทฉะ export is
  **weekly, not daily**: 2025-11-30 to 2026-11-29, 53 points (sha256 d2113f05…).

`validate-live --trends-csv ×2 --related-csv --analytics`: **26 pass, 0 fail, 1 skipped, INCOMPLETE, exit 1**.
- Records were checked directly in DuckDB: TH from the file header, UTC timestamps, each re-import marked `duplicate`
  (54→54, 44→44, 24→24), no duplicate observation keys, raw files byte-identical.
- **Historical stitching PASSED on genuine data for the first time.**
  - Overlap: 44 shared weeks (2025-12-28 to 2026-10-25), 44 used, none skipped as incomplete or zero.
  - Median ratio A/B = 0.2963 (range 0.2833–0.3091), CV = 0.0197 against the 0.25 refusal limit.
  - An independent recomputation from the raw CSVs, without NexTrend code, gave the same numbers. Integer rounding of the
    original's small values (13–30) explains about 90% of the CV.
  - The new export lies entirely inside the original, so stitching **adds no new periods**. It confirms that the two
    independently normalised exports agree after scaling: the new peak of 100 on 2026-07-19 maps to 29.6, against the
    original's 30.
  - The trend reading is unchanged: flat on either scale (p = 0.18 on the original's scale, 0.46 on the new one's), so stable_interest.
- `history` and the validate-live check now print this overlap evidence. Before, they showed only "stitched (N points)".
- English-learning signal: **stable_interest** (search interest only). Baseline 54, latest complete week 45, p = 0.81,
  one historical spike (2026-07-05). **No service-demand signal is possible**: the label set has no service-demand label,
  `demand_rising` is defined from product labels, and 23 of 24 related queries are `unknown` (1 `local_service`).
- Intent coverage across all 103 genuine related queries (ruleset 2026-12-r2+782c5b8b): 22 classified (21%), 81 unknown (79%),
  3 predicted product demand. Failure patterns: no vocabulary for study, course, exam or free learning (education services), or for
  application site, skin type or brand comparison (personal care). The rules were deliberately **not** tuned to these exports.
- Each export produces its own signal, so มัทฉะ now has two (one per export). Both read stable_interest.
- The labelling template for all 103 rows is at `data/validation/evaluation/intent_gold_template.csv` (git-ignored).
  The Thai guide is in `docs/development/labelling-guide-th.md`.

## Next recommended actions (user) — M2 gate (status 2026-12-07, after 3 genuine keywords)
Done on genuine data: provenance, geo, idempotency, incomplete periods, labels exist, privacy, signals, **historical stitching**.
The only open check is the human-labelled intent evaluation (D27):
1. **Label the 103 rows** in `data/validation/evaluation/intent_gold_template.csv` following
   `docs/development/labelling-guide-th.md`, with a human `annotator` and no `ai:` prefix. This replaces the 50 AI-assigned rows.
2. **Expect the sample rule to still fail on predicted positives.** The rules predict only 3 product-demand rows out of 103,
   and the gate needs ≥ 20 predicted and ≥ 20 gold. At today's rate (~3%) that would take roughly 650+ related rows (25+ exports),
   which is impractical. Realistic route, which needs your decision:
   a. use your labelled 103 rows as a **development set** to revise the rules with general vocabulary;
   b. export **4–6 new product keywords** (unseen, about 100–150 related rows) as a **held-out test set** and label them;
   c. run `validate-live --analytics --gold <held-out gold>`. COMPLETE (exit 0) closes the gate if precision ≥ 0.90.
3. **Review the TikTok feasibility study** (`docs/research/tiktok-creative-center-feasibility.md`).
4. Policy decision (D35): can an honest NOT MET on a proper sample close M2? As written, it blocks.
