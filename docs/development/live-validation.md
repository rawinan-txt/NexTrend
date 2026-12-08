# Milestone 1 — Live Data Validation

**Status (revised 2026-12-06):**
- **Google Trends portion: PASSED on genuine Thailand exports.** `validate-live` gave COMPLETE, 14/14, exit 0, and the stored DuckDB records were checked by hand (below).
- **YouTube portion: NOT RUN.** Deferred from the MVP; the integration is disabled by default.
- **Milestone 1 live gate: CLOSED (2026-12-06) under the revised criteria (D26)**: the Google
  Trends result is sufficient now that YouTube has been removed from the MVP scope (D25).
- **YouTube: deferred and UNVERIFIED.** Nothing here should be read as YouTube being validated.

Nothing below counts mocked or synthetic runs as live results.

## What used real vs. mocked data

| Check | Data | Result |
|---|---|---|
| YouTube API reachability + real error shape (one request with a deliberately invalid key) | **REAL** Google response | HTTP 400 `badRequest` "API key not valid…". Parsed correctly, not retried, key not leaked. Led to the setup-hint fix |
| Google Trends export layouts (classic multiTimeline / relatedQueries, Excel re-saves, localized headers) | **REAL public files** found by the research agent (GitHub repos; not trends.google.com) | Layout confirmed. Led to 3 parser fixes (D19, Excel trailing commas, full-width colon) |
| Thai-UI header text ("สัปดาห์", "(ประเทศไทย)") | none found (the user's export used the English UI with a Thai keyword) | **Unconfirmed**: needs one real Thai-UI export |
| Importer, collector, quota, CLI, `validate-live` checker logic | **MOCKED** (`httpx.MockTransport`) + **SYNTHETIC** fixtures (`tests/fixtures/synthetic_*`, content-marked) | 132 automated tests pass (see progress.md) |
| End-to-end import of genuine Thailand Trends exports into DuckDB | **REAL**: user's `multiTimeline.csv` + `relatedQueries.csv`, keyword มัทฉะ | **PASS** (see next section) |
| Live YouTube collection (chart, snapshots, comments) into DuckDB | — | **NOT RUN**: deferred from the MVP (D25); unverified |

## Google Trends live result (2026-12-05)

Inputs, unedited, from the user's Downloads folder (English UI, Location = Thailand):

| file | sha256 | content |
|---|---|---|
| multiTimeline.csv | `d2113f05…63d4` (802 B) | `Category: All categories`; header `Week,มัทฉะ: (Thailand)`; 53 weekly rows 2025-11-30 → 2026-11-29 |
| relatedQueries.csv | `1327cb8b…1774061` (2632 B) | line 2 `"มัทฉะ: (12/5/25 - 12/5/26, Thailand)"`; TOP 25 rows; RISING 25 rows (15 Breakout) |

Format compatibility: both files parsed with the existing importer and no code changes. UTF-8 without BOM, LF line endings.

`uv run nextrend validate-live --trends-csv …multiTimeline.csv --related-csv …relatedQueries.csv`
gave **COMPLETE: 14 passed, 0 failed, 0 skipped, exit 0**. The stored records were then queried
directly (read-only) and checked against the files:

| verified | actual DuckDB value |
|---|---|
| series metadata | keyword มัทฉะ, geo TH / Thailand, `geo_confidence=file_header`, weekly, web, "All categories" |
| observations | 53 rows, 53 distinct weeks, every gap 7 days, 2025-11-30 → 2026-11-29, peak 100 on 2025-11-30, no `<1` values, first/last values match the file |
| related TOP | 25 rows, ranks 1–25, values 3–100, rank 1 "มั ท ฉะ" = 100 |
| related RISING | 25 rows, ranks 1–25, 15 `is_breakout` (index NULL, raw "Breakout"), 10 percentages with raw text kept ("+2,850%" → 2850) |
| related metadata | keyword and geo read from line 2 (`file_header`), `timeframe_label = 12/5/25 - 12/5/26` |
| source metadata | `raw_file` keeps original name, size and sha256. Raw copy stored byte-for-byte under `raw/google_trends_csv/<sha[:2]>/`. Source `google_trends_csv`, manual export |
| timestamps | naive UTC: imported/first_seen 2026-12-05 15:01 UTC; run started ≤ finished |
| idempotency | re-import of each file gives run `status=duplicate` with 0 inserted. Counts unchanged (53→53, 50→50) |
| quality | no errors. One warning (new, see below) |

Findings and fixes:
- **Possibly partial last week (fixed).** The last row (week of 2026-11-29) was exported on
  2026-12-05, before that week ended. Google's CSV does not mark partial periods, so this value
  can be misleadingly low. The importer now records a `possibly_incomplete_period` warning when a
  series' last period ends after the file's save time. The value is kept unaltered. `validate-live` shows ingestion warnings in the import line.
- **Viral/entity search intent (documented, not implemented).** 24 of 25 rising queries concern
  video clips or named people rather than matcha products, so treating them as demand would
  mislead. See `docs/research/search-intent-classification.md`.
- **Thai tokenisation (documented).** Google's related-query export puts spaces inside Thai
  words ("มั ท ฉะ"). Raw text is stored as is. A normalised form is part of the intent requirement.

## Optional: validating the deferred YouTube integration
Not needed for any current milestone. Only relevant if YouTube is brought back into scope:
set `NEXTREND_ENABLE_YOUTUBE=1` in `.env`, then follow B and C.

## Setup steps (≈15 minutes, free)

### A. Google Trends export (done 2026-12-05; repeat only to add more files)
1. Open https://trends.google.com/trends/explore in a browser.
2. Set **Location → Thailand**. Keep "Past 12 months" (weekly data) or choose another range.
   If the new Gemini Explore page opens, use **"Back to classic Explore"**.
3. Enter 1–5 keywords, e.g. `ครีมกันแดด`, `มัทฉะ`.
4. On **Interest over time**, click the download icon (⤓), which saves `multiTimeline.csv`.
5. On **Related queries** (may be labelled "Associated searches"), click ⤓, which saves `relatedQueries.csv`.
   Optional: switch the interface language to Thai and download once more, to confirm Thai headers.
6. Do not edit the files. Re-saving in Excel is tolerated but not needed.

### B. YouTube Data API key (optional, deferred integration only; free; never add billing)
1. https://console.cloud.google.com/ → create a project (e.g. `nextrend-local`). **Skip any
   billing or free-trial prompt.** The YouTube Data API does not need billing.
2. *APIs & Services → Library →* "YouTube Data API v3" → **Enable**.
3. *APIs & Services → Credentials → Create credentials → API key.* Then *Edit API key → API
   restrictions → Restrict key → YouTube Data API v3 → Save*.
4. In the project folder: `copy .env.example .env`, open `.env` in an editor, set `NEXTREND_ENABLE_YOUTUBE=1`, and paste the key after
   `YOUTUBE_API_KEY=`. Do not paste it into chat, issues or commits (`.env` is git-ignored).
5. `uv run nextrend config-check` should show `youtube_api_key: set (redacted)`.

### C. Run the YouTube validation (optional, deferred integration only; writes only to `data/validation/`)
```bash
uv run nextrend validate-live --youtube
```
The YouTube portion runs on its own. To redo everything at once, add
`--trends-csv %USERPROFILE%\Downloads\multiTimeline.csv --related-csv %USERPROFILE%\Downloads\relatedQueries.csv`.
- Cost: about 5 YouTube quota units of the free 10,000/day. No search calls.
- Output: a PASS/FAIL/SKIPPED table (SKIPPED means not verified, giving verdict INCOMPLETE and exit 1), also saved to `data/validation/live-validation-report.md`.
  Exit code 0 means every check passed.
- Checks performed: import status; Thailand geo; index range; raw file byte-for-byte; run
  provenance; duplicate re-import; TH chart + regionCode; publish ≤ collect dates; channels;
  second snapshot appended with a new timestamp; no duplicate video rows; comments collected and
  re-collected idempotently; no API key or comment-author fields in stored payloads; every request
  in the quota ledger; cross-table quality checks.
- To repeat from a clean slate, delete the `data/validation/` folder.

## Milestone 2: analytics live validation (2026-12-06)
`uv run nextrend validate-live --analytics --gold data/evaluation/intent_gold.csv` on the validation DB
(genuine มัทฉะ exports; re-run at commit e4dccbd, ruleset 2026-12-r2+782c5b8b): **INCOMPLETE**, 5 pass, 0 fail, 2 SKIPPED (exit 1).
- SKIPPED: the intent evaluation sample is insufficient. Product demand precision is 0.667 (2/3), recall 1.000, on n = 50 rows from
  1 export. The labels were assigned by the AI annotator blind to the rules and still need human verification.
  The D27 target (≥ 0.90 precision) is therefore **untested**, not met and not failed.
- SKIPPED: historical stitching. There's only one export per keyword, so it's not exercised on genuine data.
- 2026-12-06: second keyword ครีมกันแดด imported (Thai UI, Buddhist Era timeframe). 18 pass, 0 fail, 2 skipped. Still INCOMPLETE.
  Details and the BE-date fix are in progress.md.
- 2026-12-07: เรียนภาษาอังกฤษออนไลน์ plus an overlapping weekly มัทฉะ export. **26 pass, 0 fail, 1 skipped (INCOMPLETE).**
  Historical stitching passed on genuine data (44 shared weeks, ratio 0.2963, CV 0.0197). The only skip is the
  human-labelled intent evaluation.
- Steps to close: progress.md, "Next recommended actions".

