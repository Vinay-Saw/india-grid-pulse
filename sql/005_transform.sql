-- India Grid & Renewable Energy Pulse
-- 005_transform.sql (Day 4, safe to re-run)
--
--  * core.hub_capacity   installed MW per hub over time (sourced)
--  * core.model_param    tunable model constants (wind calibration)
--  * mart.refresh_agg_daily_hub()          hourly weather -> daily hub summary with MWh
--  * mart.refresh_agg_monthly_grid_state() daily state rows -> monthly summary
--  * ops.run_dq_checks()                   data-quality checks, logged to ops.dq_check_log
--
-- The refresh functions are incremental: they re-summarise only days/months
-- whose detail rows changed since the summary was written (or that have no
-- summary yet), so backfills are picked up automatically. Pass true to
-- rebuild everything (needed after editing capacities or model parameters).

SET client_min_messages = warning;

-- ---------------------------------------------------------------- capacity history

CREATE TABLE IF NOT EXISTS core.hub_capacity (
    hub_id      smallint NOT NULL REFERENCES core.dim_energy_hub (hub_id),
    valid_from  date     NOT NULL,
    solar_mw    numeric  NOT NULL DEFAULT 0,
    wind_mw     numeric  NOT NULL DEFAULT 0,
    source_url  text     NOT NULL,
    note        text,
    PRIMARY KEY (hub_id, valid_from)
);

-- Capacity in effect from `valid_from` until the next row. Parks completed
-- before the 5-year window get a single row. Khavda grows over time; its
-- figures are Adani Green Energy's capacity at the site only (other
-- developers in the park are not included), and are treated as solar
-- because AGEL's milestones do not split the small wind share out.
INSERT INTO core.hub_capacity (hub_id, valid_from, solar_mw, wind_mw, source_url, note) VALUES
    (1, '2020-03-20', 2245, 0, 'https://en.wikipedia.org/wiki/Bhadla_Solar_Park', 'completed 2020'),
    (2, '2024-02-14',  551, 0, 'https://www.aap.com.au/aapreleases/cision20240214ae36647/', 'AGEL: first 551 MW solar operational'),
    (2, '2024-03-11', 1000, 0, 'https://www.freepressjournal.in/amp/business/adani-green-energy-operationalizes-1000-mw-1-gw-of-the-30000-mw-khavda-renewable-energy-park', 'AGEL: 1,000 MW cumulative'),
    (2, '2025-02-28', 2824.1, 0, 'https://www.adani.com/newsroom/media-releases/adani-green-energy-sets-new-benchmark-surpassing-12000-mw-renewable-energy', 'AGEL: 2,824.1 MW wind + solar'),
    (2, '2026-03-31', 9400, 0, 'https://www.pv-magazine-india.com/?p=14689', 'AGEL: 9.4 GW cumulative at the site'),
    (2, '2026-07-01', 9500, 0, 'https://www.adani.com/newsroom/media-releases/adani-green-energy-surpasses-20-gw-operational-capacity', 'AGEL: 9.5 GW solar commissioned'),
    (3, '2018-01-01',  600, 0, 'https://dnaindia.com/ahmedabad/report-solar-power-capacity-at-charanka-solar-park-to-touch-790-mw-2607133', 'about 600 MW (GPCL, 2018)'),
    (3, '2022-03-31',  730, 0, 'https://www.wikiwand.com/en/articles/Gujarat_Solar_Park-1', '730 MW as of March 2022'),
    (4, '2019-12-31', 2050, 0, 'https://en.wikipedia.org/wiki/Pavagada_Solar_Park', 'completed 2019'),
    (5, '2017-07-13', 1000, 0, 'https://en.wikipedia.org/wiki/Kurnool_Ultra_Mega_Solar_Park', '1,000 MW'),
    (6, '2018-07-05',  750, 0, 'https://en.wikipedia.org/wiki/Rewa_Ultra_Mega_Solar', 'commissioned 5 July 2018'),
    (7, '2015-01-01',    0, 1500, 'https://en.wikipedia.org/wiki/Muppandal_Wind_Farm', '1,500 MW wind'),
    (8, '2012-04-01',    0, 1064, 'https://en.wikipedia.org/wiki/Jaisalmer_Wind_Park', '1,064 MW wind (April 2012)')
ON CONFLICT (hub_id, valid_from) DO NOTHING;

-- ---------------------------------------------------------------- model parameters

CREATE TABLE IF NOT EXISTS core.model_param (
    param       text PRIMARY KEY,
    value       numeric NOT NULL,
    note        text,
    updated_at  timestamptz NOT NULL DEFAULT now()
);
INSERT INTO core.model_param (param, value, note) VALUES
    ('wind_cf_scale', 1.80,
     'Bias correction for the generic power curve on ERA5 100 m wind. Chosen so the 5-year mean of '
     'min(scale x cf, 1) over the two wind hubs equals the 2024 all-India wind capacity factor '
     '(90.73 TWh / 48.16 GW / 8,784 h = 21.5%; theglobaleconomy.com). Gives Muppandal 28%, Jaisalmer 15%.'),
    ('solar_cf_scale', 1.00, 'No correction: the GHI-based proxy already averages about 18%.')
ON CONFLICT (param) DO NOTHING;

-- ---------------------------------------------------------------- daily hub summary

ALTER TABLE mart.agg_daily_hub
    ADD COLUMN IF NOT EXISTS avg_solar_cf      real,    -- raw proxy, before scaling
    ADD COLUMN IF NOT EXISTS avg_wind_cf       real,
    ADD COLUMN IF NOT EXISTS solar_capacity_mw real,    -- capacity in effect that day
    ADD COLUMN IF NOT EXISTS wind_capacity_mw  real,
    ADD COLUMN IF NOT EXISTS forecast_hours    smallint; -- hours still from the forecast API

CREATE OR REPLACE FUNCTION mart.refresh_agg_daily_hub(p_full boolean DEFAULT false)
RETURNS integer
LANGUAGE plpgsql AS $$
DECLARE
    v_rows integer;
    v_solar_scale numeric := coalesce((SELECT value FROM core.model_param WHERE param = 'solar_cf_scale'), 1);
    v_wind_scale  numeric := coalesce((SELECT value FROM core.model_param WHERE param = 'wind_cf_scale'), 1);
    v_today date := (now() AT TIME ZONE 'Asia/Kolkata')::date;
BEGIN
    WITH hourly AS (
        SELECT hub_id, (ts_ist AT TIME ZONE 'Asia/Kolkata')::date AS day,
               ghi_wm2, wind_100m_ms, solar_cf, wind_cf, source, loaded_at
        FROM hot.fact_hourly_hub_weather
    ),
    daily AS (
        SELECT hub_id, day,
               avg(ghi_wm2) AS avg_ghi, max(ghi_wm2) AS peak_ghi,
               count(*) FILTER (WHERE ghi_wm2 >= 120) AS sun_hours,
               avg(wind_100m_ms) AS avg_wind, max(wind_100m_ms) AS max_wind,
               avg(solar_cf) AS avg_solar_cf, avg(wind_cf) AS avg_wind_cf,
               sum(least(solar_cf * v_solar_scale, 1)) AS solar_cf_hours,
               sum(least(wind_cf * v_wind_scale, 1))   AS wind_cf_hours,
               count(*) AS hours, count(*) FILTER (WHERE source = 'forecast') AS forecast_hours,
               max(loaded_at) AS last_loaded
        FROM hourly
        WHERE day < v_today                      -- complete days only
        GROUP BY hub_id, day
    ),
    todo AS (
        SELECT d.* FROM daily d
        LEFT JOIN mart.agg_daily_hub a ON a.hub_id = d.hub_id AND a.day = d.day
        WHERE p_full OR a.day IS NULL OR d.last_loaded > a.updated_at
    ),
    priced AS (
        SELECT t.*, coalesce(c.solar_mw, 0) AS solar_mw, coalesce(c.wind_mw, 0) AS wind_mw
        FROM todo t
        LEFT JOIN LATERAL (
            SELECT solar_mw, wind_mw FROM core.hub_capacity c
            WHERE c.hub_id = t.hub_id AND c.valid_from <= t.day
            ORDER BY c.valid_from DESC LIMIT 1
        ) c ON true
    )
    INSERT INTO mart.agg_daily_hub AS a (
        day, hub_id, avg_ghi_wm2, peak_ghi_wm2, sun_hours, avg_wind_ms, max_wind_ms,
        est_solar_mwh, est_wind_mwh, capacity_factor, hours_count,
        avg_solar_cf, avg_wind_cf, solar_capacity_mw, wind_capacity_mw, forecast_hours, updated_at)
    SELECT day, hub_id, avg_ghi, peak_ghi, sun_hours, avg_wind, max_wind,
           solar_cf_hours * solar_mw,                 -- sum over hours of (CF x MW) = MWh
           wind_cf_hours * wind_mw,
           (solar_cf_hours * solar_mw + wind_cf_hours * wind_mw) / NULLIF(hours * (solar_mw + wind_mw), 0),
           hours, avg_solar_cf, avg_wind_cf, solar_mw, wind_mw, forecast_hours, now()
    FROM priced
    ON CONFLICT (day, hub_id) DO UPDATE SET
        avg_ghi_wm2 = EXCLUDED.avg_ghi_wm2, peak_ghi_wm2 = EXCLUDED.peak_ghi_wm2,
        sun_hours = EXCLUDED.sun_hours, avg_wind_ms = EXCLUDED.avg_wind_ms, max_wind_ms = EXCLUDED.max_wind_ms,
        est_solar_mwh = EXCLUDED.est_solar_mwh, est_wind_mwh = EXCLUDED.est_wind_mwh,
        capacity_factor = EXCLUDED.capacity_factor, hours_count = EXCLUDED.hours_count,
        avg_solar_cf = EXCLUDED.avg_solar_cf, avg_wind_cf = EXCLUDED.avg_wind_cf,
        solar_capacity_mw = EXCLUDED.solar_capacity_mw, wind_capacity_mw = EXCLUDED.wind_capacity_mw,
        forecast_hours = EXCLUDED.forecast_hours, updated_at = now();
    GET DIAGNOSTICS v_rows = ROW_COUNT;
    RETURN v_rows;
END $$;

-- ---------------------------------------------------------------- monthly state summary

ALTER TABLE mart.agg_monthly_grid_state
    ADD COLUMN IF NOT EXISTS days_in_month smallint;

CREATE OR REPLACE FUNCTION mart.refresh_agg_monthly_grid_state(p_full boolean DEFAULT false)
RETURNS integer
LANGUAGE plpgsql AS $$
DECLARE
    v_rows integer;
    v_this_month date := date_trunc('month', (now() AT TIME ZONE 'Asia/Kolkata')::date)::date;
BEGIN
    WITH monthly AS (
        SELECT date_trunc('month', report_date)::date AS month, state_code,
               avg(max_demand_met_mw) AS avg_max, max(max_demand_met_mw) AS peak,
               sum(energy_met_mu) AS energy, sum(energy_shortage_mu) AS shortage,
               count(*) AS days, max(loaded_at) AS last_loaded
        FROM hot.fact_daily_grid_state
        WHERE report_date < v_this_month          -- complete months only
        GROUP BY 1, 2
    ),
    todo AS (
        SELECT m.* FROM monthly m
        LEFT JOIN mart.agg_monthly_grid_state a ON a.month = m.month AND a.state_code = m.state_code
        WHERE p_full OR a.month IS NULL OR m.last_loaded > a.updated_at
    )
    INSERT INTO mart.agg_monthly_grid_state AS a (
        month, state_code, avg_max_demand_mw, peak_demand_mw, total_energy_mu, total_shortage_mu,
        days_reported, days_in_month, updated_at)
    SELECT month, state_code, avg_max, peak, energy, shortage, days,
           extract(day FROM (month + interval '1 month' - interval '1 day'))::smallint, now()
    FROM todo
    ON CONFLICT (month, state_code) DO UPDATE SET
        avg_max_demand_mw = EXCLUDED.avg_max_demand_mw, peak_demand_mw = EXCLUDED.peak_demand_mw,
        total_energy_mu = EXCLUDED.total_energy_mu, total_shortage_mu = EXCLUDED.total_shortage_mu,
        days_reported = EXCLUDED.days_reported, days_in_month = EXCLUDED.days_in_month, updated_at = now();
    GET DIAGNOSTICS v_rows = ROW_COUNT;
    RETURN v_rows;
END $$;

-- ---------------------------------------------------------------- data-quality checks

CREATE SEQUENCE IF NOT EXISTS ops.dq_batch_seq;
CREATE TABLE IF NOT EXISTS ops.dq_check_log (
    id          bigserial PRIMARY KEY,
    batch_id    bigint NOT NULL,
    run_at      timestamptz NOT NULL DEFAULT now(),
    check_name  text NOT NULL,
    status      text NOT NULL CHECK (status IN ('pass', 'warn', 'fail')),
    observed    numeric,
    detail      text
);

CREATE OR REPLACE FUNCTION ops.run_dq_checks()
RETURNS TABLE (check_name text, status text, observed numeric, detail text)
LANGUAGE plpgsql AS $$
DECLARE
    v_today date := (now() AT TIME ZONE 'Asia/Kolkata')::date;
    v_num numeric;
    v_txt text;
    v_batch bigint := nextval('ops.dq_batch_seq');
BEGIN

    -- 1. Weather is fresh: hours since the newest hourly row.
    SELECT extract(epoch FROM now() - max(ts_ist)) / 3600 INTO v_num FROM hot.fact_hourly_hub_weather;
    INSERT INTO ops.dq_check_log (batch_id, check_name, status, observed, detail) VALUES (v_batch, 'weather_freshness_hours',
        CASE WHEN v_num IS NULL OR v_num > 30 THEN 'fail' WHEN v_num > 6 THEN 'warn' ELSE 'pass' END,
        round(v_num, 1), 'hours since the newest hourly weather row (warn > 6, fail > 30)');

    -- 2. Every hub has >= 20 hours on each of the last 7 complete days.
    SELECT count(*), string_agg(DISTINCT x.hub_id || ':' || x.day, ', ')
      INTO v_num, v_txt
      FROM (SELECT e.hub_id, g.day::date AS day, count(h.ts_ist) AS n
              FROM core.dim_energy_hub e
              CROSS JOIN generate_series(v_today - 7, v_today - 1, interval '1 day') g(day)
              LEFT JOIN hot.fact_hourly_hub_weather h
                ON h.hub_id = e.hub_id AND (h.ts_ist AT TIME ZONE 'Asia/Kolkata')::date = g.day::date
             GROUP BY 1, 2) x
     WHERE x.n < 20;
    INSERT INTO ops.dq_check_log (batch_id, check_name, status, observed, detail) VALUES (v_batch, 'weather_complete_last_7_days',
        CASE WHEN v_num = 0 THEN 'pass' ELSE 'fail' END, v_num,
        coalesce('hub:day with < 20 hours: ' || v_txt, 'all hubs have >= 20 hours every day'));

    -- 3. Weather values within physical ranges (last 30 days).
    SELECT count(*) INTO v_num FROM hot.fact_hourly_hub_weather
     WHERE ts_ist >= now() - interval '30 days'
       AND (ghi_wm2 NOT BETWEEN 0 AND 1200 OR wind_100m_ms NOT BETWEEN 0 AND 60
            OR temp_c NOT BETWEEN -15 AND 55 OR cloud_pct NOT BETWEEN 0 AND 100
            OR solar_cf NOT BETWEEN 0 AND 1 OR wind_cf NOT BETWEEN 0 AND 1);
    INSERT INTO ops.dq_check_log (batch_id, check_name, status, observed, detail) VALUES (v_batch, 'weather_values_in_range',
        CASE WHEN v_num = 0 THEN 'pass' ELSE 'fail' END, v_num,
        'rows outside GHI 0-1200, wind 0-60 m/s, temp -15..55 C, cloud 0-100%, CF 0-1');

    -- 4. Grid data is fresh: days since the newest All-India report.
    SELECT v_today - max(report_date) INTO v_num FROM mart.agg_daily_grid_india;
    INSERT INTO ops.dq_check_log (batch_id, check_name, status, observed, detail) VALUES (v_batch, 'grid_freshness_days',
        CASE WHEN v_num IS NULL OR v_num > 14 THEN 'fail' WHEN v_num > 3 THEN 'warn' ELSE 'pass' END,
        v_num, 'days since the newest grid report (warn > 3 = India server not loading; fail > 14)');

    -- 5. Regional evening-peak demand adds up to the All-India figure (last 60 days).
    SELECT count(*) INTO v_num FROM (
        SELECT i.report_date
          FROM mart.agg_daily_grid_india i
          JOIN mart.agg_daily_grid_region r USING (report_date)
         WHERE i.report_date >= v_today - 60
         GROUP BY i.report_date, i.evening_peak_demand_mw
        HAVING abs(sum(r.evening_peak_demand_mw) - i.evening_peak_demand_mw)
               > 0.02 * i.evening_peak_demand_mw) bad;
    INSERT INTO ops.dq_check_log (batch_id, check_name, status, observed, detail) VALUES (v_batch, 'grid_regions_sum_to_total',
        CASE WHEN v_num = 0 THEN 'pass' ELSE 'warn' END, v_num,
        'days where regional evening-peak demand differs from All-India by > 2%');

    -- 6. All-India peak demand is plausible (last 60 days).
    SELECT count(*) INTO v_num FROM mart.agg_daily_grid_india
     WHERE report_date >= v_today - 60 AND max_demand_met_mw NOT BETWEEN 100000 AND 400000;
    INSERT INTO ops.dq_check_log (batch_id, check_name, status, observed, detail) VALUES (v_batch, 'grid_peak_demand_plausible',
        CASE WHEN v_num = 0 THEN 'pass' ELSE 'fail' END, v_num,
        'days with All-India max demand outside 100-400 GW');

    -- 7. Every complete day of hourly weather has a daily summary.
    SELECT count(*) INTO v_num FROM (
        SELECT DISTINCT h.hub_id, (h.ts_ist AT TIME ZONE 'Asia/Kolkata')::date AS day
          FROM hot.fact_hourly_hub_weather h
         WHERE (h.ts_ist AT TIME ZONE 'Asia/Kolkata')::date < v_today) d
      LEFT JOIN mart.agg_daily_hub a ON a.hub_id = d.hub_id AND a.day = d.day
     WHERE a.day IS NULL;
    INSERT INTO ops.dq_check_log (batch_id, check_name, status, observed, detail) VALUES (v_batch, 'daily_summary_complete',
        CASE WHEN v_num = 0 THEN 'pass' ELSE 'fail' END, v_num,
        'hub-days in the hourly table with no daily summary');

    -- 8. Each recent grid day lists the usual number of states/entities.
    SELECT count(*) INTO v_num FROM (
        SELECT report_date FROM hot.fact_daily_grid_state
         WHERE report_date >= v_today - 30 GROUP BY 1 HAVING count(*) < 30) s;
    INSERT INTO ops.dq_check_log (batch_id, check_name, status, observed, detail) VALUES (v_batch, 'grid_states_per_day',
        CASE WHEN v_num = 0 THEN 'pass' ELSE 'warn' END, v_num,
        'recent days with fewer than 30 state/entity rows');

    RETURN QUERY
        SELECT l.check_name, l.status, l.observed, l.detail
          FROM ops.dq_check_log l WHERE l.batch_id = v_batch ORDER BY l.id;
END $$;
