"""Query text normalisation for matching (the raw text is always kept elsewhere)."""

from __future__ import annotations

import re
import unicodedata

# Thai block U+0E00-U+0E7F. A space is removed only when both neighbours are Thai,
# so Latin tokens and digits stay separated from Thai while Thai fragments join.
_THAI_GAP = re.compile(r"(?<=[฀-๿]) (?=[฀-๿])")
_WS = re.compile(r"\s+")
# Zero-width characters hide inside copied Thai text and would defeat matching.
_ZERO_WIDTH = dict.fromkeys(map(ord, "\u200b\u200c\u200d\ufeff\u2060"))


def normalize_query(text: str) -> str:
    """NFC, casefold, collapse whitespace, join Thai fragments.

    Deliberately loses Thai word boundaries: the result is for matching only.
    """
    s = unicodedata.normalize("NFC", text.translate(_ZERO_WIDTH)).casefold()
    s = _WS.sub(" ", s).strip()
    return _THAI_GAP.sub("", s)
