"""Seed topic registry (analyst-curated) → dim_topic / topic_alias."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

from nextrend.storage.db import Database, utcnow

CATEGORIES = ("products", "services", "trends", "travel")
DEFAULT_SEED_FILE = Path(__file__).resolve().parents[3] / "config" / "seed_topics.toml"


class TaxonomyError(ValueError):
    pass


@dataclass(frozen=True)
class SeedTopic:
    id: str
    category: str
    name: str
    aliases_th: tuple[str, ...]
    aliases_en: tuple[str, ...]

    @property
    def primary_query(self) -> str:
        return (self.aliases_th or self.aliases_en)[0]


def resolve_seed_file(path: Path | None = None) -> Path:
    if path:
        return path
    local = Path.cwd() / "config" / "seed_topics.toml"
    return local if local.is_file() else DEFAULT_SEED_FILE


def load_seeds(path: Path) -> list[SeedTopic]:
    try:
        data = tomllib.loads(Path(path).read_text("utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise TaxonomyError(f"{path}: invalid TOML: {exc}") from exc
    seeds: list[SeedTopic] = []
    seen: set[str] = set()
    for i, t in enumerate(data.get("topic", []), start=1):
        tid = str(t.get("id", "")).strip()
        if not tid or not tid.isascii():
            raise TaxonomyError(f"topic #{i}: 'id' must be a non-empty ASCII string")
        if tid in seen:
            raise TaxonomyError(f"duplicate topic id {tid!r}")
        seen.add(tid)
        if t.get("category") not in CATEGORIES:
            raise TaxonomyError(f"topic {tid!r}: category must be one of {CATEGORIES}")
        th = tuple(a for a in t.get("aliases_th", []) if str(a).strip())
        en = tuple(a for a in t.get("aliases_en", []) if str(a).strip())
        if not th and not en:
            raise TaxonomyError(f"topic {tid!r}: needs at least one alias")
        seeds.append(SeedTopic(tid, t["category"], str(t.get("name", tid)), th, en))
    return seeds


def sync_seeds(db: Database, seeds: list[SeedTopic]) -> int:
    now = utcnow()
    for s in seeds:
        db.conn.execute(
            "INSERT INTO dim_topic VALUES (?, ?, ?, 'seed', ?) ON CONFLICT (topic_id) DO UPDATE SET "
            "category_id = excluded.category_id, canonical_name = excluded.canonical_name",
            [s.id, s.category, s.name, now],
        )
        rows = [(s.id, a, "th") for a in s.aliases_th] + [(s.id, a, "en") for a in s.aliases_en]
        db.conn.executemany("INSERT OR IGNORE INTO topic_alias VALUES (?, ?, ?)", rows)
    return len(seeds)
