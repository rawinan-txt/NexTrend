"""Shared view logic for live trending topics (Thai home page).

Classification, the person-pattern privacy filter (D29, D43), Thai labels and time helpers live
here so every view shows exactly the same topics.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from html import escape

import streamlit as st

from nextrend.analytics.category import UNKNOWN, classify_topic, load_taxonomy
from nextrend.analytics.intent import load_ruleset
from nextrend.config.settings import ConfigError
from nextrend.dashboard import data, ui
from nextrend.storage.db import Database, utcnow

ICT = timezone(timedelta(hours=7), "ICT")  # Thailand has no daylight saving time
CATEGORY_LABELS = {
    "products": "สินค้า",
    "services": "บริการ",
    "trends": "กระแสทั่วไป",
    "travel": "ท่องเที่ยว",
    UNKNOWN: "ยังไม่จัดหมวด",
}
SOURCE = "Google Trends (Trending Now ประเทศไทย)"
_MONTHS = ("ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.", "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.",
           "พ.ย.", "ธ.ค.")  # fmt: skip


def bangkok(ts: datetime | None) -> str:
    """Thai date and time, Buddhist-era year: `8 ธ.ค. 2569 เวลา 00:26 น.`"""
    if ts is None:
        return ""
    t = ts.replace(tzinfo=UTC).astimezone(ICT)
    return f"{t.day} {_MONTHS[t.month - 1]} {t.year + 543} เวลา {t:%H:%M} น."


def clock(ts: datetime | None) -> str:
    """Short Thai time for cards: `20:40 น.` today, otherwise with the date."""
    if ts is None:
        return ""
    t = ts.replace(tzinfo=UTC).astimezone(ICT)
    if t.date() == utcnow().replace(tzinfo=UTC).astimezone(ICT).date():
        return f"{t:%H:%M} น."
    return f"{t.day} {_MONTHS[t.month - 1]} {t:%H:%M} น."


def ago(ts: datetime) -> str:
    minutes = int((utcnow() - ts).total_seconds() // 60)
    if minutes < 1:
        return "เมื่อสักครู่"
    if minutes < 60:
        return f"{minutes} นาทีที่แล้ว"
    hours = minutes // 60
    return f"{hours} ชั่วโมงที่แล้ว" if hours < 48 else f"{hours // 24} วันที่แล้ว"


def searches(t) -> str:
    """Google's approximate bucket in Thai, e.g. `ค้นหา 5,000+ ครั้ง`. Never an exact count."""
    if t.traffic_floor is not None:
        return f"ค้นหาประมาณ {t.traffic_floor:,}+ ครั้ง"
    return f"ค้นหาประมาณ {t.approx_traffic} ครั้ง" if t.approx_traffic else "ไม่ระบุจำนวนการค้นหา"


def classifiers():
    try:
        return load_taxonomy(), load_ruleset(ui.INTENT_RULES)
    except ConfigError as exc:
        st.error(f"โหลดกฎการจัดหมวดไม่ได้: {exc}")
        raise ui.StopPage from exc


@dataclass(frozen=True)
class Visible:
    topics: list[tuple[data.TrendingTopic, tuple[str, ...]]]  # (topic, category candidates)
    hidden_people: int


def visible_topics(db: Database, since: datetime | None = None) -> Visible:
    """Topics with their category candidates, minus person-pattern matches (never shown)."""
    tax, intent = classifiers()
    shown, hidden = [], 0
    for t in data.trending_topics(db, since):
        c = classify_topic(t.title_norm, tax, intent, title=t.title)
        if c.person_flag:
            hidden += 1
        else:
            shown.append((t, c.categories))
    return Visible(shown, hidden)


AUDIENCES = {"all": "ทุกคน"}  # add age/gender segments here only from a genuine segmented source
LEADERBOARD_SIZE = 20


@dataclass(frozen=True)
class Entry:
    topic: data.TrendingTopic  # latest observation in the window
    cats: tuple[str, ...]
    peak: data.TrendingPeak  # highest bucket in the window (the ranking value)


@dataclass(frozen=True)
class Board:
    entries: list[Entry]  # every visible topic in the window (person-pattern topics removed)
    hidden_people: int

    def ranked(self, category: str | None):
        """(ranked, unranked) for one category (None = all), by peak bucket lower bound."""
        from nextrend.analytics.ranking import competition_rank

        pool = [e for e in self.entries if category is None or category in e.cats]
        return competition_rank(pool, lambda e: e.peak.peak_floor, lambda e: e.topic.title_norm)

    def count(self, category: str | None) -> int:
        return sum(category is None or category in e.cats for e in self.entries)


def leaderboard(db: Database, since: datetime | None = None) -> Board:
    vis = visible_topics(db, since)
    peaks = data.trending_peaks(db, since)
    entries = [Entry(t, c, peaks[t.title_norm]) for t, c in vis.topics if t.title_norm in peaks]
    return Board(entries, vis.hidden_people)


def category_text(cats: tuple[str, ...]) -> str:
    return " · ".join(CATEGORY_LABELS[c] for c in cats)


def topic_card(t: data.TrendingTopic, cats: tuple[str, ...]) -> None:
    """One topic as a card; every feed value is escaped. No position number (not a rank)."""
    started = f"เริ่มฮิต {escape(clock(t.started_at))}" if t.started_at else ""
    older = "" if t.in_latest else '<span class="nt-topic-old">เคยติดเทรนด์</span>'
    st.markdown(
        f'<div class="nt-card nt-topic"><div class="nt-topic-title">{escape(t.title)}</div>'
        f'<div class="nt-topic-meta">{escape(searches(t))}</div>'
        f'<div class="nt-topic-meta">{started}</div>'
        '<div class="nt-topic-source">ที่มา: Google Trends</div>'
        f'<div><span class="nt-topic-cat">{escape(category_text(cats))}</span>{older}</div></div>',
        unsafe_allow_html=True,
    )


def has_trending(db: Database | None) -> data.TrendingStatus | None:
    if db is None:
        return None
    status = data.trending_status(db)
    return status if status.n_snapshots else None
