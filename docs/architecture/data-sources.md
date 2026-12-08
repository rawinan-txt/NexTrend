# Data Source Registry & API Limitations

Verified 2026-12-05 by the Research agent against official pages (URLs below). Re-verify
before relying on numbers, because Google marks quota defaults as "subject to change".

## Source priority (revised 2026-12-06, D25)
1. Google Trends (primary, live-validated) · 2. TikTok Creative Center (investigated: NO-GO, D34) ·
3. Shopee / Lazada · 4. Instagram / Facebook · 5. Age datasets (optional, authentic only).
YouTube is **deferred**. See `docs/development/roadmap.md`.

## YouTube Data API v3 (status: DEFERRED: implemented, disabled by default, never live-verified)
Kept as an optional integration (`NEXTREND_ENABLE_YOUTUBE=1`). The facts below were verified
against official docs on 2026-12-05 but have **not** been exercised with a real key.
| Fact | Value | Source |
|---|---|---|
| Default quota | 10,000 units/day for most endpoints **plus** a separate 100 `search.list` calls/day | developers.google.com/youtube/v3/determine_quota_cost, /getting-started |
| Costs used | `search.list` 1 call (search bucket); `videos.list`, `channels.list`, `commentThreads.list` 1 unit each | determine_quota_cost |
| Reset | midnight Pacific Time | determine_quota_cost |
| Failed requests | still cost quota (≥1) | getting-started |
| Batch | `videos.list` up to 50 IDs | docs/videos/list |
| TH chart | `videos.list?chart=mostPopular&regionCode=TH` | docs/videos/list |
| `regionCode` on search | "Display the content as seen by viewers in this country". Does **not** mean videos from Thailand | docs/search/list |
| Comments | `commentThreads.list` maxResults ≤100, `textFormat=plainText`, `order=time\|relevance`; disabled → 403 `commentsDisabled` | docs/commentThreads/list, docs/errors |
| Errors | `quotaExceeded` (403, not retried), `rateLimitExceeded` (403, retried), `backendError` (503, retried) | docs/errors |
| Demographics | Audience age/gender only via YouTube Analytics API for **channel owners** (OAuth), so not available for public videos | research report; Analytics API docs |
| Storage | Developer Policies limit storing non-authorized API data, including statistics, to **30 days** before it must be refreshed or deleted | developers.google.com/youtube/terms/developer-policies |

**Conflict with research reports:** older guides (and the Phase 2 report's per-endpoint table)
price `search.list` at 100 units per call. The current official page lists a separate
100-calls/day bucket. NexTrend defaults to the official model and offers
`YOUTUBE_SEARCH_QUOTA_MODEL=units_100` as a conservative fallback.

**Retention vs. history (open issue):** multi-month snapshot history conflicts with the 30-day
storage rule. Milestone 1 provides `nextrend youtube purge` (manual, with `--dry-run`) and a
coverage warning. Whether aggregated derived metrics can be kept longer needs a policy review,
but only if YouTube is re-enabled (it is deferred, D25).

**Geography:** Thailand scoping is approximate. Search results are ranked as seen from TH, the
chart is TH-specific, and channel `country` is self-declared. Thai language does not prove a Thai
audience.

## Google Trends (status: manual CSV, live-validated 2026-12-05 on genuine Thailand exports)
- Values: each point is divided by total searches for that geography and time range, then scaled
  0–100. They are **relative**, not volume. Low-volume terms show 0. "<1" appears in exports and is
  preserved as text (the support pages do not define it).
- Time zones: ranges of 30 days or more use UTC; ranges of 7 days or less use local time (Trends FAQ).
- Only exports whose header says Thailand (English or Thai UI), or files with no location label
  imported with `--geo TH|TH-xx`, are accepted. Province-labelled exports are rejected for now.
- Each export is normalised separately. Files are compared only through the overlap-median-ratio
  method (`nextrend history`, D31), which refuses when overlap is insufficient or inconsistent.
- **Google Trends API (Alpha)** gives consistently scaled data but is invite-only (research
  report). It's not integrated. The importer interface leaves room for it.
- Automated scraping of trends.google.com is **not** implemented (ToS / robots.txt).
- Age/gender: not available.

## Not connected (registered as planned/restricted only)
| Source | Why not now |
|---|---|
| TikTok Creative Center (**investigated: NO-GO, D34**) | UI-only trend pages with a TH filter. No known export/API for market trends, and scraping is not allowed. The M2 study (2026-12-06) found no official export or trend API, Research API excludes Thailand and commercial use, ToS bans automated collection, so: manual notes only |
| Instagram / Facebook | Graph APIs are owner-scoped |
| X | Paid API tiers (violates the zero-budget rule) |
| Shopee / Lazada | Open APIs need seller authorisation |
| NSO / ETDA | Free official age-related context (CSV/XLSX/PDF reports). Planned file importers |
| Tourism datasets | Province-level open data. Planned |
