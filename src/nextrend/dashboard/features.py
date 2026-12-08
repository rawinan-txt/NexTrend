"""Evidence-based feature gating (D38).

Statuses come from a human-edited registry backed by genuine-data evidence. Code enforces the rules a
registry must obey; views may only downgrade a status, never upgrade it. Tests passing never changes a
status.
"""

from __future__ import annotations

import enum
import math
import tomllib
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path

DEFAULT_REGISTRY = Path(__file__).resolve().parents[3] / "config" / "feature_status.toml"

REQUIRED_FEATURES = (
    "interest_over_time",
    "trend_statistics",
    "historical_stitching",
    "search_intent_labels",
    "product_demand_signals",
    "purchase_intent_ranking",
    "opportunity_score",
    "revenue_prediction",
    "sales_volume_estimate",
    "service_demand",
    "age_insights",
    "youtube",
    "tiktok",
    "trending_now",
    "topic_categories",
)
DEMAND_GATED = ("product_demand_signals", "purchase_intent_ranking", "opportunity_score")
# Search data cannot measure sales (revenue, volume); TikTok has no permitted collection path (D34).
NEVER_ENABLED = ("revenue_prediction", "sales_volume_estimate", "tiktok")

# D27 target: never lowered.
MIN_PRECISION = 0.90
MIN_POSITIVES = 20
MIN_EXPORTS = 3


class RegistryError(ValueError):
    pass


class Status(enum.Enum):
    VALIDATED = ("VALIDATED", 3, "Validated", "Checked on genuine Thailand data.")
    EXPERIMENTAL = (
        "EXPERIMENTAL",
        2,
        "Experimental",
        "Works, but its accuracy has not been measured on genuine human-reviewed data.",
    )
    INSUFFICIENT_DATA = (
        "INSUFFICIENT DATA",
        1,
        "Insufficient data",
        "The method exists, but the available data cannot support it yet.",
    )
    UNAVAILABLE = ("UNAVAILABLE", 0, "Unavailable", "Not built, not allowed, or switched off.")

    def __init__(self, key: str, rank: int, label: str, description: str) -> None:
        self.key = key
        self.rank = rank
        self.label = label
        self.description = description

    @classmethod
    def parse(cls, value: str) -> Status:
        for s in cls:
            if s.key == value:
                return s
        raise RegistryError(f"unknown status {value!r}; use one of {', '.join(s.key for s in cls)}")


@dataclass(frozen=True)
class Feature:
    id: str
    title: str
    status: Status
    summary: str
    evidence: str = ""
    evidence_date: date | None = None
    evaluation: dict = field(default_factory=dict)


def _check_demand(fid: str, ev: dict) -> None:
    if not ev:
        raise RegistryError(f"{fid}: VALIDATED needs an evaluation table (D27)")
    if ev.get("human_labelled") is not True:
        raise RegistryError(f"{fid}: VALIDATED needs human-labelled evaluation data")
    if ev.get("held_out") is not True:
        raise RegistryError(f"{fid}: VALIDATED needs a held-out evaluation set")
    precision = ev.get("precision")
    if (
        isinstance(precision, bool)
        or not isinstance(precision, (int, float))
        or not math.isfinite(precision)
        or not MIN_PRECISION <= precision <= 1.0
    ):
        raise RegistryError(f"{fid}: VALIDATED needs product-demand precision between 0.90 and 1.0")
    counts = {k: ev.get(k) for k in ("n_gold_positive", "n_predicted_positive", "n_exports")}
    for k, v in counts.items():
        if isinstance(v, bool) or not isinstance(v, int):
            raise RegistryError(f"{fid}: evaluation {k} must be a whole number")
    if min(counts["n_gold_positive"], counts["n_predicted_positive"]) < MIN_POSITIVES:
        raise RegistryError(f"{fid}: VALIDATED needs >= 20 gold and >= 20 predicted positives")
    if counts["n_exports"] < MIN_EXPORTS:
        raise RegistryError(f"{fid}: VALIDATED needs >= 3 genuine exports")


def load_registry(path: Path = DEFAULT_REGISTRY, *, require_all: bool = True) -> dict[str, Feature]:
    """Parse and check the registry. Every malformed input raises RegistryError (never a traceback)."""
    try:
        raw = tomllib.loads(Path(path).read_text("utf-8")).get("features", {})
    except tomllib.TOMLDecodeError as exc:
        raise RegistryError(f"{Path(path).name} is not valid TOML: {exc}") from exc
    if not isinstance(raw, dict):
        raise RegistryError("[features] must be a table")
    try:
        return _build(raw, require_all)
    except RegistryError:
        raise
    except (TypeError, ValueError, AttributeError) as exc:
        raise RegistryError(f"malformed registry entry: {exc}") from exc


def _build(raw: dict, require_all: bool) -> dict[str, Feature]:
    out: dict[str, Feature] = {}
    for fid, spec in raw.items():
        if fid not in REQUIRED_FEATURES:
            raise RegistryError(f"unknown feature id {fid!r}")
        if not isinstance(spec, dict):
            raise RegistryError(f"{fid}: must be a table")
        status = Status.parse(str(spec.get("status", "")))
        evidence = str(spec.get("evidence", "")).strip()
        d = spec.get("evidence_date")
        evidence_date = date.fromisoformat(str(d)) if d else None
        evaluation = dict(spec.get("evaluation", {}))
        if status is Status.VALIDATED and (not evidence or evidence_date is None):
            raise RegistryError(f"{fid}: VALIDATED needs evidence and evidence_date")
        if status is Status.VALIDATED and fid in DEMAND_GATED:
            _check_demand(fid, evaluation)
        if fid in NEVER_ENABLED and status is not Status.UNAVAILABLE:
            raise RegistryError(f"{fid}: must stay UNAVAILABLE (see NEVER_ENABLED)")
        out[fid] = Feature(
            id=fid,
            title=str(spec.get("title", fid)),
            status=status,
            summary=str(spec.get("summary", "")),
            evidence=evidence,
            evidence_date=evidence_date,
            evaluation=evaluation,
        )
    if require_all and (missing := [f for f in REQUIRED_FEATURES if f not in out]):
        raise RegistryError(f"registry is missing features: {', '.join(missing)}")
    return out


def downgrade(feature: Feature, to: Status, reason: str) -> Feature:
    """Lower a feature's status for one view (e.g. sparse data). Never raises it."""
    if to.rank >= feature.status.rank:
        return feature
    return replace(feature, status=to, summary=f"{reason}. {feature.summary}".strip())
