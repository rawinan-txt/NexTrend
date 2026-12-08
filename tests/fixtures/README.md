# Test fixtures — SYNTHETIC DATA

Every file in this folder is **synthetic** and exists only for automated tests.
None of these numbers are real Google Trends or YouTube observations.

- Each CSV starts with a `# NEXTREND-SYNTHETIC-FIXTURE` line and its name starts with
  `synthetic_`. The importer refuses either signal, even after renaming or copying
  (`ingestion.google_trends` raises unless `allow_synthetic=True`, which only tests pass).
- They mimic the *structure* of real exports/API payloads, not their content.
