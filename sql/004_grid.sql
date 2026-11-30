-- India Grid & Renewable Energy Pulse
-- 004_grid.sql (Day 3, safe to re-run)
--
-- Grid-India daily Power Supply Position (PSP) data:
--   * region-level daily table (NR/WR/SR/ER/NER), kept forever
--   * extra All-India columns (source-wise generation, frequency band)
--   * PSP "states" include non-state grid entities (DVC, BALCO, railways...),
--     and names change over time, so names are resolved through an alias table
--   * every grid row records its source; direct Grid-India rows take
--     precedence over rows from the public mirror

SET client_min_messages = warning;

-- ---------------------------------------------------------------- regions

CREATE TABLE IF NOT EXISTS core.dim_region (
    region_code  text PRIMARY KEY,
    region_name  text NOT NULL UNIQUE
);
INSERT INTO core.dim_region VALUES
    ('NR', 'Northern'), ('WR', 'Western'), ('SR', 'Southern'),
    ('ER', 'Eastern'), ('NER', 'North-Eastern')
ON CONFLICT (region_code) DO NOTHING;

-- Which grid region each hub sits in (used to compare the weather proxy
-- with reported regional wind/solar generation).
ALTER TABLE core.dim_energy_hub ADD COLUMN IF NOT EXISTS grid_region text REFERENCES core.dim_region (region_code);
UPDATE core.dim_energy_hub SET grid_region = CASE state
    WHEN 'Rajasthan'      THEN 'NR'
    WHEN 'Gujarat'        THEN 'WR'
    WHEN 'Madhya Pradesh' THEN 'WR'
    WHEN 'Karnataka'      THEN 'SR'
    WHEN 'Andhra Pradesh' THEN 'SR'
    WHEN 'Tamil Nadu'     THEN 'SR'
END
WHERE grid_region IS NULL;

-- ---------------------------------------------------------------- states, UTs and other grid entities

ALTER TABLE core.dim_state ADD COLUMN IF NOT EXISTS entity_type text NOT NULL DEFAULT 'state';
UPDATE core.dim_state SET entity_type = 'ut'
WHERE state_code IN ('DL', 'CH', 'PY', 'DD', 'JK') AND entity_type = 'state';

-- PSP reports Jammu & Kashmir and Ladakh as one line.
UPDATE core.dim_state SET state_name = 'Jammu & Kashmir and Ladakh' WHERE state_code = 'JK';
DELETE FROM core.dim_state s WHERE s.state_code = 'LA'
  AND NOT EXISTS (SELECT 1 FROM hot.fact_daily_grid_state f WHERE f.state_code = 'LA');

INSERT INTO core.dim_state (state_code, state_name, region, entity_type) VALUES
    ('DVC',     'Damodar Valley Corporation',      'Eastern',       'entity'),
    ('BULK_NR', 'Bulk consumers / Railways (NR)',  'Northern',      'entity'),
    ('BULK_WR', 'Bulk consumers / Railways (WR)',  'Western',       'entity'),
    ('BULK_SR', 'Bulk consumers / Railways (SR)',  'Southern',      'entity'),
    ('BULK_ER', 'Bulk consumers / Railways (ER)',  'Eastern',       'entity'),
    ('BULK_NER','Bulk consumers / Railways (NER)', 'North-Eastern', 'entity'),
    ('AMNSIL',  'AM/NS India (Hazira)',            'Western',       'entity'),
    ('BALCO',   'Bharat Aluminium Co. (BALCO)',    'Western',       'entity'),
    ('RIL',     'Reliance Industries, Jamnagar',   'Western',       'entity'),
    ('WELSPUN', 'Welspun',                         'Western',       'entity'),
    ('HZL',     'Hindustan Zinc',                  'Northern',      'entity')
ON CONFLICT (state_code) DO NOTHING;

-- Name as printed in the PSP report (or the mirror), lower-cased and with
-- spaces collapsed  ->  state_code. Unknown names found during a load are
-- added automatically as entity_type 'entity' and logged.
CREATE TABLE IF NOT EXISTS core.dim_state_alias (
    alias       text PRIMARY KEY,
    state_code  text NOT NULL REFERENCES core.dim_state (state_code)
);
INSERT INTO core.dim_state_alias (alias, state_code) VALUES
    ('punjab','PB'), ('haryana','HR'), ('rajasthan','RJ'), ('delhi','DL'),
    ('up','UP'), ('uttar pradesh','UP'), ('uttarakhand','UK'),
    ('hp','HP'), ('himachal pradesh','HP'),
    ('j&k(ut) & ladakh(ut)','JK'), ('j&k(ut)&ladakh(ut)','JK'), ('j&k','JK'), ('jammu & kashmir','JK'),
    ('chandigarh','CH'),
    ('chhattisgarh','CG'), ('gujarat','GJ'), ('mp','MP'), ('madhya pradesh','MP'),
    ('maharashtra','MH'), ('goa','GA'),
    ('dnhddpdcl','DD'), ('dd','DD'), ('dnh','DD'), ('dnh & dd','DD'),
    ('andhra pradesh','AP'), ('telangana','TG'), ('karnataka','KA'), ('kerala','KL'),
    ('tamil nadu','TN'), ('puducherry','PY'),
    ('bihar','BR'), ('jharkhand','JH'), ('odisha','OD'), ('west bengal','WB'), ('sikkim','SK'),
    ('arunachal pradesh','AR'), ('assam','AS'), ('manipur','MN'), ('meghalaya','ML'),
    ('mizoram','MZ'), ('nagaland','NL'), ('tripura','TR'),
    ('dvc','DVC'),
    ('railways_nr ists','BULK_NR'), ('bulk consumer_nr ists','BULK_NR'),
    ('railways_wr ists','BULK_WR'), ('bulk consumer_wr ists','BULK_WR'),
    ('railways_sr ists','BULK_SR'), ('bulk consumer_sr ists','BULK_SR'),
    ('railways_er ists','BULK_ER'), ('bulk consumer_er ists','BULK_ER'),
    ('railways_ner ists','BULK_NER'), ('bulk consumer_ner ists','BULK_NER'),
    ('amnsil','AMNSIL'), ('balco','BALCO'), ('ril jamnagar','RIL'), ('ril','RIL'),
    ('welspun','WELSPUN'), ('hindustan zinc','HZL')
ON CONFLICT (alias) DO NOTHING;

-- ---------------------------------------------------------------- facts

ALTER TABLE hot.fact_daily_grid_state
    ADD COLUMN IF NOT EXISTS drawal_schedule_mu real,
    ADD COLUMN IF NOT EXISTS od_ud_mu           real,
    ADD COLUMN IF NOT EXISTS source             text NOT NULL DEFAULT 'grid-india';

ALTER TABLE mart.agg_daily_grid_india
    ADD COLUMN IF NOT EXISTS max_demand_time  text,
    ADD COLUMN IF NOT EXISTS freq_in_band_pct real,    -- % of day within 49.90-50.05 Hz
    ADD COLUMN IF NOT EXISTS coal_mu          real,
    ADD COLUMN IF NOT EXISTS lignite_mu       real,
    ADD COLUMN IF NOT EXISTS nuclear_mu       real,
    ADD COLUMN IF NOT EXISTS gas_mu           real,
    ADD COLUMN IF NOT EXISTS res_mu           real,    -- wind + solar + biomass + others
    ADD COLUMN IF NOT EXISTS total_gen_mu     real,
    ADD COLUMN IF NOT EXISTS source           text NOT NULL DEFAULT 'grid-india';

CREATE TABLE IF NOT EXISTS mart.agg_daily_grid_region (
    report_date             date NOT NULL,
    region_code             text NOT NULL REFERENCES core.dim_region (region_code),
    evening_peak_demand_mw  real,
    peak_shortage_mw        real,
    energy_met_mu           real,
    hydro_mu                real,
    wind_mu                 real,
    solar_mu                real,
    energy_shortage_mu      real,
    max_demand_met_mw       real,
    max_demand_time         text,
    source                  text NOT NULL DEFAULT 'grid-india',
    loaded_at               timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (report_date, region_code)
);
