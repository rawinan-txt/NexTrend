"""Rule-based category candidates for discovered topics (products / services / trends / travel).

Every matching category is a candidate; no match means ``unknown``. Candidates are unvalidated and
are never treated as purchase demand. Named people are flagged by the existing generic intent rules
(``named_entity_news``), with no name dictionary (D29), so the UI can keep them out of view.
"""

from __future__ import annotations

import hashlib
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

from nextrend.analytics.intent import Ruleset, classify
from nextrend.config.settings import ConfigError

CATEGORIES = ("products", "services", "trends", "travel")
UNKNOWN = "unknown"
DEFAULT_TAXONOMY = Path(__file__).resolve().parents[3] / "config" / "category_taxonomy.toml"
PERSON_RULES = frozenset({"person_honorific", "person_who_is"})


@dataclass(frozen=True)
class CategoryRule:
    rule_id: str
    category: str
    pattern: re.Pattern[str]
    weak: bool = False  # weak evidence (e.g. a place name): applies only if no other rule matched


@dataclass(frozen=True)
class Taxonomy:
    version: str
    rules: tuple[CategoryRule, ...]
    content_hash: str = ""

    @property
    def effective_version(self) -> str:
        return f"{self.version}+{self.content_hash}" if self.content_hash else self.version


def load_taxonomy(path: Path = DEFAULT_TAXONOMY) -> Taxonomy:
    try:
        raw = Path(path).read_bytes()
        data = tomllib.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"cannot read category taxonomy {path}: {exc}") from exc
    version = data.get("version")
    if not isinstance(version, str) or not version:
        raise ConfigError(f"{path}: missing string 'version'")
    rules, seen = [], set()
    for i, r in enumerate(data.get("rules", [])):
        try:
            rid, cat, pat = str(r["rule_id"]), str(r["category"]), str(r["pattern"])
            compiled = re.compile(pat)
            weak = r.get("weak", False)
        except (KeyError, TypeError, re.error) as exc:
            raise ConfigError(f"{path}: rule #{i} is malformed: {exc}") from exc
        if cat not in CATEGORIES:
            raise ConfigError(f"{path}: rule {rid!r} has unknown category {cat!r}")
        if not isinstance(weak, bool):
            raise ConfigError(f"{path}: rule {rid!r} has a non-boolean 'weak'")
        if rid in seen:
            raise ConfigError(f"{path}: duplicate rule_id {rid!r}")
        seen.add(rid)
        rules.append(CategoryRule(rid, cat, compiled, weak))
    return Taxonomy(version, tuple(rules), hashlib.sha256(raw).hexdigest()[:8])


@dataclass(frozen=True)
class TopicClass:
    categories: tuple[str, ...]  # candidates in CATEGORIES order, or ("unknown",)
    rule_ids: tuple[str, ...]
    person_flag: bool  # generic person pattern matched: keep out of view (D29)


def classify_topic(
    title_norm: str, taxonomy: Taxonomy, intent: Ruleset | None = None, *, title: str | None = None
) -> TopicClass:
    """`title` (as published) lets space-delimited rules match; it is lowercased, spaces kept."""
    forms = [title_norm] + ([f" {title.lower()} "] if title else [])
    hits = [r for r in taxonomy.rules if any(r.pattern.search(f) for f in forms)]
    if any(not r.weak for r in hits):  # a place name next to a team or lottery is not travel
        hits = [r for r in hits if not r.weak]
    cats = tuple(c for c in CATEGORIES if any(r.category == c for r in hits)) or (UNKNOWN,)
    person = False
    if intent is not None:
        label = classify(title_norm, intent)
        person = label.rule_id in PERSON_RULES
    return TopicClass(cats, tuple(r.rule_id for r in hits), person)
