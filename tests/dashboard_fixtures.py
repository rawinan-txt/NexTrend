"""Synthetic (clearly marked) data for dashboard tests. Never real data."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

from nextrend.analytics.intent import load_ruleset
from nextrend.analytics.signals import analyze_all
from nextrend.config.settings import Settings
from nextrend.ingestion.google_trends import import_related_queries, import_timeseries
from nextrend.storage.db import Database

MARK = "# NEXTREND-SYNTHETIC-FIXTURE (not real data)\n"
KW = "ครีมกันแดด"
KW2 = "มัทฉะ"
PRIVATE_QUERY = "คุณสมมติ ครีมกันแดด"  # person-pattern query: must never reach the UI
PLAIN_QUERY = "ครีมกันแดด ราคา"
RULES = Path(__file__).resolve().parents[1] / "config" / "intent_rules.toml"


def _timeline(path: Path, kw: str, start: date, values: list[int]) -> Path:
    lines = [MARK, "Category: All categories\n", "\n", f"Week,{kw}: (Thailand)\n"]
    lines += [f"{start + timedelta(weeks=i)},{v}\n" for i, v in enumerate(values)]
    path.write_text("".join(lines), encoding="utf-8")
    return path


def build(tmp_path: Path) -> Settings:
    """A validation-like data dir with two overlapping exports of KW and one export of KW2."""
    data = tmp_path / "data"
    settings = Settings(data_dir=data, youtube_api_key=None)
    src = tmp_path / "src"
    src.mkdir()
    base = [20 + (i % 5) * 3 for i in range(30)]
    a = _timeline(src / "synthetic_a.csv", KW, date(2025, 1, 5), base)
    # second export: weeks 10..39 at exactly twice the scale (overlap = 20 weeks)
    b_vals = [2 * v for v in base[10:]] + [2 * (20 + (i % 5) * 3) for i in range(10)]
    b = _timeline(src / "synthetic_b.csv", KW, date(2025, 1, 5) + timedelta(weeks=10), b_vals)
    c = _timeline(
        src / "synthetic_c.csv", KW2, date(2025, 1, 5), [5] * 6
    )  # too short: insufficient
    rel = src / "synthetic_rel.csv"
    rel.write_text(
        MARK
        + "Category: All categories\n"
        + f'"{KW}: (1/5/25 - 7/27/25, Thailand)"\n\nTOP\n'
        + f"{PLAIN_QUERY},100\n{PRIVATE_QUERY},40\n\nRISING\n{PRIVATE_QUERY},Breakout\n",
        encoding="utf-8",
    )
    with Database(settings.database_path) as db:
        db.init_schema()
        for f in (a, b, c):
            assert import_timeseries(db, settings, f, allow_synthetic=True).status == "succeeded"
        assert import_related_queries(db, settings, rel, allow_synthetic=True).status == "succeeded"
        analyze_all(db, load_ruleset(RULES))
    return settings
