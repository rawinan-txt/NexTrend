# Milestone 2: Trend Analytics & Search Intent Implementation Plan

> **Status: IMPLEMENTED 2026-12-06** (all 8 tasks; see progress.md). **M2 live gate: INCOMPLETE**, because it needs more genuine exports and human-verified labels.
> Approved by the user 2026-12-06 with the decisions in "Approved decisions" below (D27–D31), plus D32–D35 made during execution.
>
> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn the validated Google Trends data into explainable trend signals that separate genuine product demand from viral attention, and decide on evidence whether TikTok Creative Center can be used at all.

**Architecture:** A new `nextrend.analytics` package of pure functions (no I/O) for text normalisation, intent rules and series statistics. Results are stored in new DuckDB tables. Each result carries `method` and `version` and points back to the raw rows (`raw_file_id`, `series_id`), so every signal can be traced to an authentic export. The CLI gains `intent`, `analyze` and `signals` commands. TikTok is a research task that produces a go/no-go document, not code.

**Tech Stack:** Python 3.13, uv, DuckDB, stdlib only (`statistics`, `unicodedata`, `tomllib`). No new runtime dependencies; any addition must be justified as a decision first.

**Spec:** User request of 2026-12-06 (M2 focus: Trend Analytics, Search Intent Classification, Product Trend Detection, Historical Trend Analysis, TikTok Data Feasibility); `docs/research/search-intent-classification.md` (requirements 1–6 and acceptance); `docs/development/roadmap.md`; decisions D6, D23–D26.

## Global Constraints
- Total spend 0 THB. No paid APIs, models or services. No billing accounts.
- Authentic data only. Synthetic fixtures (`synthetic_*`, content-marked) only inside `tests/`. M2 is validated only on genuine exports.
- Thailand only (`geo_code` TH / TH-xx). Never infer age.
- Raw rows are never modified. Derived rows record `method`, `version` and the source keys.
- Trends values are relative 0–100 indices per export (D6). Never present them as search volume or sales.
- Never claim a product will sell. Signals are framed as "evidence of interest", with their limitations stated.
- Privacy (intent requirement 5): queries labelled `named_entity_news` are never shown, ranked or used as examples in outputs, and never trigger extra collection.
- No scraping, CAPTCHA bypass or rate-limit evasion (applies to the TikTok study especially).
- Points flagged `possibly_incomplete_period` (D23) are excluded from statistics by default.
- YouTube stays deferred (D25). M2 code must not depend on YouTube tables.
- Commit locally only. Never push without explicit permission.

## Review Focus
1. **Short or flat series** (fewer than 12 points, all zeros, or mostly `<1`): expect `insufficient_evidence`, never a spike or trend. Pinned in Task 4.
2. **Mixed Thai/Latin queries and Google's split Thai** ("มั ท ฉะ ลา เต้ v2 37 นาที"): normalisation must keep Latin tokens and digits apart while joining the Thai fragments. Pinned in Task 1.
3. **A ruleset change**: re-running `intent classify` with a new ruleset version adds labels for that version and never overwrites the old ones. Pinned in Task 3.
4. **Viral spike with mostly non-demand rising queries** (the real มัทฉะ case): expect `attention_spike`, not `demand_rising`. Pinned in Task 6.
5. **Two exports of the same keyword with no overlap**, or a different resolution or geo: stitching must refuse, not guess. Pinned in Task 5.

---

## File structure
| File | Responsibility |
|---|---|
| `src/nextrend/analytics/__init__.py` | package marker |
| `src/nextrend/analytics/text.py` | Thai/Latin query normalisation |
| `src/nextrend/analytics/intent.py` | rule loading and classification (pure) |
| `config/intent_rules.toml` | versioned, reviewable rule set (Thai + English) |
| `src/nextrend/analytics/series.py` | baseline, spike, trend-direction statistics (pure) |
| `src/nextrend/analytics/stitch.py` | overlap-anchored joining of exports for history |
| `src/nextrend/analytics/signals.py` | combines series metrics with intent mix into product signals |
| `src/nextrend/analytics/store.py` | DuckDB reads and writes for the derived tables |
| `src/nextrend/storage/schema.sql`, `db.py` | schema v3 tables (`SCHEMA_VERSION = 3`) |
| `src/nextrend/cli/main.py` | `intent`, `analyze`, `signals` commands |
| `docs/research/tiktok-creative-center-feasibility.md` | Task 7 deliverable |
| `tests/test_text.py`, `test_intent.py`, `test_series.py`, `test_stitch.py`, `test_signals.py`, `test_analytics_cli.py` | tests |

---

### Task 1: Query normalisation

**Files:** Create `src/nextrend/analytics/text.py`, `tests/test_text.py`

**Interfaces:**
- Produces: `normalize_query(text: str) -> str`

- [ ] **Step 1: Write failing tests**
```python
@pytest.mark.parametrize(
    "raw, norm",
    [
        ("มั ท ฉะ", "มัทฉะ"),
        ("มั ท ฉะ ลา เต้", "มัทฉะลาเต้"),
        ("มั ท ฉะ ลา เต้ v2 37 นาที", "มัทฉะลาเต้ v2 37 นาที"),
        ("เมนู อ เม ซอน 2569", "เมนูอเมซอน 2569"),
        ("Matcha  LATTE", "matcha latte"),
        ("มัทฉะ after you", "มัทฉะ after you"),
    ],
)
def test_normalize_query(raw, norm):
    assert normalize_query(raw) == norm


def test_normalize_is_idempotent_and_nfc():
    s = "มั ท ฉะ"
    assert normalize_query(normalize_query(s)) == normalize_query(s)
```
- [ ] **Step 2:** `uv run pytest tests/test_text.py -v`. Expected: FAIL (module missing).
- [ ] **Step 3: Implement.** Apply NFC, then casefold Latin, collapse whitespace, and remove a space only when the characters on both sides are Thai (U+0E00–U+0E7F). This deliberately loses Thai word boundaries; the normalised form is for matching only, and the raw text is always kept.
- [ ] **Step 4:** Tests pass.
- [ ] **Step 5:** Commit `feat(analytics): Thai/Latin query normalisation`.

### Task 2: Intent rules and classifier

**Files:** Create `config/intent_rules.toml`, `src/nextrend/analytics/intent.py`, `tests/test_intent.py`

**Interfaces:**
- Consumes: `normalize_query`
- Produces:
  - `INTENT_LABELS = ("product_purchase", "product_usage", "information", "media_entertainment", "named_entity_news", "brand_or_venue", "local_service", "unknown")`
  - `DEMAND_LABELS = frozenset({"product_purchase", "product_usage"})` (D27)
  - `@dataclass(frozen=True) class Ruleset: version: str; rules: tuple[Rule, ...]`
  - `@dataclass(frozen=True) class Rule: rule_id: str; label: str; pattern: str; priority: int`
  - `@dataclass(frozen=True) class IntentLabel: label: str; rule_id: str | None; confidence: str` (`"rule"` or `"default"`)
  - `load_ruleset(path: Path) -> Ruleset` (no local term file, D29)
  - `classify(query_norm: str, ruleset: Ruleset) -> IntentLabel`

Rule semantics: regexes run on the normalised text, and the lowest `priority` number wins. Privacy-relevant labels take precedence: `named_entity_news` = 10, `media_entertainment` = 20, then the demand and brand labels (30+). No match gives `unknown`. Named people are matched only by **generic patterns** (honorifics such as คุณ, แม่, พี่, น้อง and หลวง followed by a word; "คือใคร"; drama terms). Names are never committed to the repo. An optional local, git-ignored file `data/config/entity_terms.txt` (one term per line) adds operator-curated terms at load time.

- [ ] **Step 1: Write failing tests**
```python
RS = load_ruleset(Path("config/intent_rules.toml"))


@pytest.mark.parametrize(
    "q, label",
    [
        ("ผงมัทฉะ", "product_purchase"),
        ("ร้านมัทฉะ", "brand_or_venue"),  # venue search
        ("ชงมัทฉะ", "product_usage"),
        ("มัทฉะคือ", "information"),
        ("คลิปมัทฉะลาเต้", "media_entertainment"),
        ("มัทฉะลาเต้ v2 37 นาที", "media_entertainment"),
        ("มัทฉะสูตรคุณเนย", "named_entity_news"),  # honorific + name beats "สูตร"
        ("มัทฉะ", "unknown"),
    ],
)
def test_classify(q, label):
    assert classify(q, RS).label == label


def test_every_rule_label_is_known():
    assert {r.label for r in RS.rules} <= set(INTENT_LABELS)


def test_local_entity_terms_extend_named_entity(tmp_path):
    f = tmp_path / "entity_terms.txt"
    f.write_text("โนเบล\n", "utf-8")
    rs = load_ruleset(Path("config/intent_rules.toml"), extra_entity_terms=f)
    assert classify("โนเบลมัทฉะลาเต้", rs).label == "named_entity_news"


def test_invalid_regex_or_label_raises_config_error(tmp_path): ...
```
(`"ร้านมัทฉะ"` → venue vs purchase is an **open decision**; see the end of this plan.)
- [ ] **Step 2:** Tests fail.
- [ ] **Step 3:** Implement with `tomllib` plus precompiled `re` patterns. Ruleset `version` comes from the TOML (`version = "2026-12-r1"`). Invalid entries raise `ConfigError`.
- [ ] **Step 4:** Tests pass.
- [ ] **Step 5:** Commit `feat(analytics): versioned search-intent rules`.

### Task 3: Store intent labels, then the `intent classify` and `intent report` commands

**Files:** Modify `schema.sql`, `db.py` (v3), `cli/main.py`. Create `src/nextrend/analytics/store.py`, `tests/test_analytics_cli.py`

**Interfaces:**
- Consumes: Tasks 1–2
- Produces:
  - Table `search_intent_label(raw_file_id VARCHAR, list_kind VARCHAR, rank INTEGER, query_raw VARCHAR, query_norm VARCHAR, label VARCHAR, rule_id VARCHAR, ruleset_version VARCHAR, labelled_at TIMESTAMP, PRIMARY KEY (raw_file_id, list_kind, rank, ruleset_version))`
  - `store.classify_related(db: Database, ruleset: Ruleset) -> int` (rows inserted, using `INSERT OR IGNORE`)
  - `store.intent_mix(db, *, keyword: str, geo_code: str, list_kind: str, ruleset_version: str) -> dict[str, int]`
  - CLI `nextrend intent classify [--rules PATH]`, `nextrend intent report [--keyword K]`

- [ ] **Step 1: Write failing tests**: `test_classify_is_idempotent` (second run inserts 0); `test_new_ruleset_version_adds_rows_and_keeps_old` (Review Focus 3); `test_v2_db_migrates_to_v3`; `test_report_hides_named_entity_queries` (the report shows the label count but never the query text for `named_entity_news`).
- [ ] **Step 2:** Tests fail.
- [ ] **Step 3:** Implement. Migration is `CREATE TABLE IF NOT EXISTS`. The report prints, per keyword and list, the counts per label and up to 5 example queries **only** from `DEMAND_LABELS ∪ {brand_or_venue}`.
- [ ] **Step 4:** Tests pass. Run the full suite.
- [ ] **Step 5:** Commit `feat: store and report search intent labels (schema v3)`.

### Task 4: Single-series statistics (Trend Analytics)

**Files:** Create `src/nextrend/analytics/series.py`, `tests/test_series.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class Point: period_start: date; value: int | None; below_one: bool; incomplete: bool`
  - `@dataclass(frozen=True) class SeriesSummary: n_points: int; baseline: float | None; latest: int | None; spikes: tuple[date, ...]; direction: str; slope_per_period: float | None; status: str; reasons: tuple[str, ...]`
    - `direction` ∈ {"rising", "falling", "flat", "unknown"}
    - `status` ∈ {"ok", "insufficient_evidence"}
  - `summarize(points: Sequence[Point], *, min_points: int = 12, spike_k: float = 3.5) -> SeriesSummary`
  - `METHOD = "series-stats"`, `VERSION = "1"`

Method (decided here, because the tests alone don't determine it):
- Drop `incomplete` points. Treat `below_one` as 0.5.
- `baseline` = median of all usable points.
- Spike = robust z-score `(x − median) / (1.4826·MAD) ≥ spike_k`, with MAD of 0 meaning no spikes.
- `direction` comes from the Theil–Sen slope over the usable points. "flat" when |slope × n| < 10 index points over the window. Implement it in stdlib (O(n²) is fine for n ≤ 270).
- `insufficient_evidence` when fewer than `min_points` usable points, or at least 50% are zero or `<1`.

- [ ] **Step 1: Write failing tests**, with values copied from the **shape** of the real มัทฉะ series (synthetic numbers in the test file, no real file): a 100 opening spike plus a ~15–18 baseline gives a spike on the first date, `direction == "flat"` once the spike is excluded by robustness, and `baseline == 16`; a monotonic 10→60 rise gives "rising"; a 10-point series and an all-zero series give `insufficient_evidence` (Review Focus 1); the trailing point marked incomplete is excluded from `latest`.
- [ ] **Step 2:** Tests fail.
- [ ] **Step 3:** Implement as above.
- [ ] **Step 4:** Tests pass.
- [ ] **Step 5:** Commit `feat(analytics): robust baseline, spike and trend-direction stats`.

### Task 5: Historical analysis across exports (stitching)

**Files:** Create `src/nextrend/analytics/stitch.py`, `tests/test_stitch.py`

**Interfaces:**
- Consumes: `Point`
- Produces: `stitch(a: Sequence[Point], b: Sequence[Point], *, min_overlap: int = 8) -> list[Point]`, which raises `StitchRefused(reason)`.

Each export is normalised on its own (D6). Two exports of the **same keyword, geo, resolution and property** can be joined only through overlapping periods: rescale `b` by the median ratio a/b over the overlap (points > 0 only), and take `a` where both exist. Refuse when overlap < `min_overlap`, metadata differs, or the overlap ratios disagree badly (coefficient of variation > 0.25). The stitched series is labelled `method="overlap-median-ratio"` and is **relative to export a's scale**.

- [ ] **Step 1: Write failing tests**: an exact ×2 scaled overlap recovers b ÷ 2; no overlap gives `StitchRefused`; resolution mismatch gives `StitchRefused` (Review Focus 5); noisy ratios with CV > 0.25 give `StitchRefused`.
- [ ] **Step 2–4:** Red, implement, green.
- [ ] **Step 5:** Commit `feat(analytics): overlap-anchored stitching of Trends exports`.

The caller supplies the metadata check: `stitch_series(db, series_id_a, series_id_b)` in `store.py` loads both series, compares `keyword`, `geo_code`, `time_resolution` and `search_property`, then calls `stitch`.

### Task 6: Product trend signals, then the `analyze` and `signals` commands

**Files:** Create `src/nextrend/analytics/signals.py`, `tests/test_signals.py`. Modify `store.py`, `schema.sql` (`trend_signal` table), `cli/main.py`

**Interfaces:**
- Consumes: `SeriesSummary`, `intent_mix`, `DEMAND_LABELS`
- Produces:
  - `@dataclass(frozen=True) class Signal: keyword: str; geo_code: str; kind: str; evidence: tuple[str, ...]; caveats: tuple[str, ...]`
  - `kind` ∈ {"demand_rising", "attention_spike", "stable_interest", "declining_interest", "insufficient_evidence"}
  - `derive_signal(summary: SeriesSummary, rising_mix: dict[str, int], top_mix: dict[str, int]) -> Signal`
  - Table `trend_signal(signal_id, keyword, geo_code, series_id, raw_file_ids VARCHAR[], kind, evidence_json, caveats_json, series_method_version, ruleset_version, created_at)`
  - CLI `nextrend analyze` (summarise every series and store the signals) and `nextrend signals [--output FILE.md]`

Decision rule (pure, ordered):
1. `summary.status != "ok"` → `insufficient_evidence`.
2. Demand share of rising = Σ demand labels ÷ Σ all labels (unknown excluded from both).
3. A spike in the last 8 usable points, or `direction == "rising"`:
   - demand share ≥ 0.5 → `demand_rising`
   - otherwise → `attention_spike`
4. `direction == "falling"` → `declining_interest`.
5. Otherwise → `stable_interest`.

Evidence lines cite the `series_id`, raw file sha256 prefix, baseline, latest value and label counts. Caveats always include "relative index, not volume" and "no sales inference". Named-entity queries never appear.

- [ ] **Step 1: Write failing tests**:
  - The real-case shape (Review Focus 4): an opening spike, with rising mix `{"media_entertainment": 14, "named_entity_news": 10, "product_usage": 1}`, gives `attention_spike`.
  - A rising series with a demand-heavy mix gives `demand_rising`.
  - Insufficient evidence wins over everything.
  - The CLI end-to-end on synthetic fixtures writes a Markdown report that contains "not search volume" and no named-entity query text.
- [ ] **Step 2–4:** Red, implement, green. Run the full suite plus ruff.
- [ ] **Step 5:** Commit `feat: product trend signals separating demand from attention`.

### Task 7: TikTok Creative Center feasibility study (research only, no code)

**Files:** Create `docs/research/tiktok-creative-center-feasibility.md`. Update `data-sources.md` and `roadmap.md` with the outcome.

Questions it must answer, each with an official source URL and the date checked:
1. Which Creative Center sections show Thailand data (hashtags, songs, creators, videos, keyword insights, top ads), and what fields and time windows they offer.
2. Is there an **official download/export** or an **official API** for those data? Covers TikTok for Business APIs, Commercial Content API and Research API: who is eligible (the Research API is limited to academic/non-profit researchers in certain regions; verify), cost, and terms.
3. Terms of service, robots.txt and developer terms on automated access and on storing or redistributing data. Is manual viewing plus manual note-taking or export permitted for a commercial-intent research tool?
4. Does any account requirement imply payment or ad spend? (Zero budget: any such requirement means no-go for that path.)
5. PDPA aspects (creator handles count as personal data, so apply minimisation as with D9).

Method: read official pages only, through the web-fetch agent. **No scraping, no logged-in automation, no API calls.** Record any fact that couldn't be verified as "unverified".

Exit: one of the following, with a recommendation for M3:
- **GO, manual export importer**, mirroring the Google Trends design.
- **GO, official API**, free and eligible.
- **NO-GO**, with the reasons.

User approval is required before any TikTok code.

- [ ] Steps: research, write the document, have a subagent fact-check it against the URLs it cites, then commit `docs: TikTok Creative Center feasibility study`.

### Task 8: M2 live validation on genuine exports

**Files:** Extend `src/nextrend/validation/live.py` with `validate_analytics(db) -> list[Check]`. Add `validate-live --analytics`. Update `live-validation.md` and `progress.md`.

- [ ] **Step 1:** User supplies ≥ 3 genuine Thailand exports (multiTimeline + relatedQueries) across at least 2 categories. The มัทฉะ pair counts as one.
- [ ] **Step 2:** The user hand-labels the related queries into `data/evaluation/intent_gold.csv` (git-ignored; columns `raw_file_id,list_kind,rank,label`). The labelling guide is in the intent doc.
- [ ] **Step 3:** `nextrend intent evaluate --gold FILE` prints precision and recall per label (small addition to Task 3's CLI; its test uses a synthetic gold file).
- [ ] **Step 4:** Run `validate-live --analytics` against the validation DB. Checks:
  - every related row has a label for the current ruleset
  - every signal traces to existing raw files
  - no named-entity text appears in the signals report
  - incomplete points are excluded
  - evaluation targets are met
- [ ] **Step 5:** Record the actual results (never mocked) and commit.

**M2 gate:** Task 8 is COMPLETE on genuine data, and the Task 7 document has been reviewed by the user.

---

## Approved decisions (2026-12-06; override the task text where they conflict)
- **D27: intent evaluation.** The aggregate **product demand** label = `product_purchase` ∪ `product_usage`
  (`information` is *not* counted as demand; conservative). Target: **precision ≥ 0.90 for product demand** on a
  manually labelled evaluation set. Always report recall, sample size and the source exports. If the target is
  missed, report the actual numbers; never tune rules to one export (rules must use general Thai/English
  commerce vocabulary, not export-specific strings).
- **D28: shop queries.** "ร้าน…" is **never** purchase on its own: it is `brand_or_venue` (named shop or chain) or a new
  label **`local_service`** (service or venue seeking: ใกล้ฉัน/near me, รับทำ, บริการ, จอง, ร้าน + a service noun). Purchase needs
  stronger evidence (ซื้อ, ราคา, ขาย, สั่ง, ส่งฟรี, โปร, ลด, shopee, lazada, buy, price…).
- **D29: named-person privacy.** No named-person dictionary in the repo (the optional local term file from Task 2 is
  **dropped**). Generic patterns plus conservative exclusion: if a query matches a person pattern it is excluded from
  demand. Reports never display named-person query text. `search_intent_label` stores `query_norm` = NULL for
  `named_entity_news` rows. The raw text stays only in the git-ignored local DB (`data/`).
- **D30: data-driven thresholds.** The baseline and spikes are relative to each series' own median and MAD.
  Direction comes from a **Mann–Kendall trend test** (p < 0.05) with the Theil–Sen slope as the magnitude; there is no
  fixed "10 index points" rule. `insufficient_evidence` for sparse (< 12 usable points), flat (MAD = 0 and no
  significant trend) or unreliable (≥ 50% zero or `<1`) series. Attention spikes stay separate from demand.
- **D31: historical analysis.** Task 5 stays in M2. Independently normalised exports are compared only through the
  overlap-median-ratio method, with refusal rules. No direct comparison.

## Out of scope for M2
Website or dashboard; any new collector (TikTok code waits for Task 7 and approval); YouTube (deferred); cross-keyword comparison without a shared export or anchor; ML classifiers (only after the rules are measured insufficient); any sales or age inference.
