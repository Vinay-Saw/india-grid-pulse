-- India Grid & Renewable Energy Pulse
-- 006_views.sql (Day 6, safe to re-run): dashboard views
--
-- Looker Studio connects to these views only, through the read-only role
-- `looker_ro` (created outside this file because it needs a password).

SET client_min_messages = warning;

-- ---------------------------------------------------------------- hub x day, with 30-day context
-- The 30-day window ends the day BEFORE, so a bad day doesn't dilute its own average.

CREATE OR REPLACE VIEW mart.vw_hub_daily AS
SELECT
    a.day,
    d.fy_label, d.season, d.month, d.month_name, d.year,
    e.hub_id, e.hub_name, e.state, e.energy_type, e.grid_region,
    e.lat, e.lon, e.lat::text || ',' || e.lon::text AS lat_lon,
    a.solar_capacity_mw + a.wind_capacity_mw                  AS capacity_mw,
    a.est_solar_mwh, a.est_wind_mwh,
    a.est_solar_mwh + a.est_wind_mwh                          AS est_mwh,
    a.capacity_factor,
    a.avg_ghi_wm2, a.peak_ghi_wm2, a.sun_hours, a.avg_wind_ms, a.max_wind_ms,
    a.hours_count, a.forecast_hours,
    w.avg_cf_30d,
    w.sd_cf_30d,
    a.capacity_factor / NULLIF(w.avg_cf_30d, 0) - 1           AS cf_vs_30d,
    (a.capacity_factor - w.avg_cf_30d) / NULLIF(w.sd_cf_30d, 0) AS cf_zscore,
    COALESCE(a.capacity_factor < 0.7 * w.avg_cf_30d, false)   AS stress_flag,
    COALESCE(e.hub_short_name, e.hub_name)                    AS hub_short_name  -- last: CREATE OR REPLACE can only append columns
FROM mart.agg_daily_hub a
JOIN core.dim_energy_hub e USING (hub_id)
JOIN core.dim_date d ON d.date_key = a.day
CROSS JOIN LATERAL (
    SELECT avg(p.capacity_factor) AS avg_cf_30d, stddev(p.capacity_factor) AS sd_cf_30d
    FROM mart.agg_daily_hub p
    WHERE p.hub_id = a.hub_id AND p.day BETWEEN a.day - 30 AND a.day - 1
) w
WHERE a.solar_capacity_mw + a.wind_capacity_mw > 0;

-- ---------------------------------------------------------------- All-India day

CREATE OR REPLACE VIEW mart.vw_grid_daily AS
SELECT
    g.report_date,
    d.fy_label, d.season, d.month, d.month_name, d.year,
    g.max_demand_met_mw, g.max_demand_time, g.evening_peak_demand_mw,
    g.peak_shortage_mw, g.energy_met_mu, g.energy_shortage_mu,
    g.hydro_mu, g.wind_mu, g.solar_mu, g.coal_mu, g.nuclear_mu, g.gas_mu, g.res_mu, g.total_gen_mu,
    g.freq_in_band_pct,
    g.res_mu   / NULLIF(g.total_gen_mu, 0)  AS res_share,
    g.solar_mu / NULLIF(g.total_gen_mu, 0)  AS solar_share,
    g.wind_mu  / NULLIF(g.total_gen_mu, 0)  AS wind_share,
    g.coal_mu  / NULLIF(g.total_gen_mu, 0)  AS coal_share,
    g.max_demand_met_mw - lag(g.max_demand_met_mw) OVER (ORDER BY g.report_date) AS peak_change_dod_mw,
    avg(g.max_demand_met_mw) OVER (ORDER BY g.report_date ROWS BETWEEN 6 PRECEDING AND CURRENT ROW) AS peak_7d_avg_mw,
    g.source
FROM mart.agg_daily_grid_india g
JOIN core.dim_date d ON d.date_key = g.report_date;

-- ---------------------------------------------------------------- region day

CREATE OR REPLACE VIEW mart.vw_grid_region_daily AS
SELECT
    r.report_date, d.fy_label, d.season, d.year,
    r.region_code, rg.region_name,
    r.evening_peak_demand_mw, r.max_demand_met_mw, r.energy_met_mu,
    r.hydro_mu, r.wind_mu, r.solar_mu, r.energy_shortage_mu, r.source
FROM mart.agg_daily_grid_region r
JOIN core.dim_region rg USING (region_code)
JOIN core.dim_date d ON d.date_key = r.report_date;

-- ---------------------------------------------------------------- weather estimate vs reported generation, per region-day

CREATE OR REPLACE VIEW mart.vw_proxy_vs_actual AS
WITH hubs AS (
    SELECT a.day, e.grid_region,
           sum(a.est_wind_mwh)  / 1000 AS est_wind_gwh,
           sum(a.est_solar_mwh) / 1000 AS est_solar_gwh,
           avg(a.avg_wind_cf)  FILTER (WHERE e.energy_type IN ('wind', 'hybrid')) AS wind_proxy_cf,
           avg(a.avg_solar_cf) FILTER (WHERE e.energy_type IN ('solar', 'hybrid')) AS solar_proxy_cf
    FROM mart.agg_daily_hub a
    JOIN core.dim_energy_hub e USING (hub_id)
    GROUP BY 1, 2
)
SELECT h.day, d.fy_label, d.season, h.grid_region AS region_code, rg.region_name,
       h.est_wind_gwh, h.est_solar_gwh, h.wind_proxy_cf, h.solar_proxy_cf,
       r.wind_mu  AS reported_wind_gwh,       -- 1 MU = 1 GWh
       r.solar_mu AS reported_solar_gwh
FROM hubs h
JOIN mart.agg_daily_grid_region r ON r.report_date = h.day AND r.region_code = h.grid_region
JOIN core.dim_region rg ON rg.region_code = h.grid_region
JOIN core.dim_date d ON d.date_key = h.day;

-- ---------------------------------------------------------------- state x month

CREATE OR REPLACE VIEW mart.vw_state_monthly AS
SELECT m.month, d.fy_label, d.year,
       s.state_code, s.state_name, s.region, s.entity_type,
       m.avg_max_demand_mw, m.peak_demand_mw, m.total_energy_mu, m.total_shortage_mu,
       m.days_reported, m.days_in_month
FROM mart.agg_monthly_grid_state m
JOIN core.dim_state s USING (state_code)
JOIN core.dim_date d ON d.date_key = m.month;

-- ---------------------------------------------------------------- hourly, last 7 days

CREATE OR REPLACE VIEW mart.vw_hourly_last_7d AS
SELECT (h.ts_ist AT TIME ZONE 'Asia/Kolkata')               AS ts_local,
       (h.ts_ist AT TIME ZONE 'Asia/Kolkata')::date         AS day,
       extract(hour FROM h.ts_ist AT TIME ZONE 'Asia/Kolkata')::int AS hour_ist,
       e.hub_name, e.energy_type,
       h.ghi_wm2, h.cloud_pct, h.temp_c, h.wind_100m_ms, h.solar_cf, h.wind_cf, h.source
FROM hot.fact_hourly_hub_weather h
JOIN core.dim_energy_hub e USING (hub_id)
WHERE h.ts_ist >= now() - interval '7 days';

-- ---------------------------------------------------------------- pipeline health

CREATE OR REPLACE VIEW ops.vw_latest_runs AS
SELECT DISTINCT ON (job)
       job, status,
       (started_at AT TIME ZONE 'Asia/Kolkata')  AS started_ist,
       round(extract(epoch FROM finished_at - started_at)::numeric, 1) AS seconds,
       rows_loaded, rows_rolled, rows_deleted, message
FROM ops.etl_run_log
ORDER BY job, run_id DESC;

CREATE OR REPLACE VIEW ops.vw_latest_dq AS
SELECT check_name, status, observed, detail, (run_at AT TIME ZONE 'Asia/Kolkata') AS run_at_ist
FROM ops.dq_check_log
WHERE batch_id = (SELECT max(batch_id) FROM ops.dq_check_log);

CREATE OR REPLACE VIEW ops.vw_data_freshness AS
SELECT 'weather (hourly)' AS dataset,
       (max(ts_ist) AT TIME ZONE 'Asia/Kolkata')::date AS latest_date,
       count(*) AS rows_held,
       (min(ts_ist) AT TIME ZONE 'Asia/Kolkata')::date AS oldest_date
FROM hot.fact_hourly_hub_weather
UNION ALL
SELECT 'grid All-India (daily)', max(report_date), count(*), min(report_date) FROM mart.agg_daily_grid_india
UNION ALL
SELECT 'grid states (daily)', max(report_date), count(*), min(report_date) FROM hot.fact_daily_grid_state;
