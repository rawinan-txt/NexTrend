"""Data Sources & Quality: feature registry, sources, provenance, coverage and checks."""

from datetime import UTC, datetime
from html import escape

import streamlit as st

from nextrend.dashboard import data, theme, ui

KNOWN_LIMITATIONS = (
    "Intent rules are not validated at scale: the only evaluation used 50 AI-labelled rows from "
    "one export, so the 90% product-demand precision target is untested.",
    "Person names without an honorific are often missed; such queries fall to unknown or media "
    "and are never counted as demand or shown.",
    "Thai has no word boundaries, so substring rules can over- or under-match.",
    "The trend test can over-call direction on strongly autocorrelated series; the residual "
    "false-trend rate after the effect-size gate is not measured.",
    "The spike detector can miss a spike in slow-decay series.",
    "Historical stitching has been checked on one genuine pair, which confirmed agreement but did "
    "not extend history.",
    "There is no service-demand label: service keywords show search interest only.",
    "Each export yields its own signal, so a keyword with overlapping exports shows several.",
)
_STATUS_WORDS = {
    "manual": "Live-validated (manual export)",
    "active": "Live-validated",
    "deferred": "Deferred",
    "planned": "Planned",
    "restricted": "Restricted",
}


def render_registry() -> None:
    st.subheader("Feature status")
    for f in ui.registry().values():
        when = f.evidence_date.isoformat() if f.evidence_date else "no date"
        evidence = f.evidence or "No genuine-data evidence recorded."
        st.markdown(
            f'<div class="nt-feature"><div>{theme.badge(f.status)} '
            f"<strong>{escape(f.title)}</strong></div>"
            f'<div class="nt-muted">{escape(f.summary)}<br>Evidence ({when}): '
            f"{escape(evidence)}</div></div>",
            unsafe_allow_html=True,
        )


def render_validation_report(settings) -> None:
    st.subheader("Validation results")
    path = settings.data_dir / "live-validation-report.md"
    if not path.is_file():
        st.markdown("No validation report in this data dir.")
        return
    modified = datetime.fromtimestamp(path.stat().st_mtime, UTC).strftime("%Y-%m-%d %H:%M UTC")
    with st.expander(f"live-validation-report.md (modified {modified})"):
        st.caption(
            "The latest validate-live report in this data dir, shown as plain text exactly as written "
            "(nothing in it is rendered or fetched). It reflects only that run's inputs; the feature "
            "status evidence above records the runs that set each status."
        )
        st.text(path.read_text("utf-8"))


def render_imported(settings, db) -> None:
    """Technical counts moved here from the old Overview page."""
    st.subheader("Imported data")
    o = data.overview(db)
    cols = st.columns(4)
    cols[0].metric("Timeseries files", o.n_timeseries_files)
    cols[1].metric("Related-query files", o.n_related_files)
    cols[2].metric("Tracked keywords", len(o.keywords))
    latest = o.latest_complete_date.isoformat() if o.latest_complete_date else "None yet"
    cols[3].metric("Latest complete week", latest)
    q1, q2, q3 = st.columns(3)
    q1.metric("Quality errors", o.quality.errors)
    q2.metric("Quality warnings", o.quality.warnings)
    q3.metric("Stored signals", o.n_signals)
    with st.expander("Technical details"):
        st.markdown(f"Data dir: `{settings.data_dir}`")
        st.markdown(f"Database: `{settings.database_path}` (opened read-only)")


def render(settings, db) -> None:
    st.title("Data Sources & Quality")
    render_registry()
    render_validation_report(settings)
    db = ui.require_data(settings, db)
    render_imported(settings, db)

    st.subheader("Sources")
    st.markdown(
        f"{ui.SOURCE_NAME} is the only live-validated source. YouTube is deferred and switched off."
    )
    st.dataframe(
        [
            {
                "Source": s.name,
                "Status": _STATUS_WORDS.get(s.status, ui.plain(s.status)),
                "Access": ui.plain(s.access_method),
                "Geo support": s.geo_support,
                "Notes": s.notes,
            }
            for s in data.sources(db)
        ],
        hide_index=True,
        key="sources",
    )

    st.subheader("Provenance")
    st.dataframe(
        [
            {
                "File": f.original_name,
                "Kind": ui.plain(f.kind),
                "sha256 prefix": ui.sha12(f.raw_file_id),
                "Size (bytes)": f.size_bytes,
                "First seen (UTC)": ui.utc(f.first_seen_at),
                "Run status": f.run_status,
                "Rows": f.records_inserted,
            }
            for f in data.raw_files(db)
        ],
        hide_index=True,
        key="provenance",
    )

    series = data.list_series(db)
    st.subheader("Geographic coverage")
    st.dataframe(
        [
            {
                "Keyword": s.keyword,
                "Export": ui.export_label(s),
                "Geo": s.geo_code,
                "Geo confidence": ui.geo_confidence(s.geo_confidence),
            }
            for s in series
        ],
        hide_index=True,
        key="geo",
    )

    st.subheader("Completeness")
    st.dataframe(
        [
            {
                "Keyword": s.keyword,
                "Export": ui.export_label(s),
                "Points": s.n_points,
                "Incomplete": s.n_incomplete,
                "Zero": s.n_zero,
                "Below 1": s.n_below_one,
            }
            for s in series
        ],
        hide_index=True,
        key="completeness",
    )

    st.subheader("Quality checks")
    q = data.quality(db)
    st.markdown(f"{q.errors} errors, {q.warnings} warnings, {q.info} notes.")
    if q.by_check:
        st.dataframe(
            [{"Check": ui.plain(c), "Severity": sev, "Count": n} for c, sev, n in q.by_check],
            hide_index=True,
            key="checks",
        )

    st.subheader("Known limitations")
    st.markdown("\n".join(f"- {line}" for line in KNOWN_LIMITATIONS))


ui.run_page(render)
