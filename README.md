# India Grid & Renewable Energy Pulse

A self-running data pipeline that tracks **solar and wind potential at 8 of India's largest renewable-energy hubs** and compares it with **Grid-India's daily power demand and generation**. It refreshes every morning and runs entirely on free tiers.

[![Tests](https://github.com/Vinay-Saw/india-grid-pulse/actions/workflows/tests.yml/badge.svg)](https://github.com/Vinay-Saw/india-grid-pulse/actions/workflows/tests.yml)
[![Daily ETL](https://github.com/Vinay-Saw/india-grid-pulse/actions/workflows/etl_daily.yml/badge.svg)](https://github.com/Vinay-Saw/india-grid-pulse/actions/workflows/etl_daily.yml)

> Status: **Day 3 — weather and Grid-India data loading daily.** Rollups and the dashboard are in progress (see [Roadmap](#roadmap)).

## Architecture

```mermaid
flowchart LR
    OM[Open-Meteo API<br/>hourly GHI, wind, cloud] --> JOB
    GI[Grid-India PSP report<br/>daily demand, solar, wind] --> JOB
    subgraph JOB["GitHub Actions, daily 06:17 IST"]
        E[Extract and upsert] --> R[Rollup to daily summary] --> Q[Quality checks] --> A[Archive old rows] --> P[Purge rows older than 5 years] --> L[Log run]
    end
    E --> HOT[(hot schema<br/>detail, rolling 5 years)]
    R --> MART[(mart schema<br/>summaries, forever)]
    A --> REPO[archive/ in this repo]
    MART --> LS[Looker Studio dashboard]
```

| Layer | Tool | Free tier used |
| --- | --- | --- |
| Database | Neon Postgres | 1 GB storage, 100 CU-hours/month per project |
| Scheduler + ETL | GitHub Actions | Free for public repositories |
| Weather data | Open-Meteo | Free, non-commercial, CC BY 4.0 |
| Grid data | Grid-India daily PSP reports | Public PDFs |
| Dashboard | Looker Studio | Free |

## Data lifecycle

- **Detail** (`hot` schema): hourly weather per hub and daily state-level grid figures, kept for a **rolling 5 years** (~350,000 hourly rows, ~70 MB).
- **Summaries** (`mart` schema): daily hub metrics, All-India daily grid figures and monthly state figures, **kept forever**.
- Each run re-summarises the last 3 days. Detail older than 5 years is archived to `archive/hourly/` and then deleted, **only if its summary is complete** (at least 20 of 24 hours present).
- Every load is an upsert, so any run can be repeated safely.

## Weather pipeline

- **Backfill:** 5 years of hourly ERA5 reanalysis from the Open-Meteo archive, one request per hub per calendar year (about 40 requests, paced to stay well inside the free-tier rate limits). Chunks already loaded are skipped, so a re-run resumes where it stopped.
- **Daily run:** the last 7 days and today's finished hours from the forecast API (one day further back than the ~6-day ERA5 delay, so no gap), plus a re-pull of days 14 to 6 ago from the archive. ERA5 rows always replace forecast rows, so history ends up as one consistent source (`source` column).
- **Wind at 100 m:** read directly from ERA5. The forecast API has no 100 m level, so the daily value is the mean of 80 m and 120 m.
- **Output proxy:** each hour stores a capacity factor (0 to 1), not MW. Solar = GHI / 1000 W/m² × 0.80 performance ratio. Wind = a generic power curve (cut-in 3 m/s, rated 12 m/s, cut-out 25 m/s). MW is computed later as capacity factor × the capacity installed on that date, because capacity changes over time (Khavda grew from zero within the window).

## Grid pipeline

Grid-India publishes a daily **Power Supply Position (PSP)** spreadsheet: demand met, shortages, and hydro / wind / solar generation for All-India and each region, plus demand and energy for every state and large grid entity.

- **Access problem:** Grid-India's servers refuse connections from outside India, and that includes GitHub's runners (tested: the old `report.grid-india.in` host no longer resolves, and `grid-india.in` resets the connection). So there are two sources, recorded in a `source` column:
  - `grid-india`: the spreadsheet downloaded and parsed directly (`pipeline.extract_grid direct`), run twice a day from a free Oracle Cloud server in India ([setup guide](docs/india-server.md)). These rows always win.
  - `mirror:grid-sentinel`: the same reports already parsed to CSV by the MIT-licensed [Grid-Sentinel](https://github.com/HalcyonVector/Grid-Sentinel) project. Used for history (Dec 2018 onward) and as a daily fallback from GitHub.
- **Parser:** label-based, not position-based, so it handles the layout drift between 2023 and 2026 reports (tested on both, `tests/fixtures/psp/`).
- **Names change over time** ("Railways_NR ISTS" became "Bulk Consumer_NR ISTS"; DD and DNH merged in June 2022; J&K and Ladakh are one line). Names resolve through `core.dim_state_alias`. An unknown entity is added automatically with the region of the row above it, and is logged.

## Data model

| Schema | Table | Grain |
| --- | --- | --- |
| core | `dim_energy_hub` | hub |
| core | `dim_state`, `dim_state_alias` | state / UT / grid entity, with region; PSP name aliases |
| core | `dim_region` | NR, WR, SR, ER, NER |
| core | `dim_date` | day, 2020–2035 (Indian FY, IMD season) |
| hot | `fact_hourly_hub_weather` | hub × hour |
| hot | `fact_daily_grid_state` | state / grid entity × day |
| mart | `agg_daily_hub` | hub × day |
| mart | `agg_daily_grid_india` | day (from Dec 2018) |
| mart | `agg_daily_grid_region` | region × day (from Dec 2018) |
| mart | `agg_monthly_grid_state` | state × month |
| ops | `etl_run_log` | pipeline run |

## Repository layout

```
.github/workflows/   etl_daily (06:17 IST), weather_backfill, grid_backfill, db_setup, tests
pipeline/            config, db helpers, extract_weather, extract_grid (rollup, retention coming)
tests/               pytest suite (runs against a throwaway Postgres in CI)
scripts/setup_db.py  Applies every file in sql/ in order (safe to re-run)
sql/                 001 schemas, 002 dimension seeds, 003 capacity-factor columns, 004 grid
archive/hourly/      Monthly CSV.gz backups written before any purge
```

## Setup

1. Create a free [Neon](https://neon.com) project and copy its connection string.
2. In this repo: **Settings → Secrets and variables → Actions → New repository secret**, name `NEON_DATABASE_URL`.
3. **Actions → Database setup → Run workflow** to create all tables and seed the dimensions.
4. **Actions → Weather backfill → Run workflow** (leave inputs blank) to load 5 years of hourly weather.
5. The **Daily ETL** workflow then runs on its own every morning at 06:17 IST.

Local run (optional):

```bash
pip install -r requirements.txt
cp .env.example .env        # paste your connection string
python -m scripts.setup_db
python -m pipeline.extract_weather daily

# tests (needs a scratch Postgres with sql/*.sql applied)
pip install -r requirements-dev.txt
TEST_DATABASE_URL=postgresql://... python -m pytest
```

## Roadmap

- [x] Day 1 — schemas, dimension tables, hub list, date dimension
- [x] Day 2 — Open-Meteo extractor + 5-year backfill
- [x] Day 3 — Grid-India PSP parser + backfill (mirror now; direct download from an India server next)
- [ ] Day 4 — rollup, retention, quality checks
- [ ] Day 5 — scheduled GitHub Actions pipeline
- [ ] Day 6 — Looker Studio dashboard
- [ ] Day 7 — write-up and screenshots

## Notes

- Hub output figures are **weather-based estimates**, not metered generation.
- Hub coordinates are each park's representative point from its Wikipedia infobox (sources listed in `sql/002_dims.sql`).
- Weather data by [Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0). Grid data from Grid-India (NLDC) daily Power Supply Position reports; history via the MIT-licensed Grid-Sentinel project.

## License

MIT
