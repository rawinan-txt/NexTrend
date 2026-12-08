"""Transparent leaderboard ranking for Google Trends Trending Now (D49).

The only metric is the lower bound of Google's own approximate search bucket ("5,000+" -> 5000).
Within one source those buckets are comparable, but they are coarse, so ranks use standard
competition ranking: equal buckets share a rank (1, 1, 3) and are flagged as tied. Items without
a bucket are never ranked. Feed position plays no part in the rank.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TypeVar

T = TypeVar("T")


@dataclass(frozen=True)
class Ranked[T]:
    rank: int  # 1 + number of items with a strictly higher value
    tied: bool  # another item shares this exact value
    value: int
    item: T


def competition_rank[T](
    items: Sequence[T], value: Callable[[T], int | None], tiebreak: Callable[[T], str]
) -> tuple[list[Ranked[T]], list[T]]:
    """Rank items by value, descending. Returns (ranked, unranked: items with no value).

    `tiebreak` only orders rows that share a rank, deterministically; it never changes a rank.
    """
    scored = [(value(i), i) for i in items]
    unranked = [i for v, i in scored if v is None]
    present = sorted(
        ((v, i) for v, i in scored if v is not None), key=lambda p: (-p[0], tiebreak(p[1]))
    )
    counts = Counter(v for v, _ in present)
    ranked: list[Ranked[T]] = []
    higher = 0
    previous = None
    for idx, (v, item) in enumerate(present):
        if v != previous:
            higher, previous = idx, v
        ranked.append(Ranked(higher + 1, counts[v] > 1, v, item))
    return ranked, unranked
