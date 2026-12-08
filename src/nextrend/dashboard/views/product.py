"""Product Intelligence: only the evidence the registry allows; demand features stay restricted."""

from html import escape

import streamlit as st

from nextrend.dashboard import data, theme, ui
from nextrend.dashboard.features import Status

RESTRICTED = (
    "product_demand_signals",
    "purchase_intent_ranking",
    "opportunity_score",
    "revenue_prediction",
    "sales_volume_estimate",
    "service_demand",
)
INTENT_CAVEAT = (
    "Rule-based labels; accuracy not yet measured on human-labelled data "
    "(Milestone 2 sign-off incomplete)"
)
_LISTS = {"top": "Top related queries", "rising": "Rising related queries"}


def render_restrictions(reg) -> None:
    st.subheader("What this page does not offer")
    rows = []
    for fid in RESTRICTED:
        f = reg[fid]
        rows.append(
            f"<div>{theme.badge(f.status)} <strong>{escape(f.title)}</strong>"
            f'<div class="nt-muted">{escape(f.summary)}</div></div>'
        )
    st.markdown(
        '<div class="nt-card">' + "".join(rows) + "</div>",
        unsafe_allow_html=True,
    )


def render_interest(db, kw: str) -> None:
    exports = [s for s in data.list_series(db) if s.keyword == kw]
    if len(exports) > 1:
        info = st.selectbox(
            "Export", exports, format_func=ui.export_label, key=f"product-export-{kw}"
        )
    else:
        info = exports[0]
    view = data.series_view(db, info.series_id)
    st.subheader("Search interest")
    fig = ui.line_chart([ui.Line(kw, view.points, 0, view.summary.spikes)], height=320)
    ui.show_chart(fig, key=f"product-chart-{info.series_id}")
    ui.evidence_strip([info])
    ui.data_table(
        ui.point_rows(view.points, view.summary.spikes), key=f"product-table-{info.series_id}"
    )

    spikes = ", ".join(d.isoformat() for d in view.summary.spikes) or "none detected"
    signal = next((r for r in data.signals(db) if r.series_id == info.series_id), None)
    st.markdown(
        f"Historical spikes in this export: {spikes}.  \n"
        f"Search-interest status: {signal.label if signal else 'not computed yet (run nextrend analyze)'}."
    )


def render_intent(db, kw: str, reg) -> None:
    st.subheader("Search intent labels")
    ui.feature_header(reg["search_intent_labels"])
    ui.note(INTENT_CAVEAT + ".")
    counts = data.intent_label_counts(db, kw, ui.ruleset_version())
    exp = data.related_export(db, kw)
    if not counts or exp is None:
        st.markdown(
            f"No labelled related-query export for {ui.md(kw)}. Import one with "
            "`uv run nextrend trends import-related relatedQueries.csv`, then run "
            "`uv run nextrend analyze`."
        )
        return
    demand_ok = reg["product_demand_signals"].status is Status.VALIDATED
    cols = st.columns(len(counts))
    for col, (kind, mix) in zip(cols, counts.items(), strict=True):
        with col:
            mix = data.shown_mix(mix, demand_validated=demand_ok)
            labelled, unknown = data.intent_coverage(mix)
            total = labelled + unknown
            st.markdown(f"**{_LISTS.get(kind, ui.plain(kind))}**")
            ui.show_chart(ui.bar_chart(mix), key=f"intent-{kind}-{exp.raw_file_id}")
            share = f"{100 * labelled / total:.0f}%" if total else "n/a"
            st.caption(
                f"Coverage: {labelled} of {total} queries carry a shown label ({share}); "
                f"{unknown} unknown"
                + ("" if demand_ok else " or carrying a restricted demand-type label")
                + "."
            )
            ui.data_table(
                [{"Label": ui.plain(k), "Queries": mix[k]} for k in sorted(mix)],
                key=f"intent-table-{kind}-{exp.raw_file_id}",
            )
    timeframe = f", timeframe {escape(exp.timeframe_label)}" if exp.timeframe_label else ""
    st.markdown(
        f'<div class="nt-evidence">Source: {ui.SOURCE_NAME}.<br>Related-query file '
        f"<code>{escape(exp.original_name)}</code> (sha256 <code>{ui.sha12(exp.raw_file_id)}"
        f"</code>), collected (UTC) {ui.utc(exp.first_seen_at)}{timeframe}. "
        "Counts only; query text is never shown.</div>",
        unsafe_allow_html=True,
    )
    if not demand_ok:
        st.caption(
            'Purchase and usage labels are merged into "Unknown or restricted label" while '
            "product demand signals are not validated, so no demand share can be read from this page."
        )


def render(settings, db) -> None:
    st.title("Product Intelligence")
    reg = ui.registry()
    render_restrictions(reg)
    db = ui.require_data(settings, db)
    kw = st.selectbox("Keyword (alphabetical)", data.keywords(db), key="product-keyword")
    render_interest(db, kw)
    render_intent(db, kw, reg)


ui.run_page(render)
