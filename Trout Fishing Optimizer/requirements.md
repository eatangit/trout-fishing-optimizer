# California Trout Fishing Optimizer — Requirements

## Overview
A data pipeline and dashboard that recommends the best days and locations to fish for trout in California, by combining stocking schedules, weather, barometric pressure, and scoring data. Built as a portfolio-quality project demonstrating Python, REST APIs, Pandas, PostgreSQL, ETL, AWS, Streamlit, and Git.

---

## Audience
Portfolio piece — showcase-quality, clean UI, well-documented codebase.

---

## Data Sources
| Source | API / Method | Notes |
|---|---|---|
| CDFW Stocking | Selenium scraper (nrm.dfg.ca.gov/fishplants) | No official API. JS-rendered table sorted newest-first. 30-day lookback default. |
| Weather + Pressure | Open-Meteo (free, no key) | Historical 30 days + 7-day forecast. Variables: temp min/max, precipitation, wind, cloud cover, surface pressure. |
| Geocoding | Open-Meteo geocoding API + county centroid fallback | Water body names resolved to lat/lon. County centroids used when API returns no CA result. |
| Historical Catch | TBD — read-only integration (e.g. iNaturalist) | Not yet implemented. Placeholder weight in scoring model. |

---

## Core Features
1. **Scraper** — Selenium scrapes CDFW stocking table, sorts newest-first, stops at 30-day cutoff
2. **Weather fetcher** — Open-Meteo pull per geocoded location; historical + forecast in one pass
3. **ETL transform** — Expands stocking week ranges to daily rows, derives pressure trend, joins on `(water_name, county, date)`, computes `days_since_stocked` and `days_until_stocked`
4. **Scoring model** — Weighted formula producing a 0–100 score per location+date
5. **Streamlit dashboard** — 4-tab UI: Rankings, Map, Trends, Location Detail

---

## Trout Behavior & Domain Knowledge

Understanding what actually drives trout feeding activity informs every scoring decision.

### Factor Priority (highest to lowest)
| Priority | Factor | Notes |
|---|---|---|
| 1 | Water temperature | Trout comfort zone: 50–65°F (10–18°C). Gaussian peak at 57°F (14°C). Outside range, activity drops sharply. |
| 2 | Recent stocking | CDFW put-and-take fisheries — recency and volume matter most. Exponential decay from stocking date. |
| 3 | Barometric pressure | Rising pressure = active feeding. Falling pressure before a storm = feeding spike then shutoff. Trend (±1 hPa/day) matters more than absolute value. |
| 4 | Cloud cover | Overcast (50–80%) outperforms bright sun — reduces glare, trout venture shallower. Gaussian peak at 65%. |
| 5 | Air temp trend | Warming days better than cooling; trout follow the thermocline. |
| 6 | Wind | High wind spooks fish and makes casting harder. |
| 7 | Lunar phase | Minor effect for freshwater trout (stronger in saltwater/tidal fishing). Deprioritized — not a primary signal. |

### Why lunar phase was deprioritized
Trout are sight feeders driven by light, temperature, and insect hatches — not tides. Lunar phase has weak correlation with freshwater trout catch rates. Can be added as a minor modifier later with a simple formula (no API needed).

### Saltwater vs. freshwater distinction
This project targets California inland trout stocked by CDFW — put-and-take freshwater fisheries. Lunar/tidal logic that applies to saltwater species does not transfer here.

---

## Scoring Model

Weighted formula producing a 0–100 composite score per `(water_name, county, date)`.

| Factor | Weight | Implementation |
|---|---|---|
| Stocking recency | 35% | `exp(-days_since_stocked / 14)` — day 0 = 1.0, day 14 = ~0.36 |
| Temperature | 30% | Gaussian peak at 14°C, sigma=5. Score from avg of daily min/max. |
| Pressure trend | 20% | rising=1.0, stable=0.5, falling=0.15, unknown=0.35 |
| Cloud cover | 15% | Gaussian peak at 65%, floor at 0.20 |

Scores computed for both past and forecast rows. Past rows enable future backtesting against catch data. Weights are fixed in v1 — user-tunable weights are a future enhancement.

---

## Tech Stack
| Layer | Tool | Status |
|---|---|---|
| Language | Python | Done |
| Scraping | Selenium + Chrome | Done |
| Data manipulation | Pandas | Done |
| Weather API | Open-Meteo | Done |
| Geocoding | Open-Meteo geocoding + county centroids | Done |
| ETL | `etl/transform.py` | Done |
| Scoring | `scoring/scorer.py` | Done |
| Dashboard | Streamlit + Plotly | Done |
| Database | PostgreSQL via Supabase | Done |
| ETL orchestration | AWS Lambda (scheduled daily) | Done |
| Storage | AWS S3 (raw data dumps) | Done |
| Version control | Git | Done |

---

## File Structure
```
scraper/
  cdfw_scraper.py       Selenium stocking scraper (run locally)
  weather_fetcher.py    Open-Meteo weather + geocoding
etl/
  transform.py          Join, enrich, derive features
scoring/
  scorer.py             Weighted 0-100 score model
dashboard/
  app.py                Streamlit 4-tab dashboard (reads from Supabase)
db/
  schema.sql            PostgreSQL schema — 3 tables: stocking, weather, fishing_scores
  loader.py             Loads CSVs into Supabase via SQLAlchemy + psycopg2
  s3_uploader.py        Uploads raw + scored CSVs to AWS S3
lambda_handler.py       AWS Lambda entry point — orchestrates full pipeline
data/
  raw/                  Stocking + weather CSVs, geocode cache
  processed/            Joined ETL output
  scored/               Final scored output
requirements.txt        Local dev dependencies (includes Selenium)
requirements-lambda.txt Lambda-only dependencies (excludes Selenium)
```

---

## ETL Pipeline (High Level)
1. **Extract** — Scrape CDFW locally (Selenium) + Lambda fetches Open-Meteo weather via API
2. **Transform** — Expand weeks to days, derive pressure trend, join datasets
3. **Load** — Store processed data in Supabase PostgreSQL
4. **Score** — Apply weighted formula, rank spots for next 7 days
5. **Serve** — Streamlit dashboard reads live from `fishing_scores` table
6. **Archive** — Raw + scored CSVs uploaded to S3 after each run

---

## Dashboard — Tabs
| Tab | Contents |
|---|---|
| Rankings | Top 25 locations bar chart + sortable detail table |
| Map | Scatter map, bubble size + color = score |
| Trends | Score-over-time lines for top 8 locations + factor heatmap |
| Location Detail | Full history + forecast, stocking event markers, weather table |

**Sidebar filters:** county, date range, minimum score threshold.

### Dashboard fixes applied
- **Forecast date filtering** — forecast line only shows dates ≥ today. Past "forecast" rows (days already elapsed) are reclassified to the past trace.
- **Graph gap fix** — first forecast point is appended to the past trace so the two lines connect at today's dashed line with no gap.

---

## PostgreSQL / Supabase Integration

### What's built
- `db/schema.sql` — three tables: `stocking`, `weather`, `fishing_scores`. Unique constraints + indexes defined. Applied manually via Supabase SQL Editor.
- `db/loader.py` — loads latest CSVs into Supabase via SQLAlchemy + psycopg2.
  - `create_tables()` — applies schema.sql (IF NOT EXISTS)
  - `_truncate_and_load()` — truncates table then reloads in 500-row batches
  - `load_stocking()`, `load_weather()`, `load_scores()`
- `dashboard/app.py` — reads directly from `fishing_scores` table via `pd.read_sql`. Cache TTL: 1 hour.

### Connection
- Provider: Supabase (free tier hosted PostgreSQL)
- Connection string in `.env` as `DATABASE_URL` (excluded from git)
- Uses **Transaction pooler** on port 6543 with `sslmode=require`
  - Format: `postgresql+psycopg2://postgres.[project-ref]:[password]@aws-0-us-west-2.pooler.supabase.com:6543/postgres?sslmode=require`
  - Transaction pooler required for Lambda (direct connection resolves to IPv6 which Lambda does not support)
- DNS workaround in `get_engine()` (Google DNS fallback) — needed on UCSD network for local runs

### Known issues / resolved
1. **UCSD network blocks port 5432** — Supabase hostnames don't resolve on campus DNS. Workaround: use personal hotspot for local runs. Lambda is unaffected.
2. **Direct connection fails from Lambda** — Supabase direct connection URL resolves to IPv6; Lambda only supports IPv4 outbound. Fix: use Transaction pooler URL (port 6543).
3. **Row-by-row inserts too slow** — replaced with TRUNCATE + bulk reload strategy.
4. **Bulk upsert via temp table timed out** — Supabase free tier `statement_timeout` too short. Strategy abandoned in favour of TRUNCATE + reload.
5. **`create_tables` timeout** — Fixed by running `db/schema.sql` manually in Supabase SQL Editor instead of via code.

---

## AWS S3 Integration

### What's built
- `db/s3_uploader.py` — uploads latest stocking, weather, and scored CSVs to S3 after each pipeline run.
- S3 key structure:
  ```
  raw/stocking/YYYY-MM-DD/<filename>
  raw/weather/YYYY-MM-DD/<filename>
  scored/YYYY-MM-DD/<filename>
  raw/geocode_cache.csv   (persisted across runs)
  ```

### Configuration
- Bucket: defined in `.env` as `AWS_S3_BUCKET`
- Local runs use `AWS_ACCESS_KEY_ID` + `AWS_SECRET_ACCESS_KEY` from `.env`
- Lambda uses IAM role with `AmazonS3FullAccess` — no credentials needed in env vars

---

## AWS Lambda Integration

### What's built
- `lambda_handler.py` — full pipeline orchestrator. Entry point: `lambda_handler.handler`
- Steps: download stocking CSV from S3 → fetch weather → ETL → score → load DB → upload to S3
- Uses `/tmp` for all file I/O (only writable path in Lambda)
- Module-level path constants monkey-patched to `/tmp` before each step

### Deployment
- Runtime: Python 3.12
- Memory: 512 MB, Timeout: 5 min
- Deployment package built with Linux-compatible wheels (`--platform manylinux2014_x86_64`)
- Deployed via S3 (zip exceeds 50MB direct upload limit)
- Schedule: EventBridge `cron(0 8 * * ? *)` — runs daily at 8am UTC

### Scraper note
Selenium cannot run in Lambda (no Chrome). `cdfw_scraper.py` is run locally. The resulting stocking CSV is uploaded to S3, where Lambda picks it up for the rest of the pipeline.

### Lambda environment variables
| Key | Notes |
|---|---|
| `DATABASE_URL` | Supabase Transaction pooler connection string |
| `AWS_S3_BUCKET` | S3 bucket name |
| `AWS_ACCESS_KEY_ID` | Not set — IAM role used instead |
| `AWS_SECRET_ACCESS_KEY` | Not set — IAM role used instead |
| `AWS_REGION` | Not set — reserved by Lambda |

---

## Out of Scope (v1)
- Historical catch data integration (iNaturalist) — placeholder in scoring model
- User-submitted catch reports
- User authentication
- Mobile app
- ML-based scoring model
- Real-time streaming
- Species beyond trout
- Regions outside California
