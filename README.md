# India Grid & Renewable Energy Pulse

A self-running data pipeline that tracks **solar and wind potential at 8 of India's largest renewable-energy hubs** and compares it with **Grid-India's daily power demand and generation**. It refreshes every morning and runs entirely on free tiers.

[![Tests](https://github.com/Vinay-Saw/india-grid-pulse/actions/workflows/tests.yml/badge.svg)](https://github.com/Vinay-Saw/india-grid-pulse/actions/workflows/tests.yml)
[![Daily ETL](https://github.com/Vinay-Saw/india-grid-pulse/actions/workflows/etl_daily.yml/badge.svg)](https://github.com/Vinay-Saw/india-grid-pulse/actions/workflows/etl_daily.yml)

> Status: **Day 6 — live dashboard.** Pipeline, 5-year retention, data-quality checks and a 3-page Data Studio (Looker Studio) report are running. **[Open the live dashboard](https://datastudio.google.com/reporting/18b32a2e-030b-4ea9-91ba-d4b1ffcf4106)**.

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
  - `grid-india`: the spreadsheet downloaded and parsed directly (`pipeline.extract_grid direct`), run twice a day from a machine in India: your own Windows PC ([setup guide](docs/local-pc.md)) or a free Oracle Cloud server ([setup guide](docs/india-server.md)). These rows always win.
  - `mirror:grid-sentinel`: the same reports already parsed to CSV by the MIT-licensed [Grid-Sentinel](https://github.com/HalcyonVector/Grid-Sentinel) project. Used for history (Dec 2018 onward) and as a daily fallback from GitHub.
- **Parser:** label-based, not position-based, so it handles the layout drift between 2023 and 2026 reports (tested on both, `tests/fixtures/psp/`).
- **Names change over time** ("Railways_NR ISTS" became "Bulk Consumer_NR ISTS"; DD and DNH merged in June 2022; J&K and Ladakh are one line). Names resolve through `core.dim_state_alias`. An unknown entity is added automatically with the region of the row above it, and is logged.

## Transform, retention and data quality

The daily run ends with three steps, all logged to `ops.etl_run_log`:

1. **Summaries** (`pipeline.transform`, SQL in `sql/005_transform.sql`). `mart.refresh_agg_daily_hub()` turns hourly weather into a daily row per hub with **estimated MWh** = Σ hourly capacity factor × the capacity **in effect that day** (`core.hub_capacity`, sourced, e.g. Khavda 551 MW in Feb 2024 → 9.5 GW in Jul 2026). `mart.refresh_agg_monthly_grid_state()` builds monthly state totals. Both are incremental: they only re-summarise days or months whose detail rows changed, so any backfill is picked up automatically. `--full` rebuilds everything.
2. **Retention** (`pipeline.retention`). Rows older than 5 years are written to `archive/<table>/<YYYY-MM>.csv.gz` and committed to this repo, then deleted from Neon, but only when the summary matches the detail (same hour or day count) and the archive file holds exactly the same rows. Weather expires by whole day, state rows by whole month, so a summary is never rebuilt from partly deleted data.
3. **Data-quality checks** (`ops.run_dq_checks()`, logged to `ops.dq_check_log`): weather freshness and completeness, physical value ranges, grid freshness, regions summing to the All-India total, plausible peak demand, every day summarised, states per day. Any `fail` turns the workflow red (GitHub emails the owner); `warn` does not.

**Wind calibration.** The generic power curve on ERA5 100 m wind under-reads real turbines, so daily MWh uses `wind_cf_scale = 1.80` (`core.model_param`), chosen so the 5-year mean across the two wind hubs matches India's 2024 wind capacity factor (≈ 21.5%: 90.73 TWh from 48.16 GW). Hourly rows keep the raw, unscaled proxy.

**Known limitation.** North-west wind speeds in the weather data fall about 15–20% between FY2022-23 and FY2025-26 (Jaisalmer, Bhadla, Khavda; southern Muppandal is stable). Reported Northern-region wind generation also dipped in FY2024-25, so part of it is real, but the cubic power curve amplifies it near cut-in speed: Jaisalmer's estimated capacity factor drops from 21% to 8%. Treat wind estimates as an index of conditions, not metered output.

## Dashboard

**Live report:** https://datastudio.google.com/reporting/18b32a2e-030b-4ea9-91ba-d4b1ffcf4106 (view-only, refreshes every 12 hours)

Built in Data Studio (formerly Looker Studio) on the `public.dash_*` views (`sql/006_views.sql`, `sql/007_dashboard_public.sql`). It connects as a **read-only role** (`looker_ro`: SELECT on the dashboard views only, no access to raw tables), and data freshness is 12 hours.

Layout: 1600 × 1000 canvas with a left sidebar (page buttons with icons; the current page is highlighted), a header with a date-range control, and white cards on a light-blue background. Hub tables use the short hub names listed under [Hub names](#hub-names). Icons and the header artwork are PNGs in [`docs/img/dashboard-icons/`](docs/img/dashboard-icons/) (Tabler, MIT; Material Design Icons, Apache 2.0), loaded by the report from this repo, so keep their file names unchanged.

| Page | What it shows |
| --- | --- |
| National pulse | Highest peak demand, energy met, renewable and solar share; daily peak demand with a 7-day average (window function); generation mix by financial year |
| Renewable hubs | Map of the 8 hubs sized by installed capacity; capacity factor and stress days per hub; seasonality by IMD season; grid-stress alerts (hub-days below 70% of their trailing 30-day capacity factor) |
| Model check & pipeline health | Weather-estimated wind at hub sites against Grid-India reported regional wind (monthly); the latest automated data-quality checks |

![National pulse](docs/img/dashboard-national.jpg)
![Renewable hubs](docs/img/dashboard-hubs.jpg)
![Model check and pipeline health](docs/img/dashboard-model-check.jpg)

## Hub names

Dashboard tables show a short name (`core.dim_energy_hub.hub_short_name`, exposed as `hub_short` in `public.dash_hub_daily`) so the columns stay narrow. The full name stays in `hub_name` / `hub`. Short names are seeded in `sql/002_dims.sql`, only fill blanks (an edited name is kept), and must be unique.

| ID | Short name (dashboard) | Full name | State | Type |
| --- | --- | --- | --- | --- |
| 1 | Bhadla | Bhadla Solar Park | Rajasthan | solar |
| 2 | Khavda | Khavda RE Park | Gujarat | hybrid |
| 3 | Charanka | Charanka Solar Park | Gujarat | solar |
| 4 | Pavagada | Pavagada Solar Park | Karnataka | solar |
| 5 | Kurnool | Kurnool Ultra Mega Solar Park | Andhra Pradesh | solar |
| 6 | Rewa | Rewa Ultra Mega Solar | Madhya Pradesh | solar |
| 7 | Muppandal | Muppandal wind cluster | Tamil Nadu | wind |
| 8 | Jaisalmer | Jaisalmer wind cluster | Rajasthan | wind |

## Data model

| Schema | Table | Grain |
| --- | --- | --- |
| core | `dim_energy_hub` | hub (full name + short display name) |
| core | `dim_state`, `dim_state_alias` | state / UT / grid entity, with region; PSP name aliases |
| core | `dim_region` | NR, WR, SR, ER, NER |
| core | `dim_date` | day, 2020–2035 (Indian FY, IMD season) |
| hot | `fact_hourly_hub_weather` | hub × hour |
| hot | `fact_daily_grid_state` | state / grid entity × day |
| mart | `agg_daily_hub` | hub × day: weather, capacity in effect, estimated MWh |
| mart | `agg_daily_grid_india` | day (from Dec 2018) |
| mart | `agg_daily_grid_region` | region × day (from Dec 2018) |
| mart | `agg_monthly_grid_state` | state × month |
| core | `hub_capacity`, `model_param` | installed MW over time (sourced); model constants |
| ops | `etl_run_log`, `dq_check_log` | pipeline runs; data-quality results |

## Repository layout

```
.github/workflows/   etl_daily (06:17 IST), weather_backfill, grid_backfill, db_setup, tests
pipeline/            extract_weather, extract_grid, transform, retention, quality_checks
tests/               pytest suite (runs against a throwaway Postgres in CI)
scripts/setup_db.py  Applies every file in sql/ in order (safe to re-run)
sql/                 001 schemas, 002 seeds, 003 capacity factor, 004 grid, 005 summaries + checks
archive/             hourly/ and grid_state/ monthly CSV.gz, written before any purge
heartbeat.json       last successful daily run (also keeps the schedule alive)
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
- [x] Day 4 — rollup, retention, quality checks
- [x] Day 5 — scheduled GitHub Actions pipeline
- [x] Day 6 — Data Studio (Looker Studio) dashboard
- [ ] Day 7 — write-up and screenshots

## Notes

- Hub output figures are **weather-based estimates**, not metered generation.
- Hub coordinates are each park's representative point from its Wikipedia infobox (sources listed in `sql/002_dims.sql`).
- Weather data by [Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0). Grid data from Grid-India (NLDC) daily Power Supply Position reports; history via the MIT-licensed Grid-Sentinel project.

## License

MIT
