"""Project-wide settings for the India Grid & Renewable Energy Pulse pipeline."""

import os

try:  # load a local .env when present (not needed in GitHub Actions)
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

# --- Retention -------------------------------------------------------------
# Hourly hub data and daily state grid data are kept for a rolling window.
# Anything older is archived to archive/hourly/ and purged, but only after
# its daily/monthly summary in the mart schema is confirmed complete.
HOT_YEARS = 5
MIN_HOURS_FOR_COMPLETE_DAY = 20      # a day needs >= 20 hourly rows before purge
ROLLUP_LOOKBACK_DAYS = 3             # re-summarise the last N days each run

# --- Time -----------------------------------------------------------------
TIMEZONE = "Asia/Kolkata"

# --- Database --------------------------------------------------------------
# Set as a GitHub Actions secret (and in a local .env for development).
DATABASE_URL_ENV = "NEON_DATABASE_URL"


def database_url() -> str:
    url = os.environ.get(DATABASE_URL_ENV)
    if not url:
        raise RuntimeError(
            f"{DATABASE_URL_ENV} is not set. Copy .env.example to .env "
            "or add it as a GitHub Actions secret."
        )
    return url


# --- Open-Meteo (non-commercial free API, CC BY 4.0 attribution) -------------
OPEN_METEO_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
OPEN_METEO_ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
_COMMON_VARS = [
    "shortwave_radiation",        # GHI, W/m2 (mean of the preceding hour)
    "direct_normal_irradiance",   # DNI, W/m2
    "cloud_cover",                # %
    "temperature_2m",             # deg C
]
# The archive (ERA5) has wind at 100 m. The forecast API has no 100 m level,
# only 80 m and 120 m, so their mean is used as the 100 m value (linear
# interpolation at the midpoint).
OPEN_METEO_ARCHIVE_VARS = _COMMON_VARS + ["wind_speed_100m"]
OPEN_METEO_FORECAST_VARS = _COMMON_VARS + ["wind_speed_80m", "wind_speed_120m"]
# Map Open-Meteo variable names to our column names.
OPEN_METEO_VAR_TO_COLUMN = {
    "shortwave_radiation": "ghi_wm2",
    "direct_normal_irradiance": "dni_wm2",
    "cloud_cover": "cloud_pct",
    "temperature_2m": "temp_c",
    "wind_speed_100m": "wind_100m_ms",
}

# ERA5 reanalysis in the archive API lags real time by about 5 days.
ARCHIVE_DELAY_DAYS = 6
# Each daily run re-pulls this window from the archive so ERA5 replaces
# the forecast-model values loaded earlier (history stays one consistent source).
ARCHIVE_REFRESH_FROM_DAYS_AGO = 14
# Daily run: how many past days to take from the forecast API. Must reach
# further back than ARCHIVE_DELAY_DAYS, otherwise the days between "newest
# ERA5 day" and "oldest forecast day" are never loaded (first run left a
# 72-hour gap with 2). Overlap is harmless: ERA5 rows win on upsert.
FORECAST_PAST_DAYS = ARCHIVE_DELAY_DAYS + 1

# Rate limits (free tier): < 600 calls/min, 5,000/hour, 10,000/day, where a
# request for more than 2 weeks at one location counts as several calls.
# One location-year is ~26 calls, so pause between archive requests.
ARCHIVE_PAUSE_SECONDS = 4
FORECAST_PAUSE_SECONDS = 1
HTTP_TIMEOUT_SECONDS = 120
HTTP_USER_AGENT = "india-grid-pulse/1.0 (portfolio project; github.com/Vinay-Saw/india-grid-pulse)"

# --- Grid-India daily Power Supply Position (PSP) ---------------------------
# Grid-India's servers refuse connections from outside India (GitHub's runners
# included), so there are two sources:
#   "grid-india"  - the report downloaded directly, from a server in India
#   "mirror"      - the same reports, parsed into CSV by the MIT-licensed
#                   Grid-Sentinel project on GitHub (history + fallback)
# Direct rows always take precedence over mirror rows.
GRID_SOURCE_DIRECT = "grid-india"
GRID_SOURCE_MIRROR = "mirror:grid-sentinel"
GRID_MIRROR_REPO = "HalcyonVector/Grid-Sentinel"
GRID_MIRROR_DAILY_CSV = "Dataset/study1_daily.csv"
GRID_MIRROR_STATES_CSV = "Dataset/study3_states.csv"
GRID_HISTORY_START = "2018-01-01"     # All-India / region summaries are kept forever
GRID_CDN_BASE = "https://webcdn.grid-india.in"
GRID_DIRECT_LOOKBACK_DAYS = 7         # direct mode always re-checks at least the last N days
GRID_DIRECT_MAX_CATCHUP_DAYS = 366    # ...and catches up at most this far back
                                      # (older gaps are covered by the mirror)

# --- Output estimate (labelled proxy, not metered generation) --------------
SOLAR_PERFORMANCE_RATIO = 0.80
WIND_CUT_IN_MS = 3.0
WIND_RATED_MS = 12.0
WIND_CUT_OUT_MS = 25.0
