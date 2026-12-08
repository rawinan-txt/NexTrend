"""About the data (Thai, plain language): what NexTrend shows, where it comes from, its limits."""

import streamlit as st

from nextrend.dashboard import trending_view as tv
from nextrend.dashboard import ui


def render(settings, db) -> None:
    st.title("เกี่ยวกับข้อมูล")
    st.markdown(
        '<div class="nt-subtitle">NexTrend ช่วยให้เห็นว่าคนไทยกำลังค้นหาอะไรมากผิดปกติในช่วงนี้ '
        "โดยใช้ข้อมูลจริงจาก Google Trends เท่านั้น</div>",
        unsafe_allow_html=True,
    )
    status = tv.has_trending(db)
    if status and status.last_success:
        st.markdown(
            f"อัปเดตล่าสุด {tv.ago(status.last_success)} ({tv.bangkok(status.last_success)}) · "
            f"บันทึกรายการไว้แล้ว {status.n_snapshots} ครั้ง"
        )

    st.subheader("ข้อมูลมาจากไหน")
    st.markdown(
        "- **รายการที่กำลังฮิต** มาจาก *Google Trends Trending Now* ของประเทศไทย ผ่านฟีด RSS "
        "ทางการของ Google (ฟรี ไม่ต้องสมัคร) Google ปรับรายการประมาณทุก 10 นาที ครั้งละราว 10 หัวข้อ\n"
        "- **แนวโน้มย้อนหลัง** มาจากไฟล์ที่ดาวน์โหลดจากเว็บไซต์ Google Trends (เลือกประเทศไทย) "
        "แล้วนำเข้าสู่ NexTrend"
    )

    st.subheader("ตัวเลขหมายถึงอะไร")
    st.markdown(
        "- **“ค้นหาประมาณ 5,000+ ครั้ง”** คือช่วงตัวเลขที่ Google ให้มา ไม่ใช่จำนวนจริง\n"
        "- **ลำดับของหัวข้อ** เป็นลำดับที่ Google ส่งมา Google ไม่ได้บอกว่าเป็นอันดับความนิยม "
        "NexTrend จึงไม่ใส่เลขอันดับ\n"
        "- **กราฟแนวโน้มย้อนหลัง** เป็นค่าความสนใจ 0-100 เทียบภายในไฟล์เดียวกัน ไม่ใช่จำนวนการค้นหา\n"
        "- **ไม่ใช่ยอดขาย:** การค้นหามากไม่ได้แปลว่าขายดี"
    )

    st.subheader("หมวดหมู่จัดอย่างไร")
    st.markdown(
        "NexTrend จัดหมวด (สินค้า บริการ ท่องเที่ยว กระแสทั่วไป) อัตโนมัติจากคำในหัวข้อ "
        "ถ้าไม่มั่นใจจะไม่เดา หัวข้อนั้นจะอยู่ใน “ยังไม่จัดหมวด” บางช่วงจึงอาจไม่มีหัวข้อในบางหมวด"
    )

    st.subheader("สิ่งที่ยังไม่มี")
    st.markdown(
        "- **อายุและเพศของผู้ค้นหา:** Google Trends ไม่เผยแพร่ข้อมูลนี้ NexTrend จึงไม่มีตัวกรอง"
        "อายุหรือเพศ และจะไม่ประมาณค่าเอง จนกว่าจะมีแหล่งข้อมูลจริง\n"
        "- **แพลตฟอร์มอื่น** (TikTok, Shopee, Facebook ฯลฯ): ยังไม่มีช่องทางที่ใช้ได้ฟรีและถูกต้อง\n"
        "- **สินค้าขายดีหรือยอดขาย:** ไม่มีข้อมูลยอดขาย"
    )

    st.subheader("ความเป็นส่วนตัว")
    st.markdown(
        "หัวข้อที่ดูเหมือนชื่อบุคคล (เช่น มีคำนำหน้าชื่อ) จะถูกซ่อน NexTrend ทำงานบนเครื่องของคุณ "
        "และไม่ส่งข้อมูลการใช้งานไปที่ใด"
    )
    st.page_link("views/sources.py", label="รายละเอียดเชิงเทคนิค: แหล่งข้อมูลและคุณภาพ (ภาษาอังกฤษ)")


ui.run_page(render)
