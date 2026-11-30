-- India Grid & Renewable Energy Pulse
-- 001_schemas.sql : schemas and tables (safe to re-run)
--
-- core : dimensions
-- hot  : detail data, rolling 5-year window (see pipeline/config.py HOT_YEARS)
-- mart : summaries, kept forever
-- ops  : pipeline run log

SET client_min_messages = warning;

CREATE SCHEMA IF NOT EXISTS core;
CREATE SCHEMA IF NOT EXISTS hot;
CREATE SCHEMA IF NOT EXISTS mart;
CREATE SCHEMA IF NOT EXISTS ops;

-- ---------------------------------------------------------------- core

CREATE TABLE IF NOT EXISTS core.dim_energy_hub (
    hub_id             smallint PRIMARY KEY,
    hub_name           text        NOT NULL UNIQUE,
    state              text        NOT NULL,
    energy_type        text        NOT NULL CHECK (energy_type IN ('solar', 'wind', 'hybrid')),
    lat                numeric(7,4) NOT NULL,
    lon                numeric(7,4) NOT NULL,
    coords_verified    boolean     NOT NULL DEFAULT false,
    capacity_solar_mw  numeric,
    capacity_wind_mw   numeric,
    capacity_source    text,
    capacity_as_of     date,
    created_at         timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS core.dim_state (
    state_code  text PRIMARY KEY,
    state_name  text NOT NULL UNIQUE,
    region      text NOT NULL CHECK (region IN ('Northern', 'Western', 'Southern', 'Eastern', 'North-Eastern')),
    psp_name    text            -- name exactly as printed in the Grid-India PSP report (filled on Day 3)
);

CREATE TABLE IF NOT EXISTS core.dim_date (
    date_key       date PRIMARY KEY,
    year           smallint NOT NULL,
    month          smallint NOT NULL,
    month_name     text     NOT NULL,
    day_of_month   smallint NOT NULL,
    iso_dow        smallint NOT NULL,          -- 1 = Monday ... 7 = Sunday
    is_weekend     boolean  NOT NULL,
    fy_start_year  smallint NOT NULL,          -- Indian FY starts 1 April
    fy_label       text     NOT NULL,          -- e.g. FY2026-27
    fy_quarter     smallint NOT NULL,          -- Q1 = Apr-Jun
    season         text     NOT NULL           -- IMD seasons
        CHECK (season IN ('Winter', 'Pre-monsoon', 'Monsoon', 'Post-monsoon'))
);

-- ---------------------------------------------------------------- hot (5-year rolling)

CREATE TABLE IF NOT EXISTS hot.fact_hourly_hub_weather (
    hub_id         smallint    NOT NULL REFERENCES core.dim_energy_hub (hub_id),
    ts_ist         timestamptz NOT NULL,
    ghi_wm2        real,
    dni_wm2        real,
    cloud_pct      real,
    temp_c         real,
    wind_100m_ms   real,
    solar_cf       real,        -- weather-based capacity-factor proxy, 0-1
    wind_cf        real,        -- weather-based capacity-factor proxy, 0-1
    source         text NOT NULL DEFAULT 'forecast',   -- 'archive' (ERA5 reanalysis) or 'forecast'
    loaded_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (hub_id, ts_ist)
);
CREATE INDEX IF NOT EXISTS ix_hourly_ts ON hot.fact_hourly_hub_weather (ts_ist);

CREATE TABLE IF NOT EXISTS hot.fact_daily_grid_state (
    report_date          date NOT NULL,
    state_code           text NOT NULL REFERENCES core.dim_state (state_code),
    max_demand_met_mw    real,
    shortage_at_peak_mw  real,
    energy_met_mu        real,
    energy_shortage_mu   real,
    loaded_at            timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (report_date, state_code)
);

-- ---------------------------------------------------------------- mart (forever)

CREATE TABLE IF NOT EXISTS mart.agg_daily_hub (
    day              date     NOT NULL,
    hub_id           smallint NOT NULL REFERENCES core.dim_energy_hub (hub_id),
    avg_ghi_wm2      real,
    peak_ghi_wm2     real,
    sun_hours        smallint,             -- hours with GHI >= 120 W/m2
    avg_wind_ms      real,
    max_wind_ms      real,
    est_solar_mwh    real,
    est_wind_mwh     real,
    capacity_factor  real,
    hours_count      smallint NOT NULL,    -- completeness check before any purge
    updated_at       timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (day, hub_id)
);

CREATE TABLE IF NOT EXISTS mart.agg_daily_grid_india (
    report_date             date PRIMARY KEY,
    max_demand_met_mw       real,
    evening_peak_demand_mw  real,
    peak_shortage_mw        real,
    energy_met_mu           real,
    hydro_mu                real,
    wind_mu                 real,
    solar_mu                real,
    energy_shortage_mu      real,
    loaded_at               timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS mart.agg_monthly_grid_state (
    month               date NOT NULL,     -- first day of the month
    state_code          text NOT NULL REFERENCES core.dim_state (state_code),
    avg_max_demand_mw   real,
    peak_demand_mw      real,
    total_energy_mu     real,
    total_shortage_mu   real,
    days_reported       smallint NOT NULL,
    updated_at          timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (month, state_code)
);

-- ---------------------------------------------------------------- ops

CREATE TABLE IF NOT EXISTS ops.etl_run_log (
    run_id        bigserial PRIMARY KEY,
    job           text        NOT NULL,
    started_at    timestamptz NOT NULL DEFAULT now(),
    finished_at   timestamptz,
    status        text        NOT NULL DEFAULT 'running'
        CHECK (status IN ('running', 'success', 'failed', 'partial')),
    rows_loaded   integer DEFAULT 0,
    rows_rolled   integer DEFAULT 0,
    rows_deleted  integer DEFAULT 0,
    message       text
);
