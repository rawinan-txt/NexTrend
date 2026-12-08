"""NexTrend dashboard entry point (read-only). Run with `nextrend dashboard`."""

import streamlit as st

from nextrend.dashboard import theme

st.set_page_config(page_title="NexTrend · อันดับสิ่งที่กำลังฮิตในไทย", layout="wide")
st.markdown(theme.css(), unsafe_allow_html=True)

page = st.navigation(
    {
        "": [
            st.Page("views/ranking.py", title="อันดับเทรนด์", default=True),
            st.Page("views/home.py", title="ข่าวที่คนค้นตอนนี้"),
            st.Page("views/about.py", title="เกี่ยวกับข้อมูล"),
        ],
        "เครื่องมือขั้นสูง": [
            st.Page("views/trend_explorer.py", title="ไฟล์ Google Trends ที่นำเข้า"),
            st.Page("views/historical.py", title="ต่อข้อมูลย้อนหลังระยะยาว"),
            st.Page("views/sources.py", title="แหล่งข้อมูลและคุณภาพ"),
        ],
    }
)

with st.sidebar:
    st.markdown(
        '<div style="font-size:1.35rem;font-weight:700;color:#0F172A">NexTrend</div>'
        '<div class="nt-muted">ดูว่าคนไทยกำลังสนใจอะไร</div>',
        unsafe_allow_html=True,
    )
    st.caption("เฉพาะประเทศไทย · ข้อมูลจริง · เปิดดูบนเครื่องนี้เท่านั้น")

page.run()
