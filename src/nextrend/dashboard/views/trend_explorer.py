"""แนวโน้มย้อนหลัง (Trend Explorer): one export of one keyword, plain Thai first.

The baseline, spikes and trend test stay available in an expert expander.
"""

import streamlit as st

from nextrend.dashboard import data, ui
from nextrend.dashboard.features import Status, downgrade

_DIRECTION = {
    "rising": "Rising",
    "falling": "Falling",
    "flat": "No clear trend",
    "unknown": "Not tested",
}
_STATUS = {"ok": "Enough usable data", "insufficient_evidence": "Insufficient data"}
_REASONS = {
    "too_few_points": "fewer than 12 usable points",
    "mostly_zero": "at least half of the points are zero or below 1",
    "no_variation": "the values do not vary",
}
_PLAIN = {
    "rising": "ความสนใจมีแนวโน้ม **เพิ่มขึ้น** ในช่วงที่เลือก",
    "falling": "ความสนใจมีแนวโน้ม **ลดลง** ในช่วงที่เลือก",
    "flat": "ความสนใจ **ไม่มีแนวโน้มขึ้นหรือลงชัดเจน** ในช่วงที่เลือก",
}


def stats_rows(s) -> list[dict]:
    reasons = "; ".join(_REASONS.get(r, ui.plain(r)) for r in s.reasons) or "none"
    return [
        {"Measure": "Direction", "Value": _DIRECTION.get(s.direction, ui.plain(s.direction))},
        {"Measure": "p-value (autocorrelation-corrected)", "Value": ui.fmt(s.p_value, 4)},
        {
            "Measure": "Theil-Sen slope (index points per period)",
            "Value": ui.fmt(s.slope_per_period),
        },
        {"Measure": "Usable points", "Value": str(s.n_points)},
        {"Measure": "Robust spread (1.4826 x MAD)", "Value": ui.fmt(s.robust_spread, 2)},
        {"Measure": "Baseline (median)", "Value": ui.fmt(s.baseline, 1)},
        {"Measure": "Status", "Value": _STATUS.get(s.status, ui.plain(s.status))},
        {"Measure": "Reasons", "Value": reasons},
    ]


def plain_summary(s, kw: str) -> str:
    """One plain-Thai sentence; the experimental trend test is labelled as such."""
    if s.status == "insufficient_evidence" or s.direction not in _PLAIN:
        return f"ข้อมูลของ “{ui.md(kw)}” ในช่วงนี้ยังมีไม่พอจะบอกแนวโน้มได้"
    text = _PLAIN[s.direction]
    if s.spikes:
        text += f" และมีช่วงที่ความสนใจพุ่งสูงผิดปกติ {len(s.spikes)} ครั้ง (จุดสีแดงในกราฟ)"
    return text + " (ผลวิเคราะห์ทดลอง)"


def render(settings, db) -> None:
    st.title("แนวโน้มย้อนหลัง")
    st.markdown(
        '<div class="nt-subtitle">ดูว่าความสนใจในคีย์เวิร์ดที่นำเข้ามาเปลี่ยนไปอย่างไรตามเวลา '
        "(ค่า 0-100 จาก Google Trends เทียบภายในไฟล์เดียวกัน ไม่ใช่จำนวนการค้นหา)</div>",
        unsafe_allow_html=True,
    )
    db = ui.require_data(settings, db)
    reg = ui.registry()

    c1, c2 = st.columns(2)
    with c1:
        kw = st.selectbox("คีย์เวิร์ด", data.keywords(db), key="trend-keyword")
        exports = [s for s in data.list_series(db) if s.keyword == kw]
        info = exports[0]
        if len(exports) > 1:
            info = st.selectbox(
                "ไฟล์ข้อมูล", exports, format_func=ui.export_label, key=f"trend-export-{kw}"
            )
    options = data.period_options(info)
    with c2:
        label = st.selectbox(
            "ช่วงเวลา", [label for label, _ in options], key=f"trend-period-{info.series_id}"
        )
    start = dict(options)[label]
    view = data.series_view(db, info.series_id, start=start)
    s = view.summary

    st.subheader(f"ความสนใจใน “{ui.md(kw)}”")
    ui.note_md(plain_summary(s, kw))
    fig = ui.line_chart([ui.Line(kw, view.points, 0, s.spikes)], baseline=s.baseline, height=360)
    ui.show_chart(fig, key=f"trend-chart-{info.series_id}")
    st.caption(
        "เส้นประคือระดับปกติ (ค่ากลาง) · ค่าสูงขึ้นแปลว่าคนสนใจมากขึ้นเมื่อเทียบกับช่วงอื่นในไฟล์นี้ ไม่ได้แปลว่าขายดี"
    )

    with st.expander("รายละเอียดสำหรับผู้เชี่ยวชาญ"):
        ui.feature_header(reg["interest_over_time"])
        ui.evidence_strip([info])
        ui.data_table(ui.point_rows(view.points, s.spikes), key=f"trend-table-{info.series_id}")
        st.markdown("#### Trend statistics")
        feature = reg["trend_statistics"]
        if s.status == "insufficient_evidence":
            feature = downgrade(
                feature, Status.INSUFFICIENT_DATA, "This period does not have enough usable data"
            )
        ui.feature_header(feature)
        st.table(stats_rows(s), hide_index=True)
        st.caption(
            f"Computed on the selected period ({label.lower()}); incomplete "
            f"{data.unit_name(info)}s excluded. Google Trends values are relative (0-100 within "
            "this export), not search volume. A change in interest is not evidence of sales."
        )


ui.run_page(render)
