-- India Grid & Renewable Energy Pulse
-- 003_hourly_capacity_factor.sql (Day 2, safe to re-run)
--
-- The hourly table stores a capacity-factor proxy (0-1) instead of
-- estimated MW. Installed capacity changes over time (Khavda went from
-- zero to multiple GW within the 5-year window), so MW is computed later
-- as capacity_factor x capacity-on-that-date, not frozen at load time.
-- `source` records whether a row came from the ERA5 archive or the
-- forecast API; archive rows replace forecast rows once ERA5 catches up.

SET client_min_messages = warning;

ALTER TABLE hot.fact_hourly_hub_weather
    DROP COLUMN IF EXISTS est_solar_mw,
    DROP COLUMN IF EXISTS est_wind_mw,
    ADD COLUMN IF NOT EXISTS solar_cf real,
    ADD COLUMN IF NOT EXISTS wind_cf  real,
    ADD COLUMN IF NOT EXISTS source   text NOT NULL DEFAULT 'forecast';
