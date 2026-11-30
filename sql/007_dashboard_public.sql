-- India Grid & Renewable Energy Pulse
-- 007_dashboard_public.sql (safe to re-run)
--
-- Data Studio's PostgreSQL connector only lists the `public` schema, so the
-- dashboard reads `public.dash_*` views. Column names are the chart labels.
-- The read-only role `looker_ro` (created via the Neon console/API, not here)
-- can read these views and nothing else.

SET client_min_messages = warning;

DROP VIEW IF EXISTS public.dash_hub_daily, public.dash_grid_daily, public.dash_grid_region,
    public.dash_proxy_vs_actual, public.dash_state_monthly, public.dash_hourly_7d,
    public.dash_pipeline_runs, public.dash_dq_latest, public.dash_data_freshness;

CREATE VIEW public.dash_grid_daily AS
SELECT report_date                       AS "Date",
       fy_label                          AS "Financial year",
       season                            AS "Season",
       CASE WHEN max_demand_met_mw >= 50000 THEN max_demand_met_mw END AS "Peak demand met (MW)",
       peak_7d_avg_mw                    AS "Peak demand, 7-day avg (MW)",
       peak_shortage_mw                  AS "Peak shortage (MW)",
       energy_met_mu                     AS "Energy met (MU)",
       energy_shortage_mu                AS "Energy shortage (MU)",
       coal_mu AS "Coal (MU)", hydro_mu AS "Hydro (MU)", nuclear_mu AS "Nuclear (MU)", gas_mu AS "Gas (MU)",
       solar_mu AS "Solar (MU)", wind_mu AS "Wind (MU)", res_mu AS "Renewables (MU)",
       total_gen_mu                      AS "Total generation (MU)",
       freq_in_band_pct                  AS "Frequency in band (%)",
       source                            AS "Source",
       round((100 * res_share)::numeric, 2)   AS "Renewable share (%)",
       round((100 * solar_share)::numeric, 2) AS "Solar share (%)",
       round((100 * wind_share)::numeric, 2)  AS "Wind share (%)",
       round((100 * coal_share)::numeric, 2)  AS "Coal share (%)"
FROM mart.vw_grid_daily;

CREATE VIEW public.dash_hub_daily AS
SELECT day                     AS "Date",
       fy_label                AS "Financial year",
       season                  AS "Season",
       month_name              AS "Month",
       hub_name                AS "Hub",
       state                   AS "State",
       energy_type             AS "Type",
       grid_region             AS "Grid region",
       lat_lon                 AS "Location",
       capacity_mw             AS "Capacity (MW)",
       est_solar_mwh           AS "Est. solar (MWh)",
       est_wind_mwh            AS "Est. wind (MWh)",
       est_mwh                 AS "Est. output (MWh)",
       capacity_factor         AS "Capacity factor",
       avg_cf_30d              AS "30-day avg capacity factor",
       cf_vs_30d               AS "Vs 30-day avg",
       cf_zscore               AS "Z-score",
       stress_flag::int        AS "Stress day",
       avg_ghi_wm2             AS "Avg sunlight (W/m2)",
       avg_wind_ms             AS "Avg wind at 100 m (m/s)"
FROM mart.vw_hub_daily;

CREATE VIEW public.dash_proxy_vs_actual AS
SELECT day                 AS "Date",
       fy_label            AS "Financial year",
       season              AS "Season",
       region_name         AS "Region",
       est_wind_gwh        AS "Est. wind at hubs (GWh)",
       reported_wind_gwh   AS "Reported regional wind (GWh)",
       est_solar_gwh       AS "Est. solar at hubs (GWh)",
       reported_solar_gwh  AS "Reported regional solar (GWh)"
FROM mart.vw_proxy_vs_actual;

CREATE VIEW public.dash_dq_latest AS
SELECT check_name  AS "Check",
       status      AS "Status",
       observed    AS "Observed",
       detail      AS "Detail",
       run_at_ist  AS "Checked at (IST)"
FROM ops.vw_latest_dq;

CREATE VIEW public.dash_data_freshness AS
SELECT dataset      AS "Dataset",
       latest_date  AS "Latest date",
       oldest_date  AS "Oldest date",
       rows_held    AS "Rows held"
FROM ops.vw_data_freshness;

CREATE VIEW public.dash_pipeline_runs AS
SELECT job AS "Job", status AS "Status", started_ist AS "Started (IST)", seconds AS "Seconds",
       rows_loaded AS "Rows loaded", rows_deleted AS "Rows deleted", message AS "Message"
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
