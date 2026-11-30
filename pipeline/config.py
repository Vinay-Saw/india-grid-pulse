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
OPEN_METEO_HOURLY_VARS = [
    "shortwave_radiation",        # GHI, W/m2
    "direct_normal_irradiance",   # DNI, W/m2
    "cloud_cover",                # %
    "temperature_2m",             # deg C
    "wind_speed_100m",            # m/s (with wind_speed_unit=ms)
]

# --- Output estimate (labelled proxy, not metered generation) --------------
SOLAR_PERFORMANCE_RATIO = 0.80
WIND_CUT_IN_MS = 3.0
WIND_RATED_MS = 12.0
WIND_CUT_OUT_MS = 25.0
