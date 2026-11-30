# India Grid & Renewable Energy Pulse

A self-running data pipeline that tracks **solar and wind potential at 8 of India's largest renewable-energy hubs** and compares it with **Grid-India's daily power demand and generation**. It refreshes every morning and runs entirely on free tiers.

> Status: **Day 1 — database foundations.** The daily pipeline and dashboard are in progress (see [Roadmap](#roadmap)).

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

## Data model

| Schema | Table | Grain |
| --- | --- | --- |
| core | `dim_energy_hub` | hub |
| core | `dim_state` | state / UT, with grid region |
| core | `dim_date` | day, 2020–2035 (Indian FY, IMD season) |
| hot | `fact_hourly_hub_weather` | hub × hour |
| hot | `fact_daily_grid_state` | state × day |
| mart | `agg_daily_hub` | hub × day |
| mart | `agg_daily_grid_india` | day |
| mart | `agg_monthly_grid_state` | state × month |
| ops | `etl_run_log` | pipeline run |

## Repository layout

```
.github/workflows/   GitHub Actions (db_setup.yml now; daily ETL on Day 5)
pipeline/            Python package: config, database helpers, extract/load/rollup (coming)
scripts/setup_db.py  Applies every file in sql/ in order (safe to re-run)
sql/                 001_schemas.sql, 002_dims.sql, views later
archive/hourly/      Monthly CSV.gz backups written before any purge
```

## Setup

1. Create a free [Neon](https://neon.com) project and copy its connection string.
2. In this repo: **Settings → Secrets and variables → Actions → New repository secret**, name `NEON_DATABASE_URL`.
3. **Actions → Database setup → Run workflow** to create all tables and seed the dimensions.

Local run (optional):

```bash
pip install -r requirements.txt
cp .env.example .env        # paste your connection string
python -m scripts.setup_db
```

## Roadmap

- [x] Day 1 — schemas, dimension tables, hub list, date dimension
- [ ] Day 2 — Open-Meteo extractor + 5-year backfill
- [ ] Day 3 — Grid-India PSP parser + backfill
- [ ] Day 4 — rollup, retention, quality checks
- [ ] Day 5 — scheduled GitHub Actions pipeline
- [ ] Day 6 — Looker Studio dashboard
- [ ] Day 7 — write-up and screenshots

## Notes

- Hub output figures are **weather-based estimates**, not metered generation.
- Hub coordinates are each park's representative point from its Wikipedia infobox (sources listed in `sql/002_dims.sql`).
- Weather data by [Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0). Grid data from Grid-India daily Power Supply Position reports.

## License

MIT
