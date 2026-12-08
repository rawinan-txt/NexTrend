"""Shared Streamlit helpers: data session, empty state, evidence strip, status header, charts.

Thin by design: every number shown comes from `nextrend.dashboard.data`. No SQL here.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from html import escape

import duckdb
import plotly.graph_objects as go
import streamlit as st

from nextrend.analytics.series import Point
from nextrend.config.settings import ConfigError, Settings
from nextrend.dashboard import data, theme
from nextrend.dashboard.features import DEFAULT_REGISTRY, Feature, RegistryError, load_registry
from nextrend.storage.db import Database

SOURCE_NAME = "Google Trends (manual CSV export)"
INTENT_RULES = DEFAULT_REGISTRY.parent / "intent_rules.toml"
Y_TITLE = "Interest (0-100, relative within this export)"
INCOMPLETE_LABEL = "incomplete week (excluded from statistics)"
IMPORT_STEPS = (
    "uv run nextrend trends import-timeseries path/to/multiTimeline.csv\nuv run nextrend analyze"
)
_GEO_CONFIDENCE = {
    "file_header": "stated in the file header",
    "user_declared": "declared at import",
}


class StopPage(Exception):
    """Raised inside a page after an error or empty state has been shown."""


# ----------------------------------------------------------------------------- session
def load_settings() -> Settings:
    try:
        return Settings.from_env()
    except ConfigError as exc:
        st.error(f"The configuration could not be read: {exc}. Fix the value and reload the page.")
        raise StopPage from exc


@contextmanager
def session() -> Iterator[tuple[Settings, Database | None]]:
    """Open the database read-only for this rerun and always close it (no cached connections)."""
    settings = load_settings()
    try:
        db = data.open_db(settings)
    except data.SchemaError as exc:
        st.error(f"The database cannot be shown: {exc}")
        raise StopPage from exc
    except duckdb.Error as exc:
        st.error(
            f"The database at {settings.database_path} could not be opened read-only ({exc}). "
            "If a nextrend import or analyze command is running, wait for it to finish, then "
            "reload the page."
        )
        raise StopPage from exc
    try:
        yield settings, db
    finally:
        if db is not None:
            db.close()


def run_page(render) -> None:
    """Run a page body, turning StopPage into a quiet stop after its message."""
    try:
        with session() as (settings, db):
            render(settings, db)
    except StopPage:
        pass


def registry() -> dict[str, Feature]:
    try:
        return load_registry()
    except (OSError, RegistryError) as exc:
        st.error(
            f"The feature status registry could not be loaded: {exc}. "
            "Fix config/feature_status.toml and reload the page."
        )
        raise StopPage from exc


def ruleset_version() -> str:
    from nextrend.analytics.intent import load_ruleset

    try:
        return load_ruleset(INTENT_RULES).effective_version
    except Exception as exc:
        st.error(
            f"The intent ruleset could not be loaded: {exc}. Fix config/intent_rules.toml and "
            "reload the page."
        )
        raise StopPage from exc


def empty_state(settings: Settings) -> None:
    """Shown instead of any chart when there is nothing genuine to show (no local paths)."""
    st.markdown(
        '<div class="nt-card"><strong>ยังไม่มีข้อมูลคีย์เวิร์ดที่นำเข้า</strong>'
        '<div class="nt-muted">ส่วนนี้ใช้ไฟล์ที่ดาวน์โหลดจาก trends.google.com (เลือก Location = '
        "Thailand) ดาวน์โหลดไฟล์ CSV แล้วนำเข้าด้วยคำสั่งด้านล่าง ส่วนหน้า “สำรวจเทรนด์” "
        "ใช้งานได้เลยโดยไม่ต้องนำเข้าไฟล์</div></div>",
        unsafe_allow_html=True,
    )
    st.code(IMPORT_STEPS, language="bash")


def require_data(settings: Settings, db: Database | None) -> Database:
    if db is None or not data.keywords(db):
        empty_state(settings)
        raise StopPage
    return db


# ----------------------------------------------------------------------------- text helpers
def sha12(raw_file_id: str) -> str:
    return raw_file_id[:12]


def export_label(info: data.SeriesInfo) -> str:
    """Two exports can share a file name, so the sha prefix always goes with it."""
    return f"{info.original_name} ({sha12(info.raw_file_id)})"


def utc(ts: datetime | None) -> str:
    return "unknown" if ts is None else ts.strftime("%Y-%m-%d %H:%M UTC")


def fmt(value: float | None, digits: int = 3) -> str:
    return "n/a" if value is None else f"{value:.{digits}f}"


def geo_confidence(code: str) -> str:
    return _GEO_CONFIDENCE.get(code, code)


def plain(code: str) -> str:
    if code == data.WITHHELD:
        return "Unknown or restricted label"
    return code.replace("_", " ").capitalize()


_MD_SPECIAL = set("\\`*_{}[]()<>#+-.!|~$")


def md(text: str) -> str:
    """Escape a data value (keyword, file name) for st.markdown so it renders literally (review M1)."""
    return "".join("\\" + c if c in _MD_SPECIAL else c for c in str(text))


def note(text: str) -> None:
    st.markdown(f'<div class="nt-note">{escape(text)}</div>', unsafe_allow_html=True)


def note_md(text: str) -> None:
    """A highlighted note whose text is markdown with data values already passed through md()."""
    with st.container(key="nt-note-md"):
        st.markdown(text)


def feature_header(feature: Feature) -> None:
    st.markdown(
        f'<div class="nt-feature"><div>{theme.badge(feature.status)} '
        f"<strong>{escape(feature.title)}</strong></div>"
        f'<div class="nt-muted">{escape(feature.summary)}</div></div>',
        unsafe_allow_html=True,
    )


def evidence_strip(infos: Sequence[data.SeriesInfo]) -> None:
    """Provenance under every chart: source, file + sha256 prefix, collected, geo, resolution."""
    parts = []
    for i in infos:
        conf = geo_confidence(i.geo_confidence)
        parts.append(
            f"File <code>{escape(i.original_name)}</code> (sha256 <code>{sha12(i.raw_file_id)}</code>"
            f"), collected (UTC) {escape(utc(i.imported_at))}; geo {escape(i.geo_code)} "
            f"({escape(conf)}); resolution {escape(i.time_resolution)}."
        )
    st.markdown(
        f'<div class="nt-evidence">Source: {SOURCE_NAME}.<br>' + "<br>".join(parts) + "</div>",
        unsafe_allow_html=True,
    )


def data_table(rows: list[dict], key: str) -> None:
    """Accessible table view for a chart."""
    with st.expander("Show data table"):
        st.dataframe(rows, hide_index=True, key=key)


def point_rows(points: Sequence[Point], spikes: Sequence[date] = ()) -> list[dict]:
    spike_set = set(spikes)
    return [
        {
            "Period start": p.period_start.isoformat(),
            "Index": "<1" if p.below_one else ("" if p.value is None else p.value),
            "Incomplete": "yes" if p.incomplete else "no",
            "Spike": "yes" if p.period_start in spike_set else "no",
        }
        for p in points
    ]


# ----------------------------------------------------------------------------- charts
@dataclass(frozen=True)
class Line:
    name: str
    points: Sequence[Point]
    slot: int = 0  # entity slot: 0 blue solid, 1 teal dash (color follows the export)
    spikes: Sequence[date] = field(default_factory=tuple)


def _value(p: Point) -> float | None:
    """Plot position. "<1" sits at 0.5, the same stand-in the statistics use; hover shows "<1"."""
    if p.below_one:
        return 0.5
    return None if p.value is None else float(p.value)


def _shown(points: Sequence[Point]) -> list[str]:
    return ["<1" if p.below_one else str(p.value) for p in points]


def line_chart(
    lines: Sequence[Line],
    *,
    baseline: float | None = None,
    overlap: tuple[date, date] | None = None,
    height: int = 320,
    y_title: str = Y_TITLE,
) -> go.Figure:
    """One y-axis line chart. Incomplete points are hollow; spikes are red markers named in the legend."""
    t = theme.TOKENS
    fig = go.Figure()
    traces = 0
    for line in lines:
        color, dash = theme.SERIES_COLORS[line.slot], theme.SERIES_DASH[line.slot]
        done = [p for p in line.points if not p.incomplete]
        fig.add_trace(
            go.Scatter(
                x=[p.period_start for p in done],
                y=[_value(p) for p in done],
                customdata=_shown(done),
                name=line.name,
                mode="lines",
                line={"color": color, "width": 2, "dash": dash},
                hovertemplate="%{customdata}<extra>" + escape(line.name) + "</extra>",
            )
        )
        traces += 1
        partial = [p for p in line.points if p.incomplete and _value(p) is not None]
        if partial:
            fig.add_trace(
                go.Scatter(
                    x=[p.period_start for p in partial],
                    y=[_value(p) for p in partial],
                    customdata=_shown(partial),
                    name=INCOMPLETE_LABEL,
                    mode="markers",
                    marker={
                        "symbol": "circle-open",
                        "size": 10,
                        "color": color,
                        "line": {"width": 2},
                    },
                    hovertemplate="%{customdata} (incomplete week)<extra></extra>",
                )
            )
            traces += 1
        by_date = {p.period_start: p for p in done}
        spikes = [by_date[d] for d in line.spikes if d in by_date]
        if spikes:
            fig.add_trace(
                go.Scatter(
                    x=[p.period_start for p in spikes],
                    y=[_value(p) for p in spikes],
                    customdata=_shown(spikes),
                    name="spike",
                    mode="markers",  # labelled once by the legend; per-point text collided
                    marker={
                        "color": theme.SPIKE_COLOR,
                        "size": 10,
                        "line": {"color": t["surface"], "width": 2},
                    },
                    hovertemplate="%{customdata} (spike)<extra></extra>",
                )
            )
            traces += 1
    if baseline is not None and lines:
        xs = [p.period_start for line in lines for p in line.points]
        fig.add_trace(
            go.Scatter(
                x=[min(xs), max(xs)],
                y=[baseline, baseline],
                name="baseline (median)",
                mode="lines",
                line={"color": t["text_secondary"], "width": 2, "dash": "dot"},
                hovertemplate="%{y:.1f}<extra>baseline (median)</extra>",
            )
        )
        traces += 1
    if overlap is not None:
        fig.add_vrect(
            x0=overlap[0],
            x1=overlap[1],
            fillcolor=t["primary"],
            opacity=0.08,
            line_width=0,
            layer="below",
            annotation_text="overlap window",
            annotation_position="top left",
            annotation_font={"color": t["text_secondary"], "size": 12},
        )
    layout = theme.plotly_layout(height=height, showlegend=traces >= 2)
    layout["yaxis"] = {**layout["yaxis"], "title": {**layout["yaxis"]["title"], "text": y_title}}
    fig.update_layout(**layout)
    return fig


def bar_chart(counts: dict[str, int], *, height: int = 240) -> go.Figure:
    """Horizontal counts, categories in alphabetical order (never sorted by value)."""
    t = theme.TOKENS
    labels = sorted(counts)
    fig = go.Figure(
        go.Bar(
            x=[counts[k] for k in labels],
            y=[plain(k) for k in labels],
            orientation="h",
            marker={"color": theme.SERIES_COLORS[0], "cornerradius": 4},
            text=[counts[k] for k in labels],
            textposition="outside",
            textfont={"color": t["text"]},
            hovertemplate="%{y}: %{x}<extra></extra>",
        )
    )
    layout = theme.plotly_layout(height=height, showlegend=False, hovermode="closest")
    layout["yaxis"] = {**layout["yaxis"], "autorange": "reversed", "rangemode": "normal"}
    layout["xaxis"] = {
        **layout["xaxis"],
        "showspikes": False,
        "title": {**layout["xaxis"]["title"], "text": "Queries (count)"},
    }
    fig.update_layout(**layout)
    return fig


def show_chart(fig: go.Figure, key: str) -> None:
    st.plotly_chart(fig, key=key, config={"displaylogo": False})
