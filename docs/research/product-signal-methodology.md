# Product signal methodology (Milestone 2)

**Status:** implemented 2026-12-06 (`series-stats` v1, `product-signals` v1, intent ruleset `2026-12-r2`).
Signals are *evidence of interest*, never evidence of sales. Google Trends values are relative
indices (0–100 per export), not search volume.

## Pipeline
1. **Normalise** each related query (`analytics/text.py`). Google's export splits Thai words with spaces
   ("มั ท ฉะ"), so spaces between Thai characters are removed for matching only. Raw text is kept.
2. **Classify intent** (`analytics/intent.py`, `config/intent_rules.toml`): versioned regex rules, lowest
   priority number wins.
   - Precedence: named person/news (10) → media (20) → local service (30) → commodity price lookup
     (35, information) → purchase (40) → usage (50) → information (60) → brand/venue (70), then `unknown`.
   - **Product demand = `product_purchase` ∪ `product_usage`** (D27).
   - "ร้าน…" alone is never purchase (D28).
   - "ร้าน…" with venue-seeking words, and venue compounds (convenience store, pharmacy…), count as brand_or_venue.
   - The stored ruleset key is `<version>+<sha256[:8] of the rules file>`, so any rules edit relabels.
   - Named people are detected only by generic patterns (honorifics, kinship terms, ดราม่า, ข่าว, คือใคร…). There is no
     name dictionary (D29). A person pattern always beats a demand label (conservative exclusion).
3. **Summarise each series** (`analytics/series.py`), using that series' own data only (D30):
   - Exclude points flagged `possibly_incomplete_period` (D23), dedupe dates, and count `<1` as 0.5.
   - Baseline = median. Robust spread = 1.4826·MAD.
   - Spike = robust z ≥ 3.5 (Iglewicz–Hoaglin convention), **upward only**. With MAD = 0 there are no spikes.
   - Direction = Mann–Kendall with the **Yue–Wang (2004) autocorrelation variance correction**, two-sided
     p < 0.05. Magnitude = Theil–Sen slope.
   - `insufficient_evidence` when there are fewer than 12 usable points (`too_few_points`), when ≥ 50% of
     points are zero or `<1` (`mostly_zero`), or when MAD = 0 with no significant trend (`no_variation`).
4. **Derive a signal** (`analytics/signals.py`), as an ordered rule:
   1. insufficient evidence → `insufficient_evidence`
   2. demand share = demand labels ÷ classified rising related queries (`unknown` excluded)
   3. a **recent spike** (within the last max(4, n/4) usable periods) or a **gated rise** →
      `demand_rising` if the demand share ≥ 0.5 (simple majority), otherwise `attention_spike`
   4. a gated fall → `declining_interest`
   5. otherwise → `stable_interest`

   **Effect-size gate:** a Mann–Kendall direction only counts if |Theil–Sen slope| × n ≥ robust spread,
   meaning the change across the window must exceed the series' own normal variation. This was added
   because even the corrected test gives 16–28% false trends on strongly autocorrelated weekly series
   (independent review simulation, n = 52, φ = 0.5–0.8).
5. **History** (`analytics/stitch.py`, `nextrend history A B`):
   - Two exports of the same keyword, geo, resolution and property are joined only through ≥ 8 overlapping
     periods, by rescaling B to A's scale using the median ratio.
   - It refuses on insufficient overlap, on inconsistent ratios (CV > 0.25), or on a resolution or
     metadata mismatch (D31).
   - Output is "relative to series A's scale". Exports are never compared directly.

## Privacy
- Reports and stored evidence never contain related-query text, only counts, shares, numbers and
  ids (D29, D32).
- `search_intent_label` stores NULL text for named-person rows.
- Raw rows live only in the git-ignored local database.

## Provenance
Every signal stores the series id, the series raw-file sha256, the related-query raw file and its
timeframe, the method versions and the ruleset version. A caveat is added whenever the related-query
timeframe cannot be shown to match the series period (ambiguous dates count as not matching).

## Known limitations
- **The intent rules are unvalidated at scale.** The only genuine evaluation used 50 rows from one export,
  labelled by an AI annotator. Product demand precision there was 0.667 (2 of 3) and recall 1.000
  (2 of 2): an insufficient sample, so the D27 target of ≥ 0.90 is untested.
- Generic patterns miss names without an honorific: named-person recall was 0.26 on the one export. Such
  queries fall to `unknown` or media, so they are not counted as demand, and their text is never shown.
- Thai has no word boundaries, so substring rules can over- or under-match. Known cases are in the TOML
  comments and the deferred-findings list.
- The trend test still over-calls direction on highly autocorrelated series (16–28% without the gate).
  The effect-size gate's residual false-trend rate has not been measured.
- The spike detector can miss a spike in slow-decay series, because the elevated tail inflates the median
  and MAD.
- Historical stitching has been exercised once on genuine data (มัทฉะ, 44 shared weeks, CV 0.02). That export lay inside
  the original, so it validated agreement but did not extend history. Extending needs an export reaching beyond the original range.
- There is no service-demand label. Signals for service keywords (e.g. online English courses) are search-interest
  readings only, never demand.
- Each export yields its own signal, so a keyword with overlapping exports shows several signals.
