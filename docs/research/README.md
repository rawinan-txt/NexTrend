# Research References

The two reports (`Thailand Consumer Trend Data Feasibility.pdf`, `ThaiTrend Intelligence Phase 2
Research.pdf`, in Thai) were provided by the project owner. They are **not committed** here, so
keep them in your own storage. They were treated as references, not specifications.

Findings used in Milestone 1, after verification against official docs (see
`../architecture/data-sources.md`):
- (M1-era finding, superseded by D25: Google Trends is now the primary source and YouTube is deferred.)
  YouTube Data API v3 was then the primary automated source. Separate discovery (`search.list`) from
  tracking (`videos.list` batches of 50), and build velocity from repeated snapshots.
- Google Trends: manual Thailand CSV exports. The index is relative. Use anchor keywords for
  cross-file comparison (future). The Alpha API is invite-only.
- TikTok Creative Center: manual research only (no export/API, no scraping).
- Audience age: not available from YouTube public data or Trends. NSO/ETDA give official aggregate
  context.

Where the reports disagreed with current official docs (search.list quota pricing), the official
docs were followed and the difference is documented.
