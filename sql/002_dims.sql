-- India Grid & Renewable Energy Pulse
-- 002_dims.sql : seed dimension tables (safe to re-run)

-- ---------------------------------------------------------------- hubs
-- Coordinates: each park's representative point from its Wikipedia infobox
-- (checked 30 Nov 2026). Parks span several km, which is within one
-- Open-Meteo grid cell. Capacity is left NULL on purpose: fill it from
-- MNRE / SECI / developer sources with capacity_source + capacity_as_of.
--   1 https://en.wikipedia.org/wiki/Bhadla_Solar_Park
--   2 https://en.wikipedia.org/wiki/Gujarat_Hybrid_Renewable_Energy_Park
--   3 https://en.wikipedia.org/wiki/Gujarat_Solar_Park
--   4 https://en.wikipedia.org/wiki/Pavagada_Solar_Park
--   5 https://en.wikipedia.org/wiki/Kurnool_Ultra_Mega_Solar_Park
--   6 https://en.wikipedia.org/wiki/Rewa_Ultra_Mega_Solar
--   7 https://en.wikipedia.org/wiki/Muppandal_Wind_Farm
--   8 https://en.wikipedia.org/wiki/Jaisalmer_Wind_Park

INSERT INTO core.dim_energy_hub (hub_id, hub_name, state, energy_type, lat, lon, coords_verified) VALUES
    (1, 'Bhadla Solar Park',             'Rajasthan',      'solar',  27.5397, 71.9153, true),
    (2, 'Khavda RE Park',                'Gujarat',        'hybrid', 24.1170, 69.3500, true),
    (3, 'Charanka Solar Park',           'Gujarat',        'solar',  23.9031, 71.2017, true),
    (4, 'Pavagada Solar Park',           'Karnataka',      'solar',  14.2500, 77.4500, true),
    (5, 'Kurnool Ultra Mega Solar Park', 'Andhra Pradesh', 'solar',  15.6815, 78.2837, true),
    (6, 'Rewa Ultra Mega Solar',         'Madhya Pradesh', 'solar',  24.4802, 81.5744, true),
    (7, 'Muppandal wind cluster',        'Tamil Nadu',     'wind',    8.2500, 77.5900, true),
    (8, 'Jaisalmer wind cluster',        'Rajasthan',      'wind',   26.9200, 70.9000, true)
ON CONFLICT (hub_id) DO NOTHING;   -- never overwrite coordinates/capacity edited in the database

-- Short display names for dashboard tables, where the full names don't fit.
-- The full name stays in hub_name; README "Hub names" lists both.
-- Only fills blanks, so a short name edited in the database is kept.
ALTER TABLE core.dim_energy_hub ADD COLUMN IF NOT EXISTS hub_short_name text;
CREATE UNIQUE INDEX IF NOT EXISTS dim_energy_hub_short_name_key ON core.dim_energy_hub (hub_short_name);
COMMENT ON COLUMN core.dim_energy_hub.hub_short_name IS
    'Short display name for dashboard tables (full name in hub_name)';

UPDATE core.dim_energy_hub e
SET hub_short_name = v.short_name
FROM (VALUES
    (1, 'Bhadla'),
    (2, 'Khavda'),
    (3, 'Charanka'),
    (4, 'Pavagada'),
    (5, 'Kurnool'),
    (6, 'Rewa'),
    (7, 'Muppandal'),
    (8, 'Jaisalmer')
) AS v (hub_id, short_name)
WHERE e.hub_id = v.hub_id AND e.hub_short_name IS NULL;

-- ---------------------------------------------------------------- states / UTs by grid region
-- psp_name is filled on Day 3 once the PSP report's exact spellings are known.

INSERT INTO core.dim_state (state_code, state_name, region) VALUES
    -- Northern
    ('PB', 'Punjab',                 'Northern'),
    ('HR', 'Haryana',                'Northern'),
    ('RJ', 'Rajasthan',              'Northern'),
    ('DL', 'Delhi',                  'Northern'),
    ('UP', 'Uttar Pradesh',          'Northern'),
    ('UK', 'Uttarakhand',            'Northern'),
    ('HP', 'Himachal Pradesh',       'Northern'),
    ('JK', 'Jammu and Kashmir',      'Northern'),
    ('LA', 'Ladakh',                 'Northern'),
    ('CH', 'Chandigarh',             'Northern'),
    -- Western
    ('GJ', 'Gujarat',                'Western'),
    ('MP', 'Madhya Pradesh',         'Western'),
    ('MH', 'Maharashtra',            'Western'),
    ('CG', 'Chhattisgarh',           'Western'),
    ('GA', 'Goa',                    'Western'),
    ('DD', 'Dadra and Nagar Haveli and Daman and Diu', 'Western'),
    -- Southern
    ('AP', 'Andhra Pradesh',         'Southern'),
    ('TG', 'Telangana',              'Southern'),
    ('KA', 'Karnataka',              'Southern'),
    ('KL', 'Kerala',                 'Southern'),
    ('TN', 'Tamil Nadu',             'Southern'),
    ('PY', 'Puducherry',             'Southern'),
    -- Eastern
    ('BR', 'Bihar',                  'Eastern'),
    ('JH', 'Jharkhand',              'Eastern'),
    ('OD', 'Odisha',                 'Eastern'),
    ('WB', 'West Bengal',            'Eastern'),
    ('SK', 'Sikkim',                 'Eastern'),
    -- North-Eastern
    ('AR', 'Arunachal Pradesh',      'North-Eastern'),
    ('AS', 'Assam',                  'North-Eastern'),
    ('MN', 'Manipur',                'North-Eastern'),
    ('ML', 'Meghalaya',              'North-Eastern'),
    ('MZ', 'Mizoram',                'North-Eastern'),
    ('NL', 'Nagaland',               'North-Eastern'),
    ('TR', 'Tripura',                'North-Eastern')
ON CONFLICT (state_code) DO NOTHING;

-- ---------------------------------------------------------------- dates 2020-2035
-- Seasons follow IMD: Winter Jan-Feb, Pre-monsoon Mar-May, Monsoon Jun-Sep, Post-monsoon Oct-Dec.

INSERT INTO core.dim_date (
    date_key, year, month, month_name, day_of_month, iso_dow, is_weekend,
    fy_start_year, fy_label, fy_quarter, season
)
SELECT
    d::date,
    EXTRACT(year  FROM d)::smallint,
    EXTRACT(month FROM d)::smallint,
    to_char(d, 'Mon'),
    EXTRACT(day   FROM d)::smallint,
    EXTRACT(isodow FROM d)::smallint,
    EXTRACT(isodow FROM d) IN (6, 7),
    fy.start_year,
    'FY' || fy.start_year || '-' || lpad(((fy.start_year + 1) % 100)::text, 2, '0'),
    (((EXTRACT(month FROM d)::int + 8) % 12) / 3 + 1)::smallint,
    CASE
        WHEN EXTRACT(month FROM d) IN (1, 2)          THEN 'Winter'
        WHEN EXTRACT(month FROM d) IN (3, 4, 5)       THEN 'Pre-monsoon'
        WHEN EXTRACT(month FROM d) IN (6, 7, 8, 9)    THEN 'Monsoon'
        ELSE 'Post-monsoon'
    END
FROM generate_series(date '2018-01-01', date '2035-12-31', interval '1 day') AS d
CROSS JOIN LATERAL (
    SELECT (EXTRACT(year FROM d)::int - CASE WHEN EXTRACT(month FROM d) < 4 THEN 1 ELSE 0 END)::smallint AS start_year
) AS fy
ON CONFLICT (date_key) DO NOTHING;
