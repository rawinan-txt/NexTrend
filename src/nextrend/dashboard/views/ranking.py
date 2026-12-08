"""Home page: what Thai people are into right now, ranked by category (keyword basket)."""

from __future__ import annotations

from html import escape
from urllib.parse import quote

import plotly.graph_objects as go
import streamlit as st

from nextrend.analytics import opportunity as op
from nextrend.collectors import basket as bk
from nextrend.dashboard import theme, ui

STATUS_ICON = {"hot": "🔥", "rising": "🚀", "cooling": "📉", "niche": "🌱", "low_data": "·"}
STATUS_COLOR = {
    "hot": "#DC2626",
    "rising": "#2563EB",
    "cooling": "#D97706",
    "niche": "#0D9488",
    "low_data": "#94A3B8",
}
SORTS = {"มาแรงที่สุด": "momentum", "ฮิตที่สุดตอนนี้": "level", "กำลังจะเข้าฤดู": "season"}
GENDER_TH = {"all": "ทุกเพศ", "female": "ผู้หญิง", "male": "ผู้ชาย"}
ALL = "ทั้งหมด"

CSS = """
<style>
.rk-hero h1 { font-size: 2.1rem !important; margin-bottom: 0 !important; }
.rk-sub { color: #64748B; font-size: 1rem; margin: 2px 0 18px; line-height: 1.6; }
.rk-cards { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 14px;
  margin: 6px 0 18px; }
.rk-card { background: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 14px;
  padding: 16px 18px; }
.rk-card-label { color: #64748B; font-size: 0.82rem; font-weight: 500; }
.rk-card-title { font-size: 1.3rem; font-weight: 700; color: #0F172A; margin-top: 4px;
  overflow-wrap: anywhere; }
.rk-card-meta { color: #64748B; font-size: 0.82rem; margin-top: 2px; }
.rk-up { color: #059669; font-weight: 600; }
.rk-down { color: #DC2626; font-weight: 600; }
.rk-legend { display: grid; gap: 10px; }
.rk-legend div { background: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 12px;
  padding: 10px 14px; font-size: 0.88rem; line-height: 1.5; color: #334155; }
.rk-legend b { color: #0F172A; }
.rk-pill { display: inline-block; padding: 2px 10px; border-radius: 999px; font-size: 0.8rem;
  font-weight: 600; color: #FFFFFF; }
.rk-facts { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px;
  margin: 8px 0 12px; }
.rk-fact { background: #F8FAFC; border: 1px solid #E2E8F0; border-radius: 12px;
  padding: 10px 12px; }
.rk-fact span { display: block; color: #64748B; font-size: 0.78rem; }
.rk-fact b { font-size: 1.05rem; color: #0F172A; }
.rk-est { color: #92400E; background: #FFFBEB; border: 1px solid #FDE68A; border-radius: 999px;
  padding: 1px 8px; font-size: 0.72rem; margin-left: 4px; }
@media (max-width: 760px) {
  .rk-cards, .rk-facts { grid-template-columns: 1fr 1fr; }
}
</style>
"""


def pct(x: float | None) -> str:
    if x is None:
        return "-"
    arrow = "▲" if x > 0.02 else ("▼" if x < -0.02 else "■")
    return f"{arrow} {x:+.0%}"


def _meta(basket: bk.Basket) -> dict[str, op.KeywordMeta]:
    return {
        k.text: op.KeywordMeta(
            k.group_id, k.group_name, k.category, k.category_name, k.gender, k.ages
        )
        for k in basket.keywords
    }


def _read(conn) -> tuple[dict, set[str], object]:
    return bk.latest_series(conn), bk.rough_scale_keywords(conn), bk.last_fetched_at(conn)


@st.cache_data(ttl=300, show_spinner=False)
def _load(db_path: str, db_mtime: float, pub_mtime: float) -> tuple[dict, set[str], object]:
    """Series, rough-scale keywords and last fetch time.

    The local database wins when it has basket data; otherwise the published CSV snapshot in
    data/published is used (that is what the hosted dashboard on Streamlit Cloud reads).
    Cached per file version.
    """
    import duckdb

    if db_mtime:
        with duckdb.connect(db_path, read_only=True) as conn:
            local = _read(conn)
        if local[0]:
            return local
    pub = bk.published_connection(bk.PUBLISHED_DIR)
    if pub is None:
        return {}, set(), None
    with pub:
        return _read(pub)


def empty_state(n_keywords: int) -> None:
    st.markdown(
        '<div class="nt-card"><strong>ยังไม่มีข้อมูลอันดับ</strong>'
        f'<div class="nt-muted">NexTrend จัดอันดับคีย์เวิร์ด {n_keywords} คำใน '
        "<code>config/keyword_basket.toml</code> จาก Google Trends (ประเทศไทย ย้อนหลัง 5 ปี) "
        "รันคำสั่งด้านล่างหนึ่งครั้ง (ใช้เวลาราว 20 นาที เพราะต้องเว้นจังหวะไม่ให้ Google บล็อก) "
        "ถ้าหยุดกลางทาง รันซ้ำได้เลย ระบบจะทำต่อจากที่ค้าง</div></div>",
        unsafe_allow_html=True,
    )
    st.code("uv sync --extra dashboard --extra collect\nuv run nextrend basket fetch", "bash")


def highlight_cards(stats: list[op.KeywordStat]) -> None:
    usable = [s for s in stats if s.status != "low_data"]
    if not usable:
        return
    rising = op.rank(usable, "momentum")[0]
    hot = op.rank(usable, "level")[0]
    nxt = op._next_month(usable[0].last_week)
    seasonal = op.rank(usable, "season")[0]
    s_ratio = seasonal.season.get(nxt)

    def card(label: str, s: op.KeywordStat, meta: str) -> str:
        return (
            f'<div class="rk-card"><div class="rk-card-label">{label}</div>'
            f'<div class="rk-card-title">{escape(s.keyword)}</div>'
            f'<div class="rk-card-meta">{meta}</div></div>'
        )

    mom = rising.momentum or 0
    season_meta = (
        f"ปกติช่วง {op.MONTH_TH[nxt]} คนสนใจมากกว่าค่าเฉลี่ย {s_ratio - 1:+.0%}"
        if s_ratio
        else "ยังมีข้อมูลไม่ครบปี"
    )
    st.markdown(
        '<div class="rk-cards">'
        + card(
            "🚀 มาแรงที่สุด",
            rising,
            f'<span class="rk-up">{mom:+.0%}</span> เทียบ 3 เดือนก่อน · {escape(rising.meta.group_name)}',
        )
        + card(
            "🔥 ฮิตที่สุดตอนนี้", hot, f"{escape(hot.meta.category_name)} · {escape(hot.meta.group_name)}"
        )
        + card(f"📅 เดือนหน้า ({op.MONTH_TH[nxt]}) มักจะพีค", seasonal, season_meta)
        + "</div>",
        unsafe_allow_html=True,
    )


def popularity_scores(stats: list[op.KeywordStat]) -> dict[str, float]:
    """Percentile of each keyword's current level among all keywords (0 = least, 100 = most).

    A percentile, not a ratio, so one giant keyword cannot flatten every other bar.
    """
    ordered = sorted(stats, key=lambda s: s.level)
    n = len(ordered)
    if n == 1:
        return {ordered[0].keyword: 100.0}
    return {s.keyword: i / (n - 1) * 100 for i, s in enumerate(ordered)}


def ranking_table(
    rows: list[op.KeywordStat], rough: set[str], scores: dict[str, float]
) -> int | None:
    table = [
        {
            "อันดับ": i,
            "คีย์เวิร์ด": s.keyword + (" ≈" if s.keyword in rough else ""),
            "กลุ่ม": s.meta.group_name,
            "ความนิยมตอนนี้": round(scores.get(s.keyword, 0.0)),
            "52 สัปดาห์ล่าสุด": s.spark,
            "มาแรง": pct(s.momentum),
            "สถานะ": f"{STATUS_ICON[s.status]} {op.STATUS_TH[s.status]}",
            "มักพีค": op.MONTH_TH[s.peak_month] if s.peak_month else "ทั้งปี",
        }
        for i, s in enumerate(rows, 1)
    ]
    event = st.dataframe(
        table,
        hide_index=True,
        use_container_width=True,
        height=min(38 + 35 * len(table), 740),
        on_select="rerun",
        selection_mode="single-row",
        key="rank-table",
        column_config={
            "อันดับ": st.column_config.NumberColumn(width="small", format="%d"),
            "คีย์เวิร์ด": st.column_config.TextColumn(width="medium"),
            "ความนิยมตอนนี้": st.column_config.ProgressColumn(
                help="ค่าเฉลี่ย 4 สัปดาห์ล่าสุด แสดงเป็นเปอร์เซ็นไทล์เทียบทุกคีย์เวิร์ด "
                "(100 = คนค้นมากที่สุด, 50 = อยู่กลาง ๆ)",
                min_value=0,
                max_value=100,
                format="%.0f",
            ),
            "52 สัปดาห์ล่าสุด": st.column_config.LineChartColumn(width="small", y_min=0),
            "มาแรง": st.column_config.TextColumn(
                width="small", help="ค่าเฉลี่ย 4 สัปดาห์ล่าสุด เทียบกับ 12 สัปดาห์ก่อนหน้า"
            ),
            "กลุ่ม": st.column_config.TextColumn(width="medium"),
            "สถานะ": st.column_config.TextColumn(width="small"),
            "มักพีค": st.column_config.TextColumn(width="small"),
        },
    )
    sel = event.selection.rows if event and event.selection else []
    return sel[0] if sel else None


def opportunity_map(rows: list[op.KeywordStat]) -> go.Figure:
    fig = go.Figure()
    for status in ("hot", "rising", "cooling", "niche"):
        pts = [s for s in rows if s.status == status and s.momentum is not None]
        if not pts:
            continue
        fig.add_trace(
            go.Scatter(
                x=[max(s.level, 0.1) for s in pts],
                y=[max(min(s.momentum, 3), -1) * 100 for s in pts],
                mode="markers",
                name=f"{STATUS_ICON[status]} {op.STATUS_TH[status]}",
                marker={
                    "size": 11,
                    "color": STATUS_COLOR[status],
                    "opacity": 0.85,
                    "line": {"width": 1, "color": "#FFFFFF"},
                },
                text=[s.keyword for s in pts],
                customdata=[s.meta.group_name for s in pts],
                hovertemplate="<b>%{text}</b><br>%{customdata}<br>มาแรง %{y:+.0f}%<extra></extra>",
            )
        )
    fig.add_hline(y=0, line={"color": "#CBD5E1", "width": 1})
    layout = theme.plotly_layout(
        height=420,
        hovermode="closest",
        margin={"l": 56, "r": 16, "t": 16, "b": 48},
        legend={"orientation": "h", "y": -0.18},
    )
    layout["xaxis"] = {**layout["xaxis"], "type": "log", "showspikes": False,
                       "title": {"text": "ความนิยมตอนนี้ (สเกล log) →"}, "showticklabels": False}  # fmt: skip
    layout["yaxis"] = {**layout["yaxis"], "rangemode": "normal", "ticksuffix": "%",
                       "title": {"text": "มาแรงขึ้น / ลดลง"}}  # fmt: skip
    fig.update_layout(**layout)
    return fig


def detail(s: op.KeywordStat, series: list, rough: bool) -> None:
    st.subheader(f"{s.keyword}")
    color = STATUS_COLOR[s.status]
    audience = GENDER_TH[s.meta.gender] + (
        f" · อายุ {', '.join(s.meta.ages)}" if s.meta.ages else ""
    )
    st.markdown(
        f'<span class="rk-pill" style="background:{color}">{STATUS_ICON[s.status]} '
        f"{op.STATUS_TH[s.status]}</span> "
        f'<span class="nt-muted">{escape(op.STATUS_HINT[s.status])}</span>',
        unsafe_allow_html=True,
    )
    peak = op.MONTH_TH[s.peak_month] if s.peak_month else "ไม่มีฤดูกาลชัด"
    st.markdown(
        '<div class="rk-facts">'
        f'<div class="rk-fact"><span>มาแรง (vs 3 เดือนก่อน)</span><b>{pct(s.momentum)}</b></div>'
        f'<div class="rk-fact"><span>เทียบช่วงเดียวกันปีที่แล้ว</span><b>{pct(s.yoy)}</b></div>'
        f'<div class="rk-fact"><span>ช่วงที่คนสนใจมากที่สุด</span><b>{peak}</b></div>'
        f'<div class="rk-fact"><span>กลุ่มเป้าหมาย<span class="rk-est">ประมาณการ</span></span>'
        f"<b>{escape(audience)}</b></div>"
        "</div>",
        unsafe_allow_html=True,
    )
    c1, c2 = st.columns([3, 2])
    with c1:
        pts = [(w, v) for w, v, partial in series if not partial]
        fig = go.Figure(
            go.Scatter(
                x=[w for w, _ in pts],
                y=[v for _, v in pts],
                mode="lines",
                line={"color": theme.TOKENS["primary"], "width": 2},
                name=s.keyword,
                hovertemplate="%{x|%d %b %Y}: %{y:.1f}<extra></extra>",
            )
        )
        fig.update_layout(**theme.plotly_layout(height=300, showlegend=False))
        fig.update_yaxes(title_text="ดัชนีความสนใจ (anchor = 100)")
        st.markdown("**ความสนใจย้อนหลัง 5 ปี**")
        st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})
    with c2:
        st.markdown("**ฤดูกาล: แต่ละเดือนคนสนใจมาก/น้อยกว่าปกติแค่ไหน**")
        if s.season:
            months = list(range(1, 13))
            vals = [(s.season.get(m, 1.0) - 1) * 100 for m in months]
            fig2 = go.Figure(
                go.Bar(
                    x=[op.MONTH_TH[m] for m in months],
                    y=vals,
                    marker_color=[theme.TOKENS["primary"] if v >= 0 else "#CBD5E1" for v in vals],
                    hovertemplate="%{x}: %{y:+.0f}%<extra></extra>",
                )
            )
            fig2.update_layout(
                **theme.plotly_layout(height=300, showlegend=False, hovermode="closest")
            )
            fig2.update_yaxes(ticksuffix="%", rangemode="normal")
            fig2.update_xaxes(showspikes=False)
            st.plotly_chart(fig2, use_container_width=True, config={"displayModeBar": False})
        else:
            st.caption("ข้อมูลยังไม่ครบ 1 ปีเต็ม")
    q = quote(s.keyword)
    st.markdown(
        f"ดูต่อ: [Google Trends](https://trends.google.com/trends/explore?geo=TH&q={q}) · "
        f"[ค้นใน Shopee](https://shopee.co.th/search?keyword={q}) · "
        f"[ค้นใน TikTok](https://www.tiktok.com/search?q={q}) · "
        f"[ข่าวล่าสุด](https://news.google.com/search?q={q}&hl=th&gl=TH)"
    )
    if rough:
        st.caption("≈ คีย์เวิร์ดนี้มีคนค้นมากกว่า anchor หลายสิบเท่า ลำดับยังถูกต้อง แต่ตัวเลขขนาดเป็นค่าหยาบ")


def render(settings, db) -> None:
    st.markdown(CSS, unsafe_allow_html=True)
    try:
        basket = bk.load_basket()
    except bk.BasketError as exc:
        st.error(f"อ่านไฟล์ config/keyword_basket.toml ไม่ได้: {exc}")
        return
    st.markdown('<div class="rk-hero">', unsafe_allow_html=True)
    st.title("ช่วงนี้คนไทยสนใจอะไร?")
    st.markdown("</div>", unsafe_allow_html=True)

    path = settings.database_path
    pub_file = bk.PUBLISHED_DIR / "basket_interest.csv"
    series, rough, fetched = _load(
        str(path),
        path.stat().st_mtime if path.is_file() else 0.0,
        pub_file.stat().st_mtime if pub_file.is_file() else 0.0,
    )
    meta = _meta(basket)
    stats = [s for s in op.compute_stats(series, meta) if s.keyword in meta]
    updated = f"{fetched:%d/%m/%Y}" if fetched else "-"
    last_week = max((s.last_week for s in stats if s.last_week), default=None)
    st.markdown(
        f'<div class="rk-sub">อันดับความสนใจจากการค้นหา Google ในประเทศไทย ของสินค้า บริการ '
        f"และกิจกรรม {len(stats)} อย่าง · ข้อมูลถึงสัปดาห์ "
        f"{last_week:%d/%m/%Y} · ดึงล่าสุด {updated}</div>"
        if last_week
        else '<div class="rk-sub">อันดับความสนใจจากการค้นหา Google ในประเทศไทย</div>',
        unsafe_allow_html=True,
    )
    if not stats:
        empty_state(len(basket.keywords))
        return

    cats = [ALL, *basket.categories.values()]
    cat = st.pills("หมวด", cats, default=ALL, key="rk-cat") or ALL
    f1, f2 = st.columns([1, 1], vertical_alignment="bottom")
    with f1:
        sort_label = (
            st.segmented_control("เรียงตาม", list(SORTS), default="มาแรงที่สุด", key="rk-sort")
            or "มาแรงที่สุด"
        )
    with f2, st.popover("กรองตามกลุ่มเป้าหมาย (ประมาณการ)", use_container_width=True):
        gender = st.selectbox("เพศ", ["ทุกเพศ", "ผู้หญิง", "ผู้ชาย"], key="rk-gender")
        ages = st.multiselect("ช่วงอายุ", list(bk.AGE_BANDS), key="rk-ages")
        st.caption(
            "Google ไม่เปิดเผยเพศ/อายุของคนค้นหา กลุ่มเป้าหมายนี้ผู้จัดทำประเมินจากลักษณะสินค้า "
            "(แก้ได้ใน config/keyword_basket.toml) ใช้เพื่อช่วยกรอง ไม่ใช่ข้อมูลวัดจริง"
        )

    rows = stats
    if cat != ALL:
        rows = [s for s in rows if s.meta.category_name == cat]
    if gender != "ทุกเพศ":
        want = "female" if gender == "ผู้หญิง" else "male"
        rows = [s for s in rows if s.meta.gender in (want, "all")]
    if ages:
        rows = [s for s in rows if set(ages) & set(s.meta.ages) or not s.meta.ages]
    rows = op.rank(rows, SORTS[sort_label])
    if not rows:
        st.info("ไม่มีคีย์เวิร์ดที่ตรงกับตัวกรองนี้")
        return

    highlight_cards(rows)

    show_all = st.toggle(f"แสดงทั้งหมด {len(rows)} อันดับ", value=False, key="rk-all")
    shown = rows if show_all else rows[:15]
    st.markdown(f"#### อันดับ{'' if cat == ALL else ' ' + cat} · เรียงตาม{sort_label}")
    picked = ranking_table(shown, rough, popularity_scores(stats))
    st.caption("คลิกแถวเพื่อดูรายละเอียด · ≈ = ขนาดเป็นค่าหยาบ (ดูวิธีคำนวณด้านล่าง)")

    target = shown[picked] if picked is not None else shown[0]
    with st.container(border=True):
        detail(target, series.get(target.keyword, []), target.keyword in rough)

    st.markdown("#### แผนที่โอกาส: จะฉวยกระแส หรือสวนกระแส?")
    m1, m2 = st.columns([3, 2])
    with m1:
        st.plotly_chart(opportunity_map(rows), use_container_width=True,
                        config={"displayModeBar": False})  # fmt: skip
    with m2:
        st.markdown(
            '<div class="rk-legend">'
            "<div><b>🚀 กำลังมา</b> (ซ้ายบน) ยังเล็กแต่โตเร็ว: เข้าก่อนคนอื่น ฉวยกระแสได้คุ้มที่สุด</div>"
            "<div><b>🔥 ฮิตอยู่</b> (ขวา) ตลาดใหญ่ ขายง่ายแต่คู่แข่งเยอะ ต้องมีจุดต่าง</div>"
            "<div><b>📉 เริ่มซา</b> (ขวาล่าง) เคยฮิตแต่ความสนใจลดลง ระวังสต็อกค้าง</div>"
            "<div><b>🌱 ตลาดเงียบ</b> (ซ้ายล่าง) คนสนใจน้อยและนิ่ง เหมาะกับคนอยากสวนกระแส/ทำตลาดเฉพาะกลุ่ม</div>"
            "</div>",
            unsafe_allow_html=True,
        )

    with st.expander("วิธีคำนวณและข้อจำกัด"):
        st.markdown(
            f"""
- **แหล่งข้อมูล:** Google Trends ประเทศไทย ย้อนหลัง 5 ปี รายสัปดาห์ ของคีย์เวิร์ด {len(basket.keywords)} คำ
  ที่กำหนดไว้ใน `config/keyword_basket.toml` (เพิ่ม/ลบได้)
- **ทำให้เทียบกันได้:** Google เทียบได้ทีละ 5 คำ ทุกชุดจึงใส่คำว่า **“{basket.anchor}”** ไว้เป็นตัวเทียบ (anchor)
  แล้วแปลงทุกคำเป็นดัชนีที่ 100 = ความสนใจเฉลี่ยต่อสัปดาห์ของ anchor
- **ความนิยมตอนนี้** = ค่าเฉลี่ย 4 สัปดาห์ล่าสุดที่ครบสัปดาห์ · **มาแรง** = เทียบกับ 12 สัปดาห์ก่อนหน้า
- **สถานะ:** แบ่งที่ค่ากลาง (median) ของความนิยม และที่โมเมนตัม -10% / +15%
- **ฤดูกาล:** เฉลี่ยว่าแต่ละเดือนสูง/ต่ำกว่าค่าเฉลี่ยทั้งปีแค่ไหน ใช้เฉพาะปีที่มีข้อมูลครบ 12 เดือน
- **ข้อจำกัด:** เป็นความสนใจในการค้นหา ไม่ใช่ยอดขาย · คำที่มีหลายความหมายอาจมีการค้นที่ไม่เกี่ยวกับการซื้อปนอยู่
  · ข้อมูลดึงผ่านไลบรารี pytrends (ไม่เป็นทางการ) · เพศ/อายุเป็นค่าประมาณของผู้จัดทำ
"""
        )


ui.run_page(render)
