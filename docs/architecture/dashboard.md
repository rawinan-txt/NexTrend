# Dashboard architecture (Milestone 3)

A local, read-only Streamlit + Plotly dashboard over the NexTrend DuckDB database (D36–D40).
There is no server to host, no build step and no external request.

## Run
```bash
uv sync --extra dashboard                      # once: streamlit + plotly (free, open source)
NEXTREND_DATA_DIR=data/validation uv run nextrend dashboard            # genuine data currently lives here
# PowerShell: $env:NEXTREND_DATA_DIR="data/validation"; uv run nextrend dashboard
```
Then open http://127.0.0.1:8501. Running `streamlit run src/nextrend/dashboard/app.py` from the repo root picks up the same safe defaults from `.streamlit/config.toml`. `--port` changes the port.

The launcher (`cli/main.py: dashboard_command`) runs `streamlit run src/nextrend/dashboard/app.py` with:
- `--server.address 127.0.0.1`: localhost only;
- `--browser.gatherUsageStats false`: no telemetry;
- `--client.toolbarMode viewer`: no Deploy button;
- `--server.enableStaticServing true`: the bundled fonts;
- the light theme tokens.

## Layers
```
config/feature_status.toml ──► dashboard/features.py   evidence registry, rules enforced in code (D38)
DuckDB (read_only=True)    ──► dashboard/data.py       pure query layer → dataclasses; no Streamlit, no query text (D37, D39)
                               dashboard/theme.py      tokens, CSS + @font-face (bundled OFL fonts), Plotly layout, status badge
                               dashboard/ui.py         per-rerun DB session, empty state, evidence strip, charts, tables
                               dashboard/views/*.py    Home (Thai), Trend Explorer, Historical Analytics,
                                                       Data Sources & Quality, Product Intelligence
                               dashboard/app.py        st.navigation, sidebar, CSS injection
```
- **Thin pages.** Every number comes from `data.py`, which reuses the M2 analytics (`series_summary`, `stitch`, `overlap_evidence`, signals). Pages run no SQL.
- **Session.** The DB is opened read-only per rerun and closed in `finally`. Nothing is cached, so a running `nextrend import` or `analyze` is never blocked for long. A lock gives a plain message, not a traceback.
- **Schema mismatch.** A DB without the NexTrend tables, or with another schema version, gets an `init-db` message. A malformed registry gets a named error. Tracebacks never reach the browser (`showErrorDetails none`).
- **Intent counts.** While `product_demand_signals` is not Validated, purchase and usage labels are merged with unknown (`data.shown_mix`), so no demand share can be read or derived.
- **No data dir or empty DB.** Every page shows "No genuine data imported yet" plus the import commands, never a placeholder chart. Opening read-only creates no files.

## Feature gating (D38)
| Status | Meaning |
|---|---|
| Validated | Dated genuine-data evidence recorded in the registry |
| Experimental | Runs on genuine data; accuracy or false-positive rate not yet measured |
| Insufficient data | Downgraded by a view, e.g. a series below the statistical minimum or a keyword with one export |
| Unavailable | Not offered (demand, ranking, opportunity, revenue, sales volume, service demand, age, YouTube, TikTok) |

- `load_registry` refuses VALIDATED without evidence and a date.
- Demand-gated features (`product_demand_signals`, `purchase_intent_ranking`, `opportunity_score`) can be VALIDATED only with a recorded human-labelled, held-out evaluation: precision ≥ 0.90, ≥ 20 gold and ≥ 20 predicted positives, ≥ 3 exports.
- `revenue_prediction` and `sales_volume_estimate` must stay UNAVAILABLE.
- Views can only call `downgrade()`.
- Test results never change a status. A human edits the TOML when evidence exists.

## Data transparency (docs/architecture/design-system.md)
- **Under every chart:** source "Google Trends (manual CSV export)", the file name plus sha256 prefix (two exports can share a name), collection time (UTC; this is the import time, since the CSV carries no export timestamp), geo with its confidence (`file_header` / `user_declared`), and resolution.
- **On the chart:** a one-y-axis line chart; incomplete weeks as hollow markers excluded from statistics; robust spikes in red, named in the legend; a dotted median baseline. A "Show data table" view follows each chart.
- **Historical:** each export is a small multiple on its own axis, with the overlap window shaded. A diagnostics table follows (shared periods, ratio, CV versus the 0.25 limit). Stitched history is shown only when the method accepts the pair; refusals are explained in plain words. A toggle swaps the reference scale.
- **Product Intelligence:** restricted features are listed first with their registry badges. Allowed evidence follows: interest, spikes, search-interest status, provenance. Intent appears only as Experimental label counts and coverage, never query text, never a demand share or ranking. Keywords are listed alphabetically.

## Visual verification
Headless Microsoft Edge (Playwright, `channel="msedge"`, no browser download) on the genuine validation data, at 1440 px and 390 px. All five pages showed:
- no exceptions and no console errors;
- **no external network requests**;
- no horizontal overflow at 390 px.

The visual pass fixed:
- icon glyphs rendered as text;
- colliding spike labels;
- the Deploy button;
- the Historical default keyword;
- feature-row spacing.

Screenshots are not committed: they show the local data-dir path.

## Tests
- `tests/test_dashboard_features.py`: registry rules.
- `tests/test_dashboard_data.py`: read-only, no query text, stats, stitching, refusals.
- `tests/test_dashboard_app.py`: AppTest per page on synthetic and empty data dirs. It asserts the headings, empty states, Unavailable restrictions and alphabetical order, and that the synthetic private and plain related queries never appear in any rendered element. It also checks the launcher flags.
