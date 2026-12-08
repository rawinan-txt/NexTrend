# Milestone 3 plan: local analytics dashboard with evidence-based feature gating

**Status:** approved by the user to proceed 2026-12-07 (conditional release). Milestone 2's code is implemented, but its
intent-accuracy sign-off is **INCOMPLETE** and stays that way here.

## Decisions
- **D36 Stack:** Streamlit + Plotly (both free and open source), in an optional `dashboard` extra. It reuses the existing Python
  analytics and DuckDB directly, so no business logic is duplicated in JavaScript and no server, hosting or build step is needed.
  React was considered and rejected for now: it would need an API layer and duplicated view logic for no M3 benefit.
- **D37 Read-only:** the dashboard opens DuckDB with `read_only=True`. It never writes, so it cannot race the CLI.
  It shows whichever data dir `NEXTREND_DATA_DIR` points to (the genuine data currently lives in `data/validation`).
- **D38 Feature gating:** `config/feature_status.toml` is a human-edited evidence registry. Each feature has one of
  VALIDATED / EXPERIMENTAL / INSUFFICIENT DATA / UNAVAILABLE plus its evidence.
  - Code enforces the rules: VALIDATED needs dated genuine-data evidence.
  - Product-demand features can be VALIDATED only with a recorded human-labelled, held-out evaluation meeting precision
    ≥ 0.90 (≥ 20 gold and ≥ 20 predicted positives, ≥ 3 exports).
  - Views can only *downgrade* a status (e.g. to INSUFFICIENT DATA for a sparse series), never upgrade it.
  - Passing tests never changes a status.
- **D39 Privacy:** the dashboard data layer never selects related-query text. Intent output is shown only as label counts
  (EXPERIMENTAL). Raw files and databases stay in git-ignored `data/`.
- **D40 Fonts:** Inter and IBM Plex Sans Thai (SIL OFL) are bundled locally, so the dashboard makes no external requests.

## Layout
- `src/nextrend/dashboard/data.py`: pure, read-only query layer returning dataclasses (no Streamlit import, unit-tested).
- `src/nextrend/dashboard/features.py`: loads and validates the feature registry, and evaluates per-view downgrades.
- `src/nextrend/dashboard/theme.py`: design tokens (from `docs/architecture/design-system.md`), CSS and the Plotly template.
- `src/nextrend/dashboard/app.py` plus `pages/`: Streamlit UI, kept thin. Page order: Overview, Trend Explorer,
  Historical Analytics, Data Sources & Quality, Product Intelligence.
- `nextrend dashboard` CLI command: launches `streamlit run` on localhost only.

## Tasks
1. Data layer, feature registry and read-only DB (controller, TDD).
2. Streamlit UI and theme (dashboard-developer agent), built on task 1's interfaces. Includes AppTest smoke tests per page on
   synthetic data, plus empty-database states.
3. Visual inspection: screenshots of every page with the genuine data. Then a UX pass.
4. Independent QA and security review (separate agent): privacy, read-only use, gating honesty, no fabricated rankings.
5. Docs (README run commands, architecture, decisions), full verification, local commit.

## Intent workstream (separate, paused on user input)
The 103 genuine queries become the development set once **you** label them (`labelling-guide-th.md`). A held-out set
comes from new product keywords. M3 adds an `intent confusion` report (counts only) to the evaluation output.
Rules are not changed until human labels exist.

## Acceptance
As in the M3 brief §11. Visual verification is reported as incomplete if no browser is available.
