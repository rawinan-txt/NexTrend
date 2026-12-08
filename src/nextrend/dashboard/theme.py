"""Design tokens (docs/architecture/design-system.md), CSS and the Plotly template.

No external requests: fonts are bundled (SIL OFL) and served by Streamlit static serving (D40).
"""

from __future__ import annotations

from html import escape

from nextrend.dashboard.features import Status

TOKENS = {
    "primary": "#2563EB",
    "primary_dark": "#1D4ED8",
    "teal": "#0D9488",
    "background": "#F8FAFC",
    "surface": "#FFFFFF",
    "text": "#0F172A",
    "text_secondary": "#64748B",
    "border": "#E2E8F0",
}
# Categorical order is fixed (dataviz): series 1 blue, series 2 teal. Validated with the dataviz
# palette script (light surface): all checks pass; tritan dE 6.4 -> second series also gets a dash
# pattern and a direct label (secondary encoding).
SERIES_COLORS = (TOKENS["primary"], TOKENS["teal"])
SERIES_DASH = ("solid", "dash")
# Reference status palette (dataviz): always paired with an icon and a text label.
STATUS_STYLE = {
    Status.VALIDATED: ("#0aac23", "✓"),  # check mark
    Status.EXPERIMENTAL: ("#fbb315", "△"),  # triangle
    Status.INSUFFICIENT_DATA: ("#f18a59", "○"),  # circle
    Status.UNAVAILABLE: ("#94A3B8", "⊘"),  # circled slash
}
SPIKE_COLOR = "#dc3c3d"  # critical status red: marks spikes, always with a text label

FONT_STACK = "'Inter', 'IBM Plex Sans Thai', system-ui, -apple-system, 'Segoe UI', sans-serif"

_FACES = [("Inter", "inter-latin", "U+0000-00FF,U+0131,U+0152-0153,U+2000-206F,U+20AC,U+2122")]
_FACES.append(("IBM Plex Sans Thai", "plex-thai-thai", "U+0E01-0E5B,U+200C-200D,U+25CC"))


def _font_faces() -> str:
    out = []
    for family, stem, urange in _FACES:
        for w in (400, 500, 600, 700):
            out.append(
                f"@font-face{{font-family:'{family}';font-style:normal;font-weight:{w};"
                f"font-display:swap;src:url('app/static/fonts/{stem}-{w}.woff2') format('woff2');"
                f"unicode-range:{urange};}}"
            )
    return "\n".join(out)


def css() -> str:
    t = TOKENS
    return f"""
<style>
{_font_faces()}
html, body, [class*="st-"], .stMarkdown, .stDataFrame, button, input, select, textarea {{
  font-family: {FONT_STACK};
}}
/* keep Streamlit's icon font: the global font override above must not reach icon glyphs */
[data-testid="stIconMaterial"], .material-symbols-rounded, span[class*="material-symbols"] {{
  font-family: 'Material Symbols Rounded' !important; }}
[data-testid="stMainBlockContainer"] {{ padding-top: 2.25rem; }}
.stApp {{ background: {t["background"]}; color: {t["text"]}; }}
section[data-testid="stSidebar"] {{ width: 248px !important; background: {t["surface"]};
  border-right: 1px solid {t["border"]}; }}
h1, h2, h3 {{ color: {t["text"]}; letter-spacing: -0.01em; }}
h1 {{ font-weight: 700; font-size: 1.75rem; }}
h2 {{ font-weight: 600; font-size: 1.25rem; }}
h3 {{ font-weight: 600; font-size: 1.05rem; }}
.nt-muted {{ color: {t["text_secondary"]}; font-size: 0.875rem; line-height: 1.5; }}
.nt-card {{ background: {t["surface"]}; border: 1px solid {t["border"]}; border-radius: 14px;
  padding: 20px 22px; }}
.nt-stat-value {{ font-size: 1.75rem; font-weight: 600; color: {t["text"]};
  font-variant-numeric: tabular-nums; line-height: 1.2; }}
.nt-stat-label {{ color: {t["text_secondary"]}; font-size: 0.85rem; margin-top: 4px; }}
.nt-badge {{ display: inline-flex; align-items: center; gap: 6px; padding: 2px 10px;
  border-radius: 999px; border: 1px solid {t["border"]}; background: {t["surface"]};
  color: {t["text"]}; font-size: 0.8rem; font-weight: 500; white-space: nowrap; }}
.nt-feature {{ margin-bottom: 14px; }}
.nt-topic {{ margin-bottom: 14px; min-height: 132px; }}
.nt-topic-title {{ font-size: 1.05rem; font-weight: 600; color: {t["text"]}; line-height: 1.35;
  margin-bottom: 6px; overflow-wrap: anywhere; }}
.nt-topic-meta {{ color: {t["text_secondary"]}; font-size: 0.85rem; line-height: 1.5;
  font-variant-numeric: tabular-nums; }}
.nt-topic-cat {{ display: inline-block; margin-top: 8px; padding: 1px 10px; border-radius: 999px;
  background: #EFF6FF; color: {t["primary_dark"]}; font-size: 0.78rem; font-weight: 500; }}
.nt-topic-old {{ display: inline-block; margin: 8px 0 0 6px; padding: 1px 10px; border-radius: 999px;
  background: {t["background"]}; color: {t["text_secondary"]}; font-size: 0.78rem; }}
.nt-subtitle {{ color: {t["text_secondary"]}; font-size: 1.05rem; line-height: 1.6;
  margin: -6px 0 18px; }}
[class*="st-key-q-"] button {{ min-height: 64px; border-radius: 14px; font-weight: 600;
  font-size: 0.98rem; white-space: normal; line-height: 1.35; }}
[class*="st-key-q-"] button p, [class*="st-key-q-"] button div {{ white-space: normal !important;
  overflow: visible !important; text-overflow: clip !important; }}
[class*="st-key-q-"] button[kind="secondary"] {{ background: {t["surface"]};
  border: 1px solid {t["border"]}; color: {t["text"]}; }}
[class*="st-key-q-"] button[kind="secondary"]:hover {{ border-color: {t["primary"]};
  color: {t["primary"]}; }}
.nt-q-count {{ color: {t["text_secondary"]}; font-size: 0.8rem; text-align: center;
  margin: -6px 0 10px; }}
.nt-topic-source {{ color: {t["text_secondary"]}; font-size: 0.75rem; margin-top: 2px; }}
.nt-empty {{ margin: 6px 0 12px; }}
.nt-row {{ display: flex; align-items: center; gap: 16px; background: {t["surface"]};
  border: 1px solid {t["border"]}; border-radius: 14px; padding: 12px 18px; }}
.nt-rank {{ flex: 0 0 52px; text-align: center; font-size: 1.9rem; font-weight: 700;
  color: {t["primary"]}; font-variant-numeric: tabular-nums; line-height: 1; }}
.nt-tie {{ font-size: 0.68rem; font-weight: 500; color: {t["text_secondary"]}; margin-top: 4px; }}
.nt-row-main {{ flex: 1 1 auto; min-width: 0; }}
.nt-row-title {{ font-size: 1.05rem; font-weight: 600; color: {t["text"]}; line-height: 1.35;
  overflow-wrap: anywhere; }}
.nt-row-meta {{ color: {t["text_secondary"]}; font-size: 0.8rem; margin-top: 4px; line-height: 1.7; }}
.nt-row-meta .nt-topic-cat {{ margin: 0 4px 0 0; }}
.nt-row-metric {{ flex: 0 0 auto; text-align: right; font-size: 1.15rem; font-weight: 700;
  color: {t["text"]}; font-variant-numeric: tabular-nums; }}
.nt-row-metric span {{ display: block; font-size: 0.72rem; font-weight: 400;
  color: {t["text_secondary"]}; }}
.nt-basis {{ color: {t["text_secondary"]}; font-size: 0.82rem; line-height: 1.5; }}
.st-key-nt-note-md {{ border-left: 3px solid {t["primary"]}; background: {t["surface"]};
  padding: 10px 14px; border-radius: 0 10px 10px 0; }}
[class*="st-key-open-"] {{ margin-top: -8px; margin-bottom: 14px; }}
.nt-status {{ color: {t["text_secondary"]}; font-size: 0.9rem; line-height: 1.6; }}
.nt-status strong {{ color: {t["text"]}; }}
@media (max-width: 640px) {{
  .stApp h1 {{ font-size: 1.6rem !important; line-height: 1.25 !important; }}
  .nt-status {{ margin-bottom: 8px; }}
  .nt-row {{ gap: 10px; padding: 10px 12px; }}
  .nt-rank {{ flex-basis: 36px; font-size: 1.5rem; }}
  .nt-row-metric {{ font-size: 0.95rem; }}
  [class*="st-key-open-"] {{ margin-top: -10px; }}
  .st-key-questions [data-testid="stHorizontalBlock"] {{ flex-wrap: wrap !important;
    gap: 8px !important; }}
  .st-key-questions [data-testid="stColumn"] {{ min-width: calc(50% - 4px) !important;
    flex: 1 1 calc(50% - 4px) !important; width: calc(50% - 4px) !important; }}
  [class*="st-key-q-"] button {{ min-height: 72px; font-size: 0.9rem; padding: 6px 8px; }}
  .nt-topic {{ min-height: 0; padding: 14px 16px; margin-bottom: 10px; }}
  [data-testid="stMainBlockContainer"] {{ padding-left: 1rem; padding-right: 1rem; }}
}}
.nt-unavailable {{ border: 1px dashed {t["border"]}; background: {t["surface"]}; border-radius: 14px;
  padding: 18px 22px; color: {t["text_secondary"]}; }}
.nt-unavailable strong {{ color: {t["text"]}; }}
.nt-badge .nt-dot {{ font-weight: 700; }}
.nt-evidence {{ border-top: 1px solid {t["border"]}; margin-top: 4px; padding-top: 8px;
  color: {t["text_secondary"]}; font-size: 0.8rem; line-height: 1.6; }}
.nt-evidence code {{ background: {t["background"]}; color: {t["text"]}; padding: 1px 5px;
  border-radius: 4px; font-size: 0.78rem; }}
.nt-note {{ border-left: 3px solid {t["primary"]}; background: {t["surface"]}; padding: 10px 14px;
  border-radius: 0 10px 10px 0; color: {t["text"]}; font-size: 0.9rem; }}
:focus-visible {{ outline: 2px solid {t["primary"]}; outline-offset: 2px; }}
@media (prefers-reduced-motion: reduce) {{ * {{ transition: none !important;
  animation: none !important; }} }}
</style>
"""


def badge(status: Status) -> str:
    """Status pill: colored icon plus text label (never color alone)."""
    color, icon = STATUS_STYLE[status]
    return (
        f'<span class="nt-badge" title="{escape(status.description)}">'
        f'<span class="nt-dot" style="color:{color}" aria-hidden="true">{icon}</span>'
        f"{escape(status.label)}</span>"
    )


def plotly_layout(**overrides) -> dict:
    """Recessive grid, one y-axis, unified hover (crosshair finds the x), bundled fonts."""
    t = TOKENS
    axis = {
        "gridcolor": t["border"],
        "linecolor": t["border"],
        "zeroline": False,
        "tickfont": {"color": t["text_secondary"], "size": 12},
        "title": {"font": {"color": t["text_secondary"], "size": 12}},
    }
    layout = {
        "paper_bgcolor": t["surface"],
        "plot_bgcolor": t["surface"],
        "font": {"family": FONT_STACK, "color": t["text"], "size": 13},
        "margin": {"l": 48, "r": 24, "t": 24, "b": 40},
        "hovermode": "x unified",
        "hoverlabel": {
            "bgcolor": t["surface"],
            "bordercolor": t["border"],
            "font": {"color": t["text"]},
        },
        "xaxis": {
            **axis,
            "showspikes": True,
            "spikemode": "across",
            "spikethickness": 1,
            "spikecolor": t["text_secondary"],
            "spikedash": "solid",
        },
        "yaxis": {**axis, "rangemode": "tozero"},
        "legend": {"orientation": "h", "y": -0.2, "font": {"color": t["text"]}},
        "colorway": list(SERIES_COLORS),
    }
    layout.update(overrides)
    return layout
