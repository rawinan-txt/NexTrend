# NexTrend

[![Open the live dashboard](https://static.streamlit.io/badges/streamlit_badge_black_white.svg)](https://nextrend-5fvspfjofja4kaexhdznl4.streamlit.app/)
[![Fetch Google Trends basket](https://github.com/rawinan-txt/NexTrend/actions/workflows/fetch-trends.yml/badge.svg)](https://github.com/rawinan-txt/NexTrend/actions/workflows/fetch-trends.yml)

**🔗 ดูเว็บจริง: https://nextrend-5fvspfjofja4kaexhdznl4.streamlit.app/**
(อัปเดตข้อมูลอัตโนมัติทุกวัน · ถ้าเว็บหลับอยู่ ให้กดปุ่ม "Yes, get this app back up!" แล้วรอสักครู่)

**Spot Trends. Find Opportunities.** A dashboard for discovering what people in Thailand are
searching for right now, built on genuine, freely available data only.


## ใช้ทำอะไร (เริ่มที่นี่)

NexTrend ตอบคำถามเดียว: **ช่วงนี้คนไทยสนใจอะไร?** สำหรับคนจะเปิดร้านออนไลน์หรือทำสินค้าใหม่

- หน้าแรก **อันดับเทรนด์** จัดอันดับสินค้า บริการ กิจกรรม แฟชั่น อาหาร และที่เที่ยว ~190 อย่าง
  (`config/keyword_basket.toml`) จากความสนใจในการค้นหา Google ประเทศไทย ย้อนหลัง 5 ปี
- เรียงได้ 3 แบบ: **มาแรงที่สุด** (4 สัปดาห์ล่าสุด vs 12 สัปดาห์ก่อน) · **ฮิตที่สุดตอนนี้** · **กำลังจะเข้าฤดู**
- **แผนที่โอกาส** แบ่ง 4 กลุ่ม: 🚀 กำลังมา (ฉวยกระแส) · 🔥 ฮิตอยู่ · 📉 เริ่มซา · 🌱 ตลาดเงียบ (สวนกระแส)
- คลิกคีย์เวิร์ดเพื่อดูกราฟ 5 ปี ฤดูกาลรายเดือน และลิงก์ไปค้นต่อใน Google Trends / Shopee / TikTok
- กรองตามเพศ/อายุได้ แต่เป็น **กลุ่มเป้าหมายโดยประมาณ** ที่ผู้จัดทำกำหนดเอง (Google ไม่เปิดเผยข้อมูลนี้)
- หน้า **ข่าวที่คนค้นตอนนี้** = Google Trending Now (ข่าวด่วน, หวย, คนดัง) แยกไว้ต่างหาก

```bash
uv sync --extra dashboard --extra collect
uv run nextrend basket fetch          # ~20 นาที, หยุดแล้วรันซ้ำได้ ทำต่อจากที่ค้าง
uv run nextrend basket show --top 20  # ดูอันดับในเทอร์มินัล
uv run nextrend dashboard             # เปิดเว็บ http://127.0.0.1:8501
```

ถ้าขึ้นว่า Google จำกัดความถี่ (429) ให้รอ 30-60 นาทีแล้วรันคำสั่งเดิม รันซ้ำทุกสัปดาห์เพื่ออัปเดต

**อัปเดตอัตโนมัติ + เว็บออนไลน์:** GitHub Actions ดึงข้อมูลให้ทุกวันแล้ว commit ไว้ที่ `data/published/` และ deploy หน้าเว็บบน Streamlit Community Cloud ได้ฟรี มีสคริปต์สำรองให้คอมที่บ้านดึงทุกสัปดาห์ด้วย ดูขั้นตอนทั้งหมดที่ [docs/deploy-th.md](docs/deploy-th.md)

**วิธีทำให้ ~190 คำเทียบกันได้:** Google Trends เทียบได้ทีละ 5 คำและสเกลใหม่ทุกครั้ง ทุกชุดจึงมีคำ anchor
(`ครีมกันแดด`) ติดไปด้วย แล้วหารด้วยค่าเฉลี่ยของ anchor ในชุดเดียวกัน (100 = anchor ปกติ)
โค้ดอยู่ที่ `src/nextrend/collectors/basket.py` และสูตรทั้งหมดอยู่ที่ `src/nextrend/analytics/opportunity.py`

## Project summary (portfolio)

NexTrend collects Google Trends' official *Trending Now* feed for Thailand into a local DuckDB
database, classifies topics into Products, Services, Trends & interests and Travel with transparent
rules, and presents them in a Streamlit/Plotly dashboard together with the keyword history imported
from Google Trends Explore exports. Every number shown traces back to a stored raw source payload
or file (with its SHA-256), and every feature carries an evidence status (Validated / Experimental /
Insufficient data / Unavailable). Where the data cannot support a claim (age, gender, sales, a
popularity ranking), the dashboard says so instead of estimating.

Skills shown: data ingestion with provenance and deduplication, schema migrations, data-quality
checks, time-series statistics, rule-based text classification for Thai, privacy-aware display,
dashboard design, and test-driven development (480+ offline tests). Total cost: 0 THB.

## Quick start (Windows / macOS / Linux, zero cost)

Requires [uv](https://docs.astral.sh/uv/) (it downloads Python if needed).

```bash
git clone <this repo> nextrend && cd nextrend
uv sync --extra dashboard
```

PowerShell (Windows):

```powershell
$env:NEXTREND_DATA_DIR = "data/validation"
uv run nextrend trending fetch      # fetch Thailand's current trending list (at most every 10 min)
uv run nextrend dashboard           # opens http://127.0.0.1:8501
```

bash / zsh:

```bash
export NEXTREND_DATA_DIR=data/validation
uv run nextrend trending fetch
uv run nextrend dashboard
```

The database is created on the first fetch. In the dashboard, press **อัปเดตตอนนี้** on the home page (สำรวจเทรนด์)
to fetch a new list. `uv run nextrend trending show` prints the latest list in the terminal.

## Pages

The interface is in Thai and built for people with no analytics background. The home page asks
**อยากรู้ว่าช่วงนี้อะไรฮิต?** and offers four questions; live results are always shown below them.

| Navigation | What it shows |
|---|---|
| **สำรวจเทรนด์** (home) | Four question buttons: ตอนนี้คนไทยกำลังสนใจอะไร? / สินค้าอะไรที่กำลังฮิต? / บริการอะไรที่คนกำลังสนใจ? / สถานที่ท่องเที่ยวไหนกำลังฮิต?, each with how many topics it has. Topic cards (approximate searches, start time, category, source) with a “ดูรายละเอียด” button that opens a details dialog: why it is listed, what Google measured, the history NexTrend recorded, links to Google News and Google Trends, and limitations. Time filter (ล่าสุด / 24 ชั่วโมง / 7 วัน), update time and the Refresh button (อัปเดตตอนนี้). A question with no matching topics says so and offers the past week or all topics |
| **แนวโน้มย้อนหลัง** | Search-interest history of imported keywords, with a one-sentence plain-Thai summary; statistics in an expert expander |
| **เกี่ยวกับข้อมูล** | Where the data comes from, what the numbers mean, how categories work, what is not available (age, gender, other platforms, sales) and privacy |
| **เครื่องมือขั้นสูง** | Long-history stitching, data sources and quality, product signals (not yet enabled). These pages are in English |

| Trend Explorer | Data Sources & Quality |
|---|---|
| ![Trend Explorer](docs/screenshots/03-trend-explorer-desktop.png) | ![Sources](docs/screenshots/05-sources-quality-desktop.png) |

Screenshots of the home page show live Google titles, which can include people's
names, so they are kept local (git-ignored) rather than committed. Run the dashboard to see them.

## Data sources

| Source | Status | How |
|---|---|---|
| Google Trends Trending Now (Thailand) | ✅ **live**, official RSS feed, no key | `trending fetch` or the Refresh button; at most every 10 minutes (D41) |
| Google Trends Explore | ✅ manual CSV import, live-validated on genuine Thailand exports | Export from trends.google.com with **Location = Thailand**, then `nextrend trends ...` |
| YouTube Data API v3 | ⏸ deferred: implemented but disabled, never live-verified | Not part of the MVP |
| TikTok Creative Center | ⛔ NO-GO for importer/API/scraping (D34) | Not connected |
| Shopee, Lazada, Instagram, Facebook, X, NSO, ETDA, tourism | ❌ not connected | No free, permitted access route |

## Known limitations and unavailable features

- **Not a popularity ranking.** *Position* is the order of Google's feed. Google does not document
  how it orders the feed, so NexTrend never calls it a rank. *Searches* are Google's approximate
  buckets (for example 500+), not exact counts.
- **Trending searches are not sales.** Nothing here measures best-selling products or purchases.
- **About 10 topics per fetch, and no history in the feed.** Longer periods ("Past 24 hours",
  "Past 7 days") combine the snapshots NexTrend has stored, so history grows only as you refresh.
  There is no automatic schedule.
- **Categories are experimental.** They come from generic keyword rules (`config/category_taxonomy.toml`).
  Many topics (teams, shows, names) stay Unknown rather than being forced into a category.
- **Age and gender: unavailable.** No connected source publishes a genuine demographic breakdown,
  so the home page offers no age or gender filter and explains why under "เกี่ยวกับข้อมูลนี้".
- **Platform:** only Google Trends is connected (shown as the source on the home page).
- **People's names:** topics matching a generic honorific pattern are hidden. Names written without
  an honorific can still appear as Google publishes them.
- **Product demand, opportunity scores and sales estimates stay Unavailable.** The search-intent
  evaluation behind them (Milestone 2) still needs human-labelled data to reach its 90% precision gate.

## Command reference

```bash
# Live trending (Google Trends Trending Now, Thailand)
uv run nextrend trending fetch                    # exit 0 stored/unchanged, 3 too soon, 2 feed error
uv run nextrend trending show

# Google Trends (manual exports from trends.google.com, Location = Thailand)
uv run nextrend trends import-timeseries path/to/multiTimeline.csv
uv run nextrend trends import-timeseries export.csv --geo TH          # file doesn't state location
uv run nextrend trends import-timeseries yt.csv --property youtube    # "YouTube Search" exports
uv run nextrend trends import-related relatedQueries.csv   # keyword/location/timeframe read from line 2
uv run nextrend trends import-related old.csv --keyword "ครีมกันแดด" --geo TH   # files without that line

# Seed topics (analyst-curated starting points in config/seed_topics.toml)
uv run nextrend seeds list
uv run nextrend seeds sync

# Live data validation (writes to a separate data/validation/ database + PASS/FAIL report)
uv run nextrend validate-live --trends-csv multiTimeline.csv --related-csv relatedQueries.csv

# Analytics (M2): intent labels, trend statistics, product signals (no query text is ever displayed)
uv run nextrend intent classify                   # label related queries (config/intent_rules.toml)
uv run nextrend intent report                     # label counts and demand share per keyword
uv run nextrend intent evaluate --gold gold.csv   # precision/recall vs. manual labels
uv run nextrend analyze                           # series statistics plus product signals
uv run nextrend signals --output signals.md       # demand_rising / attention_spike / stable / declining / insufficient
uv run nextrend history SERIES_A SERIES_B         # overlap-anchored joining of two exports (or refusal)

# History, quality, coverage
uv run nextrend runs
uv run nextrend quality-report --output data/processed/quality-report.md
uv run nextrend coverage

# Dashboard
uv run nextrend dashboard                         # local only: 127.0.0.1:8501, read-only
```

YouTube commands exist but refuse with a "deferred" message unless `NEXTREND_ENABLE_YOUTUBE=1` and a
free API key are set in a git-ignored `.env` (see `.env.example`; never add a billing account).

## Data integrity and privacy rules

- **Real data only.** Production tables are filled only by real exports and API/feed responses.
  Synthetic fixtures live in `tests/fixtures/`, are named `synthetic_*`, and the CLI refuses them.
- **Raw payloads are kept.** Every Trending Now response is stored with its SHA-256; identical
  responses are not stored twice; a failed fetch is recorded and never deletes data.
- **Google Trends values are 0–100 relative indices, not search volumes.** Each export is
  normalised on its own and stored as its own series; independently normalised series are never
  concatenated.
- **No age or gender inference.**
- **Read-only dashboard.** Only the separate `trending fetch` process writes to the database.
- **Local only.** The dashboard binds to 127.0.0.1, sends no usage statistics and loads bundled fonts
  (no external requests). Data folders and `.env` are git-ignored.

## Development

```bash
uv run pytest            # fully offline (synthetic fixtures and mocked responses; no network)
uv run ruff check .
uv run ruff format --check .
```

Project docs: `docs/development/` (plan, progress, decisions) and `docs/architecture/`
(data model, data sources, dashboard, design system).
