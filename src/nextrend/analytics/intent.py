"""Rule-based search-intent classification over normalised query text."""

from __future__ import annotations

import hashlib
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

from nextrend.config.settings import ConfigError

INTENT_LABELS = (
    "product_purchase",
    "product_usage",
    "information",
    "media_entertainment",
    "named_entity_news",
    "brand_or_venue",
    "local_service",
    "unknown",
)
# D27: information is NOT demand.
DEMAND_LABELS = frozenset({"product_purchase", "product_usage"})


@dataclass(frozen=True)
class Rule:
    rule_id: str
    label: str
    pattern: str
    priority: int


@dataclass(frozen=True)
class Ruleset:
    version: str
    rules: tuple[Rule, ...]
    content_hash: str = ""  # first 8 hex of sha256(rules file bytes); "" for hand-built rulesets

    @property
    def effective_version(self) -> str:
        """Key for stored labels/signals: ``<version>+<hash8>``, so a content edit that forgot to
        bump ``version`` still relabels. Use this (never ``version``) wherever rows are keyed."""
        return f"{self.version}+{self.content_hash}" if self.content_hash else self.version


@dataclass(frozen=True)
class IntentLabel:
    label: str
    rule_id: str | None
    confidence: str  # "rule" or "default"


# Compiled patterns cached per Rule (Rule is frozen and hashable).
_COMPILED: dict[Rule, re.Pattern[str]] = {}


def _compile(rule: Rule) -> re.Pattern[str]:
    pat = _COMPILED.get(rule)
    if pat is None:
        pat = _COMPILED[rule] = re.compile(rule.pattern)
    return pat


def load_ruleset(path: Path) -> Ruleset:
    try:
        raw_bytes = Path(path).read_bytes()
        data = tomllib.loads(raw_bytes.decode("utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"cannot read intent rules {path}: {exc}") from exc
    version = data.get("version")
    if not isinstance(version, str) or not version:
        raise ConfigError(f"{path}: missing string 'version'")
    rules: list[Rule] = []
    seen: set[str] = set()
    for i, raw in enumerate(data.get("rules", [])):
        try:
            rule = Rule(
                rule_id=str(raw["rule_id"]),
                label=str(raw["label"]),
                pattern=str(raw["pattern"]),
                priority=int(raw["priority"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ConfigError(f"{path}: rule #{i} is malformed: {exc!r}") from exc
        if rule.label not in INTENT_LABELS:
            raise ConfigError(f"{path}: rule {rule.rule_id!r} has unknown label {rule.label!r}")
        if rule.rule_id in seen:
            raise ConfigError(f"{path}: duplicate rule_id {rule.rule_id!r}")
        seen.add(rule.rule_id)
        try:
            re.compile(rule.pattern)
        except re.error as exc:
            raise ConfigError(f"{path}: rule {rule.rule_id!r} has invalid regex: {exc}") from exc
        rules.append(rule)
    rules.sort(key=lambda r: (r.priority, r.rule_id))
    return Ruleset(
        version=version,
        rules=tuple(rules),
        content_hash=hashlib.sha256(raw_bytes).hexdigest()[:8],
    )


def classify(query_norm: str, ruleset: Ruleset) -> IntentLabel:
    """Lowest priority number wins; no match gives ``unknown``."""
    for rule in ruleset.rules:
        if _compile(rule).search(query_norm):
            return IntentLabel(rule.label, rule.rule_id, "rule")
    return IntentLabel("unknown", None, "default")
