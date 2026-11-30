-- India Grid & Renewable Energy Pulse
-- 002_dims.sql : seed dimension tables (safe to re-run)

-- ---------------------------------------------------------------- hubs
-- Coordinates are APPROXIMATE. Check each on a map, update lat/lon,
-- then set coords_verified = true. Capacity is left NULL on purpose:
-- fill it from MNRE / SECI / developer sources with capacity_source + capacity_as_of.

INSERT INTO core.dim_energy_hub (hub_id, hub_name, state, energy_type, lat, lon) VALUES
    (1, 'Bhadla Solar Park',             'Rajasthan',      'solar',  27.5400, 71.9200),
    (2, 'Khavda RE Park',                'Gujarat',        'hybrid', 23.9000, 69.7000),
    (3, 'Charanka Solar Park',           'Gujarat',        'solar',  23.9000, 71.2000),
    (4, 'Pavagada Solar Park',           'Karnataka',      'solar',  14.2500, 77.4000),
    (5, 'Kurnool Ultra Mega Solar Park', 'Andhra Pradesh', 'solar',  15.6800, 78.2800),
    (6, 'Rewa Ultra Mega Solar',         'Madhya Pradesh', 'solar',  24.5300, 81.3000),
    (7, 'Muppandal wind cluster',        'Tamil Nadu',     'wind',    8.2600, 77.5500),
    (8, 'Jaisalmer wind cluster',        'Rajasthan',      'wind',   26.8000, 70.6000)
ON CONFLICT (hub_id) DO NOTHING;   -- never overwrite coordinates/capacity you have verified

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
FROM generate_series(date '2020-01-01', date '2035-12-31', interval '1 day') AS d
CROSS JOIN LATERAL (
    SELECT (EXTRACT(year FROM d)::int - CASE WHEN EXTRACT(month FROM d) < 4 THEN 1 ELSE 0 END)::smallint AS start_year
) AS fy
ON CONFLICT (date_key) DO NOTHING;
