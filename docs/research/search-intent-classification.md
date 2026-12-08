# Future requirement: Search Intent Classification

**Status:** requirement only (found during M1 live validation, 2026-12-05). Not implemented.
Do not build before Milestone 2 is authorised.

## Why it is needed (evidence from a genuine export)

Genuine Google Trends export, Thailand, keyword **มัทฉะ** (matcha), 12/5/25 – 12/5/26,
`relatedQueries.csv` (sha256 `1327cb8b…`), imported into the validation DB:

| list | rows | contain media/clip tokens (คลิป, clip, "N นาที", ep, v2, vk, vr) | contain a person's name or nickname | either | product/preparation tokens (ผง, ชง, สูตร, เมนู, ร้าน, ชา…) |
|---|---|---|---|---|---|
| TOP | 25 | 7 | 7 | 10 | 9 |
| RISING | 25 | 14 | 20 | **24** | 3 |

Counts come from a rough token-matching pass. They show the scale of the problem and are not a
classification. Some product queries ("…สูตร <person>", meaning a person's recipe) fall into both groups.

In this export almost every **rising** query is about viral video clips and named people, not
about buying or making matcha. Among other things, 15 queries are "Breakout" and the largest
numeric rise (+2,850%) is a clip-episode search. A naïve "rising related queries = growing
product demand" rule would rank viral-content searches above genuine demand signals such as
ผง มัทฉะ (matcha powder) or ร้าน มัทฉะ (matcha shop).

The interest-over-time series shows the same risk: the 100 peak (week of 2025-11-30) and the
81 spike (2025-12-21) sit far above the ~15–18 baseline. A spike is not demand until intent is known.

## Requirement

1. Every related query (and later, YouTube titles and search terms) gets a **search intent** label,
   stored separately from the raw row with method, version and confidence. Raw rows are never edited.
   Proposed labels:
   - `product_purchase`: buy, price, shop, brand, where to buy
   - `product_usage`: recipe, how to make, menu, ingredients
   - `information`: what is, benefits, meaning
   - `media_entertainment`: clip, episode, full video, "N minutes", platform tags (vk, vr)
   - `named_entity_news`: a person, celebrity or drama
   - `brand_or_venue`: chain or store names
   - `unknown`
2. Opportunity and trend scoring (M2+) must use **only** demand-type intents
   (`product_purchase`, `product_usage`, and `information` with care). Media and named-entity rises
   are reported as "attention / virality", never as product demand.
3. Spikes in interest-over-time must be cross-checked against the intent mix of the same period
   before being called a trend.
4. Thai text: Google's export inserts spaces inside Thai words (e.g. "มั ท ฉะ" for "มัทฉะ"). Keep the
   raw text as is, and add a normalised form (spaces removed / Thai word segmentation) only for
   matching and classification.
5. **Privacy:** queries naming private or semi-public individuals, especially with "clip"
   patterns that may point to non-consensual or sensitive content, must not be surfaced, ranked or
   used as examples in any NexTrend output. Classify them as `named_entity_news`, exclude them from
   opportunity outputs, and never enrich them (no extra searching or collection about the person).
6. Method: start with a transparent, versioned keyword/pattern rule set (Thai + English) with a
   hand-labelled evaluation set taken from real exports. Consider ML only if the rules are measured
   to be insufficient. Zero budget: no paid classification APIs.

## Acceptance (for the milestone that implements it)
- A labelled evaluation set from ≥ 3 genuine Thailand exports; report precision/recall per label.
- On this export, matcha-powder / shop / recipe queries are labelled demand, and clip/episode/person
  queries are labelled non-demand.
- Opportunity outputs contain zero `media_entertainment` / `named_entity_news` items.
