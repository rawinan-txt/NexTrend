# NexTrend Design Direction (for future milestones; no frontend in Milestone 1)

**Brand:** NexTrend · **Tagline:** Spot Trends. Find Opportunities. · **Direction:** Modern Analytics, Light Mode

## Tokens
| Token | Value |
|---|---|
| primary | `#2563EB` |
| primary-dark | `#1D4ED8` |
| accent-teal | `#0D9488` |
| background | `#F8FAFC` |
| surface | `#FFFFFF` |
| text-primary | `#0F172A` |
| text-secondary | `#64748B` |
| border | `#E2E8F0` |
| fonts | Inter (Latin), IBM Plex Sans Thai (Thai) |
| sidebar | ~248px |
| radius | cards 12–16px, buttons 8–10px |
| spacing | card padding 20–24px, grid gap 16–24px |

## Data-transparency requirements (non-negotiable for every chart)
1. **Source badge and collection date** on every metric (from `ingestion_run`/`raw_file`).
2. **Metric definition on hover/inline.** Example: "Google Trends index (0–100, relative within this
   export; not search volume)".
3. **Never put Trends indices and YouTube views on one axis**, or in one score, without a
   documented method.
4. **Respect time resolution.** Only offer daily/weekly/monthly views a source actually has.
5. **Explicit empty states.** "No authentic data collected yet for this source", never a placeholder chart.
6. **Thailand scope label** with confidence (`file_header` vs `user_declared`; YouTube "as seen
   from TH").
7. **Age.** Show only source-native age bands from official aggregate sources (NSO/ETDA), always
   labelled as Thailand-wide context, never as audience age of a trend.
8. **No promises.** Opportunity views carry the note "signals of interest, not predictions of sales".

## Future pages
Overview · Trend Radar · Product Intelligence · Audience Insights · Pain Point Explorer ·
Opportunity Explorer · Historical Analytics · Data Sources (built from `dim_source` + coverage).
