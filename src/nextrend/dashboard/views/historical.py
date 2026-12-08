"""Historical Analytics: overlapping exports of one keyword, and stitching where it is justified."""

import streamlit as st

from nextrend.dashboard import data, ui
from nextrend.dashboard.features import Status, downgrade

METHOD = "overlap-median-ratio v1"
NEED = (
    "Stitching needs a second export of the same keyword that overlaps the first by at least 8 "
    "periods, with the same geo and resolution."
)


def refusal_text(pv: data.PairView) -> str:
    ev = pv.evidence
    if pv.reason == "insufficient_overlap":
        used = ev.n_ratios if ev else 0
        need = ev.min_overlap if ev else 8
        return (
            f"Not stitched: the exports share only {used} usable periods, and at least {need} "
            "are needed to put them on one scale. Export a range that overlaps the other export "
            f"by at least {need} periods, then import it."
        )
    if pv.reason == "inconsistent_ratio":
        cv = ui.fmt(ev.cv) if ev else "n/a"
        return (
            f"Not stitched: the ratio between the exports varies too much across the overlap "
            f"(coefficient of variation {cv}, limit {ui.fmt(ev.max_cv, 2) if ev else '0.25'}), "
            "so one scale factor would distort the history."
        )
    if pv.reason == "resolution_mismatch":
        return "Not stitched: the exports use different time resolutions (for example weekly and daily)."
    if pv.reason == "metadata_mismatch":
        return "Not stitched: the exports differ in keyword, geo, resolution or search property."
    return f"Not stitched: {ui.plain(pv.reason or 'unknown reason')}."


def diagnostics(ev) -> list[dict]:
    period = f"{ev.first} to {ev.last}" if ev.first else "none"
    return [
        {"Measure": "Shared periods", "Value": str(ev.n_shared_dates)},
        {"Measure": "Used for the ratio", "Value": str(ev.n_ratios)},
        {"Measure": "Skipped: incomplete", "Value": str(ev.n_skipped_incomplete)},
        {"Measure": "Skipped: zero or missing", "Value": str(ev.n_skipped_zero_or_missing)},
        {"Measure": "First and last shared period", "Value": period},
        {"Measure": "Median ratio (reference / other)", "Value": ui.fmt(ev.ratio, 4)},
        {
            "Measure": "Ratio min and max",
            "Value": f"{ui.fmt(ev.ratio_min, 4)} to {ui.fmt(ev.ratio_max, 4)}",
        },
        {
            "Measure": "Ratio CV versus limit",
            "Value": f"{ui.fmt(ev.cv, 4)} (limit {ui.fmt(ev.max_cv, 2)})",
        },
        {"Measure": "Minimum overlap", "Value": str(ev.min_overlap)},
    ]


def render_pair(db, i: int, pair: data.PairView) -> None:
    first, second = pair.a, pair.b  # first-imported is entity slot 0 (blue), always
    slot = {first.series_id: 0, second.series_id: 1}
    st.subheader(f"{ui.md(ui.export_label(first))} and {ui.md(ui.export_label(second))}")
    key = f"hist-swap-{first.series_id}-{second.series_id}"
    swap = st.toggle(f"Use {ui.md(ui.export_label(second))} as the reference scale", key=key)
    pv = data.stitch_pair(db, second.series_id, first.series_id) if swap else pair
    st.markdown(f"Reference scale: {ui.md(ui.export_label(pv.a))}")

    ev = pv.evidence
    overlap = (ev.first, ev.last) if ev and ev.first and ev.last else None
    cols = st.columns(2)
    for col, info in zip(cols, (pv.a, pv.b), strict=True):
        with col:
            view = data.series_view(db, info.series_id)
            st.markdown(f"**{ui.md(ui.export_label(info))}**")
            fig = ui.line_chart(
                [ui.Line(info.keyword, view.points, slot[info.series_id])],
                overlap=overlap,
                height=280,
            )
            ui.show_chart(fig, key=f"hist-{i}-{info.series_id}-{swap}")
            ui.evidence_strip([info])
            ui.data_table(ui.point_rows(view.points), key=f"hist-table-{i}-{info.series_id}-{swap}")
    ui.note(
        "Each export is scaled 0-100 on its own peak; values are comparable only after rescaling."
    )

    st.markdown("**Overlap diagnostics**")
    if ev is not None:
        st.table(diagnostics(ev), hide_index=True)
    if pv.status == "stitched":
        st.markdown(f"**Stitched history on {ui.md(ui.export_label(pv.a))}'s scale ({METHOD})**")
        fig = ui.line_chart(
            [ui.Line(f"{pv.a.keyword} (stitched)", pv.points, 0)],
            height=320,
            y_title=f"Interest on {pv.a.original_name}'s scale",
        )
        ui.show_chart(fig, key=f"hist-stitched-{i}-{swap}")
        ui.evidence_strip([pv.a, pv.b])
        ui.data_table(ui.point_rows(pv.points), key=f"hist-stitched-table-{i}-{swap}")
    else:
        ui.note(refusal_text(pv))


def render(settings, db) -> None:
    st.title("Historical Analytics")
    db = ui.require_data(settings, db)
    feature = ui.registry()["historical_stitching"]
    kws = data.keywords(db)  # alphabetical, never ranked
    # open on the first keyword that has an overlapping pair, so the method is visible by default
    first = next((i for i, k in enumerate(kws) if data.history_view(db, k)), 0)
    kw = st.selectbox("Keyword", kws, index=first, key="hist-keyword")
    pairs = data.history_view(db, kw)
    if not pairs:
        ui.feature_header(
            downgrade(
                feature,
                Status.INSUFFICIENT_DATA,
                f"No overlapping pair of exports of {kw} is imported",
            )
        )
        st.subheader("Not enough exports to compare")
        ui.note(NEED)
        return
    ui.feature_header(feature)
    st.caption(NEED)
    for i, pair in enumerate(pairs):
        render_pair(db, i, pair)


ui.run_page(render)
