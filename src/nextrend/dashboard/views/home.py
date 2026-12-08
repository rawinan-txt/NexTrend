"""Home (Thai): อันดับสิ่งที่กำลังฮิตในไทย, a leaderboard of Google Trends Trending Now (D49).

Rank = Google's approximate search bucket (its lower bound): the bucket in the newest snapshot
for "ล่าสุด", the highest bucket reported inside the window for longer periods. Snapshots are
never summed; equal buckets share a rank; feed position is not used. The dashboard stays
read-only (D37): Refresh runs `nextrend trending fetch` as a separate process (D42).
"""

from __future__ import annotations

import subprocess
import sys
from datetime import UTC, timedelta
from html import escape
from urllib.parse import quote

import duckdb
import plotly.graph_objects as go
import streamlit as st

from nextrend.analytics.category import UNKNOWN
from nextrend.dashboard import data, theme, ui
from nextrend.dashboard import trending_view as tv
from nextrend.dashboard.trending_view import ICT, SOURCE, ago, bangkok
from nextrend.storage.db import utcnow

TITLE = "อันดับสิ่งที่กำลังฮิตในไทย"
MIN_INTERVAL = timedelta(minutes=10)
PERIODS = {
    "ล่าสุด": None,
    "24 ชั่วโมง": timedelta(hours=24),
    "7 วัน": timedelta(days=7),
    "30 วัน": timedelta(days=30),
}
MONTH_NEEDS = timedelta(days=28)  # the 30-day view needs stored snapshots spanning 4 weeks
TABS = {"all": "ทุกหมวด", "products": "สินค้า", "services": "บริการ", "trends": "กระแสทั่วไป",
        "travel": "ท่องเที่ยว"}  # fmt: skip
FEW = 10
_REFRESH_TEXT = {
    0: ("success", "ดึงรายการล่าสุดจาก Google Trends แล้ว"),
    3: ("info", "เพิ่งอัปเดตไปไม่ถึง 10 นาที (Google ปรับรายการประมาณทุก 10 นาที) ลองใหม่ภายหลัง"),
}


# ----------------------------------------------------------------------------- callbacks
def refresh() -> None:
    """Button callback: runs before the page body, so no read-only connection is open here."""
    cmd = [sys.executable, "-m", "nextrend.cli.main", "trending", "fetch"]
    try:
        out = subprocess.run(  # noqa: S603 - fixed argv, no shell
            cmd, capture_output=True, text=True, encoding="utf-8", timeout=90, check=False
        )
        lines = (out.stdout or out.stderr).strip().splitlines()
        detail = lines[-1] if lines else f"exit code {out.returncode}"
        kind, text = _REFRESH_TEXT.get(out.returncode, ("error", f"อัปเดตไม่สำเร็จ ({detail})"))
    except subprocess.TimeoutExpired:
        kind, text = "error", "อัปเดตไม่สำเร็จ: ใช้เวลานานเกิน 90 วินาที"
    st.session_state["trending_refresh"] = (kind, text)


def choose_tab(key: str) -> None:
    st.session_state["lb-cat"] = key


def open_topic(title_norm: str, rank: int, tied: bool) -> None:
    st.session_state["topic"] = (title_norm, rank, tied)


# ----------------------------------------------------------------------------- pieces
def basis(period: str) -> str:
    if PERIODS[period] is None:
        return "จำนวนการค้นหาโดยประมาณ ในรายการล่าสุดของ Google"
    return f"จำนวนการค้นหาโดยประมาณสูงสุดที่ Google รายงาน ในช่วง {period} ที่ผ่านมา"


def update_line(status: data.TrendingStatus | None) -> None:
    wait = None
    if status and status.last_attempt and utcnow() - status.last_attempt < MIN_INTERVAL:
        wait = MIN_INTERVAL - (utcnow() - status.last_attempt)
    left, right = st.columns([4, 1], vertical_alignment="center")
    with left:
        when = (
            f"อัปเดตล่าสุด <strong>{ago(status.last_success)}</strong> "
            f"({escape(bangkok(status.last_success))})"
            if status and status.last_success
            else "ยังไม่เคยอัปเดต"
        )
        st.markdown(
            f'<div class="nt-status">ข้อมูลจาก <strong>{escape(SOURCE)}</strong> · {when}</div>',
            unsafe_allow_html=True,
        )
    with right:
        label = (
            "อัปเดตตอนนี้" if wait is None else f"อัปเดตได้ใน {int(wait.total_seconds() // 60) + 1} นาที"
        )
        st.button(
            label, on_click=refresh, disabled=wait is not None, key="refresh",
            use_container_width=True,
            help="ดึงรายการล่าสุดของไทยจาก Google Trends ได้สูงสุดทุก 10 นาที",
        )  # fmt: skip
    msg = st.session_state.pop("trending_refresh", None)
    if msg:
        getattr(st, msg[0])(msg[1])
    if status and status.last_attempt_status == "failed":
        st.warning("การอัปเดตครั้งล่าสุดไม่สำเร็จ กำลังแสดงรายการล่าสุดที่ดึงได้ (ไม่มีข้อมูลถูกลบ)")


def periods_available(db) -> list[str]:
    span = data.trending_span(db)
    long_enough = span is not None and span[1] - span[0] >= MONTH_NEEDS
    return [p for p in PERIODS if p != "30 วัน" or long_enough]


def row(r, period: str, i: int) -> None:
    e = r.item
    t = e.topic
    cat = escape(tv.category_text(e.cats))
    if PERIODS[period] is None:
        when = f"เริ่มฮิต {escape(tv.clock(t.started_at))}" if t.started_at else "ในรายการล่าสุด"
    else:
        when = f"พบในช่วงนี้ {e.peak.n_in_window} ครั้ง · ล่าสุด {escape(tv.clock(t.last_seen))}"
    tie = '<div class="nt-tie">เท่ากัน</div>' if r.tied else ""
    left, right = st.columns([7, 1], vertical_alignment="center")
    with left:
        st.markdown(
            f'<div class="nt-row"><div class="nt-rank">{r.rank}{tie}</div>'
            f'<div class="nt-row-main"><div class="nt-row-title">{escape(t.title)}</div>'
            f'<div class="nt-row-meta"><span class="nt-topic-cat">{cat}</span> {when} · '
            "ที่มา: Google Trends</div></div>"
            f'<div class="nt-row-metric">{r.value:,}+<span>ครั้ง (โดยประมาณ)</span></div></div>',
            unsafe_allow_html=True,
        )
    with right:
        st.button(
            "รายละเอียด", key=f"open-{i}", on_click=open_topic,
            args=(t.title_norm, r.rank, r.tied), use_container_width=True,
        )  # fmt: skip


def coverage(board: tv.Board, tab: str, n: int, period: str) -> None:
    others = [k for k in TABS if k != tab and board.count(None if k == "all" else k)]
    name = TABS[tab]
    head = f"ยังไม่มีหัวข้อหมวด{name}ในช่วงนี้" if n == 0 else f"หมวด{name}มีเพียง {n} หัวข้อในช่วงนี้"
    st.markdown(
        f'<div class="nt-card nt-empty"><strong>{escape(head)}</strong><div class="nt-muted">'
        "Google ส่งรายการเทรนด์ของไทยมาครั้งละประมาณ 10 หัวข้อ และ NexTrend จัดหมวดเฉพาะหัวข้อที่"
        "มั่นใจ จึงไม่เติมอันดับให้ครบ"
        + (" ลองเลือกช่วง 7 วันเพื่อดูหัวข้อมากขึ้น" if period != "7 วัน" and n < FEW else "")
        + "</div></div>",
        unsafe_allow_html=True,
    )
    if others:
        cols = st.columns(len(others))
        for col, k in zip(cols, others, strict=True):
            with col:
                st.button(
                    f"ดู{TABS[k]} ({board.count(None if k == 'all' else k)})", key=f"goto-{k}",
                    on_click=choose_tab, args=(k,), use_container_width=True,
                )  # fmt: skip


@st.dialog("รายละเอียดอันดับ", width="large")
def detail(db, e: tv.Entry, rank: int, tied: bool, period: str) -> None:
    t = e.topic
    st.markdown(f"### อันดับ {rank}{' (เท่ากัน)' if tied else ''}: {ui.md(t.title)}")
    obs = data.topic_observations(db, t.title_norm)
    latest_bucket = f"{t.traffic_floor:,}+ ครั้ง" if t.traffic_floor is not None else "ไม่ระบุ"
    st.markdown(
        f"**จัดอันดับจาก:** {basis(period)} = **{e.peak.peak_floor:,}+ ครั้ง** "
        f"(รายงานเมื่อ {bangkok(e.peak.peak_at)})  \n"
        f"**ที่มา:** {SOURCE}  \n"
        f"**ค่าล่าสุดที่ Google ระบุ:** {latest_bucket} (เป็นช่วงตัวเลข ไม่ใช่จำนวนจริง)  \n"
        f"**เริ่มฮิตเมื่อ:** {bangkok(t.started_at) if t.started_at else 'Google ไม่ได้ระบุ'}  \n"
        f"**พบครั้งแรก / ล่าสุด:** {bangkok(obs[0].fetched_at) if obs else '-'} / "
        f"{bangkok(obs[-1].fetched_at) if obs else '-'} (รวม {len(obs)} ครั้งที่บันทึกไว้)  \n"
        f"**หมวดหมู่:** {tv.category_text(e.cats)} (จัดอัตโนมัติจากคำในหัวข้อ อาจคลาดเคลื่อน"
        + ("; ไม่ตรงกฎข้อใด" if e.cats == (UNKNOWN,) else "")
        + ")"
    )
    st.markdown("แหล่งข้อมูลไม่ได้บอกว่าทำไมหัวข้อนี้ถึงฮิต ดูข่าวที่เกี่ยวข้องได้จากลิงก์ด้านล่าง")
    news_url = f"https://news.google.com/search?q={quote(t.title)}&hl=th&gl=TH&ceid=TH:th"
    trends_url = f"https://trends.google.com/trends/explore?geo=TH&q={quote(t.title)}"
    st.markdown(
        f'<a href="{escape(news_url)}" target="_blank" rel="noopener noreferrer">ข่าวใน Google News'
        f'</a> · <a href="{escape(trends_url)}" target="_blank" rel="noopener noreferrer">ความสนใจ'
        "ย้อนหลังใน Google Trends</a>",
        unsafe_allow_html=True,
    )
    if len(obs) >= 2 and any(o.traffic_floor is not None for o in obs):
        fig = go.Figure(
            go.Scatter(
                x=[o.fetched_at.replace(tzinfo=UTC).astimezone(ICT) for o in obs],
                y=[o.traffic_floor for o in obs],
                customdata=[escape(o.approx_traffic or "") for o in obs],
                mode="lines+markers",
                line={"color": theme.SERIES_COLORS[0], "width": 2, "shape": "hv"},
                marker={"size": 8},
                hovertemplate="ค้นหาประมาณ %{customdata} ครั้ง<extra></extra>",
            )
        )
        layout = theme.plotly_layout(height=220, showlegend=False)
        layout["yaxis"] = {**layout["yaxis"], "title": {"text": "การค้นหาโดยประมาณ"}}
        fig.update_layout(**layout)
        ui.show_chart(fig, key=f"trend-obs-{t.title_norm}")
    with st.expander("ทุกครั้งที่บันทึกไว้ และข้อจำกัด"):
        st.markdown(
            "- อันดับเทียบเฉพาะหัวข้อในรายการเทรนด์ของ Google ช่วงเดียวกัน ไม่ใช่ความนิยมทั้งประเทศ"
            "หรือยอดขาย\n- ไม่มีข้อมูลอายุหรือเพศของผู้ค้นหา"
        )
        ui.data_table(
            [
                {"บันทึกเมื่อ": bangkok(o.fetched_at), "ค่าที่ Google ระบุ": o.approx_traffic or "",
                 "ลำดับในฟีด (ไม่ใช้จัดอันดับ)": o.position}
                for o in obs
            ],
            key=f"trend-obs-table-{t.title_norm}",
        )  # fmt: skip


def method(period: str, board: tv.Board, unranked: int) -> None:
    with st.expander("วิธีจัดอันดับ"):
        st.markdown(
            f"- **ตัวชี้วัด:** {basis(period)} โดยใช้ตัวเลขขั้นต่ำของช่วงที่ Google ให้มา "
            "(เช่น “5,000+” = 5,000)\n"
            "- **ช่วงหลายครั้ง:** แต่ละหัวข้อใช้ค่าสูงสุดที่เคยพบในช่วงนั้น ไม่นำแต่ละครั้งมาบวกกัน\n"
            "- **อันดับเท่ากัน:** หัวข้อที่อยู่ในช่วงตัวเลขเดียวกันได้อันดับเดียวกัน (เช่น 1, 1, 3) "
            "ลำดับภายในกลุ่มเรียงตามชื่อ\n"
            "- **ไม่ใช้ลำดับในฟีดของ Google** ในการจัดอันดับ\n"
            "- **ขอบเขต:** เทียบเฉพาะหัวข้อในรายการเทรนด์ของ Google ประเทศไทย ไม่ใช่ความนิยมทั้งประเทศ"
            "หรือยอดขาย\n"
            f"- **กลุ่มผู้ค้นหา:** {tv.AUDIENCES['all']} (ยังไม่มีข้อมูลอายุหรือเพศจากแหล่งข้อมูลจริง)"
            + (f"\n- ไม่จัดอันดับ {unranked} หัวข้อ เพราะ Google ไม่ได้ระบุตัวเลข" if unranked else "")
            + (
                f"\n- ซ่อน {board.hidden_people} หัวข้อที่ดูเหมือนชื่อบุคคล (ตามรูปแบบคำนำหน้าชื่อ)"
                if board.hidden_people
                else ""
            )
        )


# ----------------------------------------------------------------------------- page
def intro() -> None:
    st.title(TITLE)
    st.markdown(
        '<div class="nt-subtitle">จัดอันดับคำค้นหาที่กำลังมาแรงในไทย ตามจำนวนการค้นหาโดยประมาณจาก '
        "Google Trends</div>",
        unsafe_allow_html=True,
    )


def render(settings, db) -> None:
    status = tv.has_trending(db)  # open_db guarantees schema v4, so the tables exist
    intro()
    if status is None:
        st.markdown(
            '<div class="nt-card nt-empty"><strong>ยังไม่มีข้อมูลเทรนด์</strong><div class="nt-muted">'
            "กด “อัปเดตตอนนี้” เพื่อดึงคำค้นหาที่คนไทยกำลังสนใจจาก Google Trends</div></div>",
            unsafe_allow_html=True,
        )
        update_line(None)
        return

    periods = periods_available(db)
    if st.session_state.get("lb-period") not in periods:
        st.session_state["lb-period"] = "ล่าสุด"
    period = st.session_state["lb-period"]
    delta = PERIODS[period]
    board = tv.leaderboard(db, None if delta is None else utcnow() - delta)
    counts = {k: board.count(None if k == "all" else k) for k in TABS}
    if st.session_state.get("lb-cat") not in TABS:
        st.session_state["lb-cat"] = "all"

    st.segmented_control(
        "หมวดหมู่", list(TABS), format_func=lambda k: f"{TABS[k]} ({counts[k]})",
        key="lb-cat", label_visibility="collapsed",
    )  # fmt: skip
    tab = st.session_state["lb-cat"]
    c1, c2 = st.columns([3, 2], vertical_alignment="center")
    with c1:
        st.segmented_control("ช่วงเวลา", periods, key="lb-period", label_visibility="collapsed")
    with c2:
        st.markdown(
            f'<div class="nt-basis">จัดอันดับตาม: {escape(basis(period))}</div>',
            unsafe_allow_html=True,
        )
    update_line(status)

    ranked, unranked = board.ranked(None if tab == "all" else tab)
    n = len(ranked)
    st.subheader(
        f"{TABS[tab]} · {period}" + (f" · {min(n, tv.LEADERBOARD_SIZE)} อันดับ" if n else "")
    )
    if tab != "all" and n < FEW:
        coverage(board, tab, n, period)
    for i, r in enumerate(ranked[: tv.LEADERBOARD_SIZE]):
        row(r, period, i)
    if n > tv.LEADERBOARD_SIZE:
        st.caption(f"แสดง {tv.LEADERBOARD_SIZE} อันดับแรกจากทั้งหมด {n} หัวข้อ")
    if n:
        st.caption(
            "ตัวเลขเป็นช่วงประมาณที่ Google ให้มา (ไม่ใช่จำนวนจริง) · อันดับเทียบเฉพาะหัวข้อในรายการเทรนด์"
            "ของ Google ไม่ใช่ความนิยมทั้งประเทศหรือยอดขาย"
        )

    pick = st.session_state.pop("topic", None)  # opens once; closing the dialog clears it
    if pick:
        entry = next((e for e in board.entries if e.topic.title_norm == pick[0]), None)
        if entry:
            detail(db, entry, pick[1], pick[2], period)
    method(period, board, len(unranked))
    with st.expander("ข้อมูลดิบ"):
        ui.data_table(
            [
                {"อันดับ": r.rank, "หัวข้อ": r.item.topic.title, "ค่าที่ใช้จัดอันดับ": r.value,
                 "ค่าที่ Google ระบุ": r.item.peak.peak_traffic or "",
                 "รายงานเมื่อ": bangkok(r.item.peak.peak_at),
                 "หมวดหมู่": tv.category_text(r.item.cats),
                 "ลำดับในฟีด (ไม่ใช้)": r.item.topic.position}
                for r in ranked
            ],
            key="leaderboard-table",
        )  # fmt: skip
        st.caption(f"บันทึกรายการจาก Google ไว้แล้ว {status.n_snapshots} ครั้ง")
    st.page_link("views/about.py", label="ข้อมูลนี้มาจากไหน และมีข้อจำกัดอะไรบ้าง")


def page(render_fn) -> None:
    """Like ui.run_page, but the page still offers Refresh when the database is missing or old."""
    try:
        settings = ui.load_settings()
        try:
            db = data.open_db(settings)
        except data.SchemaError as exc:
            intro()
            if exc.version is not None and exc.version < data.SCHEMA_VERSION:
                st.info(
                    f"ฐานข้อมูลเป็นเวอร์ชันเก่า (schema v{exc.version}) กด “อัปเดตตอนนี้” "
                    "ระบบจะปรับฐานข้อมูลให้เป็นเวอร์ชันล่าสุดโดยข้อมูลเดิมยังอยู่ครบ"
                )
                update_line(None)
            else:  # a newer schema or a file without NexTrend tables: never write into it
                st.error(f"ไม่สามารถแสดงฐานข้อมูลนี้ได้: {exc}")
            return
        except duckdb.Error as exc:  # e.g. a refresh or import holds the write lock
            intro()
            st.warning(f"ฐานข้อมูลกำลังถูกใช้งาน (กำลังอัปเดตหรือนำเข้าข้อมูล) รอสักครู่แล้วโหลดหน้าใหม่ ({exc})")
            return
        try:
            render_fn(settings, db)
        finally:
            if db is not None:
                db.close()
    except ui.StopPage:
        pass


page(render)
