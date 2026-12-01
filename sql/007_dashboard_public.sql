-- India Grid & Renewable Energy Pulse
-- 007_dashboard_public.sql (safe to re-run)
--
-- Data Studio's PostgreSQL connector only lists the `public` schema, so the
-- dashboard reads `public.dash_*` views. Plain snake_case names: the PostgreSQL connector breaks on quoted
-- names with spaces or brackets; readable labels are set in the report.
-- The read-only role `looker_ro` (created via the Neon console/API, not here)
-- can read these views and nothing else.

SET client_min_messages = warning;

DROP VIEW IF EXISTS public.dash_hub_daily, public.dash_grid_daily, public.dash_grid_region,
    public.dash_proxy_vs_actual, public.dash_state_monthly, public.dash_hourly_7d,
    public.dash_pipeline_runs, public.dash_dq_latest, public.dash_data_freshness;

CREATE VIEW public.dash_grid_daily AS
SELECT report_date                       AS date,
       fy_label                          AS financial_year,
       season                            AS season,
       CASE WHEN max_demand_met_mw >= 50000 THEN max_demand_met_mw END AS peak_demand_met_mw,
       peak_7d_avg_mw                    AS peak_demand_7d_avg_mw,
       peak_shortage_mw                  AS peak_shortage_mw,
       energy_met_mu                     AS energy_met_mu,
       energy_shortage_mu                AS energy_shortage_mu,
       coal_mu AS coal_mu, hydro_mu AS hydro_mu, nuclear_mu AS nuclear_mu, gas_mu AS gas_mu,
       solar_mu AS solar_mu, wind_mu AS wind_mu, res_mu AS renewables_mu,
       total_gen_mu                      AS total_generation_mu,
       freq_in_band_pct                  AS frequency_in_band_pct,
       source                            AS source,
       round((100 * res_share)::numeric, 2)   AS renewable_share_pct,
       round((100 * solar_share)::numeric, 2) AS solar_share_pct,
       round((100 * wind_share)::numeric, 2)  AS wind_share_pct,
       round((100 * coal_share)::numeric, 2)  AS coal_share_pct
FROM mart.vw_grid_daily;

CREATE VIEW public.dash_hub_daily AS
SELECT day                     AS date,
       fy_label                AS financial_year,
       season                  AS season,
       month_name              AS month,
       hub_name                AS hub,
       hub_short_name          AS hub_short,   -- table label; full name in `hub`
       state                   AS state,
       energy_type             AS type,
       grid_region             AS grid_region,
       lat_lon                 AS location,
       capacity_mw             AS capacity_mw,
       est_solar_mwh           AS est_solar_mwh,
       est_wind_mwh            AS est_wind_mwh,
       est_mwh                 AS est_output_mwh,
       capacity_factor         AS capacity_factor,
       avg_cf_30d              AS avg_cf_30d,
       cf_vs_30d               AS cf_vs_30d_avg,
       cf_zscore               AS z_score,
       stress_flag::int        AS stress_day,
       avg_ghi_wm2             AS avg_sunlight_wm2,
       avg_wind_ms             AS avg_wind_100m_ms
FROM mart.vw_hub_daily;

CREATE VIEW public.dash_proxy_vs_actual AS
SELECT day                 AS date,
       fy_label            AS financial_year,
       season              AS season,
       region_name         AS region,
       est_wind_gwh        AS est_wind_at_hubs_gwh,
       reported_wind_gwh   AS reported_regional_wind_gwh,
       est_solar_gwh       AS est_solar_at_hubs_gwh,
       reported_solar_gwh  AS reported_regional_solar_gwh
FROM mart.vw_proxy_vs_actual;

CREATE VIEW public.dash_dq_latest AS
SELECT check_name  AS check_name,
       status      AS status,
       observed    AS observed,
       detail      AS detail,
       run_at_ist  AS checked_at_ist
FROM ops.vw_latest_dq;

CREATE VIEW public.dash_data_freshness AS
SELECT dataset      AS dataset,
       latest_date  AS latest_date,
       oldest_date  AS oldest_date,
       rows_held    AS rows_held
FROM ops.vw_data_freshness;

CREATE VIEW public.dash_pipeline_runs AS
SELECT job AS job, status AS status, started_ist AS started_ist, seconds AS seconds,
       rows_loaded AS rows_loaded, rows_deleted AS rows_deleted, message AS message
FROM ops.vw_latest_runs;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'looker_ro') THEN
        GRANT USAGE ON SCHEMA public TO looker_ro;
        GRANT SELECT ON public.dash_grid_daily, public.dash_hub_daily, public.dash_proxy_vs_actual,
                        public.dash_dq_latest, public.dash_data_freshness, public.dash_pipeline_runs
            TO looker_ro;
    END IF;
END $$;
